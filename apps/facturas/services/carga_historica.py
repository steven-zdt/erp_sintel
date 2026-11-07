"""Carga historica de facturas de un ejercicio (PLAN_CARGA_HISTORICA_2025.md, pasos 2 y 3).

`clasificar` es la misma logica del dry-run (sin escribir). `cargar_lote` persiste por el MISMO camino
que `upload-ubl` (`FacturaBusinessService.importar_documento`) y deja un expediente
(`FacturaImportBatch` + `FacturaImportRow`) para poder auditar y revertir el lote.
"""

from __future__ import annotations

import hashlib
import zipfile
from datetime import datetime
from pathlib import Path


def archivos(ruta: Path):
    """Itera (nombre, bytes) de cada .xml bajo `ruta` (carpeta, .xml o .zip), sin extraer a disco."""
    if ruta.is_file():
        candidatos = [ruta]
    else:
        candidatos = sorted(p for p in ruta.rglob("*") if p.is_file())
    for p in candidatos:
        sufijo = p.suffix.lower()
        if sufijo == ".xml":
            yield str(p), p.read_bytes()
        elif sufijo == ".zip":
            try:
                with zipfile.ZipFile(p) as zf:
                    for n in zf.namelist():
                        if n.lower().endswith(".xml"):
                            yield f"{p}!{n}", zf.read(n)
            except zipfile.BadZipFile:
                yield f"{p}", b""


def cufe_de(dto: dict) -> str:
    ident = dto.get("identificadores") or {}
    return (
        ident.get("cufe") or ident.get("cude") or dto.get("cufe") or dto.get("cude") or ""
    ).strip()


def clasificar(contenido: bytes, nombre: str, anio: int, empresa_nit: str, vistos: dict):
    from django.utils import timezone

    from apps.facturas.models import Factura, NotaCredito
    from apps.facturas.services.business_service import FacturaBusinessService, same_nit
    from services.document_ingest.ingest_service import ingest_document

    fila = {
        "archivo": nombre, "resultado": "", "tipo": "", "numero": "", "cufe": "",
        "fecha_emision": "", "naturaleza": "", "total": "", "detalle": "",
    }  # fmt: skip
    if not contenido:
        fila.update(resultado="INVALIDO", detalle="archivo vacio o zip corrupto")
        return fila
    try:
        payload, codigo = ingest_document(contenido, filename=Path(nombre).name, preview=True)
    except Exception as exc:  # parser: cualquier fallo es INVALIDO, nunca aborta el lote
        fila.update(resultado="INVALIDO", detalle=f"{type(exc).__name__}: {exc}"[:200])
        return fila
    dto = payload.get("dto") or {}
    if codigo >= 400 or not dto:
        fila.update(
            resultado="INVALIDO", detalle=str(payload.get("message") or payload.get("error"))[:200]
        )
        return fila

    tipo_doc = str(dto.get("document_type") or dto.get("type") or "").lower()
    es_nc = "creditnote" in tipo_doc
    es_nd = "debitnote" in tipo_doc
    emisor, receptor = dto.get("emisor") or {}, dto.get("receptor") or {}
    totales = dto.get("totales") or {}
    numero = FacturaBusinessService.normalize_document_number(dto.get("numero"))
    cufe = cufe_de(dto)
    fila.update(
        tipo="NC" if es_nc else "ND" if es_nd else "FE",
        numero=numero, cufe=cufe, fecha_emision=str(dto.get("fecha_emision") or ""),
        total=str(totales.get("total") or ""),
    )  # fmt: skip
    if not numero or not cufe or not dto.get("fecha_emision"):
        fila.update(resultado="INVALIDO", detalle="falta numero, CUFE/CUDE o fecha de emision")
        return fila

    try:
        fecha = datetime.fromisoformat(str(dto["fecha_emision"]))
        if timezone.is_naive(fecha):
            fecha = timezone.make_aware(fecha)
        fecha_local = timezone.localtime(fecha).date()
    except ValueError:
        fila.update(resultado="INVALIDO", detalle=f"fecha ilegible: {dto['fecha_emision']}")
        return fila

    e_raw, r_raw = emisor.get("nit") or "", receptor.get("nit") or ""
    if same_nit(e_raw, empresa_nit):
        fila["naturaleza"] = "VENTA"
    elif same_nit(r_raw, empresa_nit):
        fila["naturaleza"] = "COMPRA"
    else:
        fila.update(resultado="SIN_NATURALEZA", detalle=f"emisor {e_raw} / receptor {r_raw}")
        return fila

    if cufe in vistos:
        fila.update(resultado="DUPLICADO_EN_LOTE", detalle=f"mismo CUFE que {vistos[cufe]}")
        return fila
    vistos[cufe] = nombre

    if es_nc:
        existe = (
            NotaCredito.objects.filter(cude=cufe).exists()
            if hasattr(NotaCredito, "cude")
            else False
        )
    else:
        existe = Factura.objects.filter(cufe=cufe).exists()
    if existe:
        fila.update(resultado="YA_EXISTE", detalle="idempotente: no se vuelve a crear")
        return fila

    if fecha_local.year != anio:
        fila.update(
            resultado="FUERA_DE_EJERCICIO", detalle=f"fecha local {fecha_local} (ejercicio {anio})"
        )
        return fila

    if not (es_nc or es_nd):
        otro = (
            Factura.objects.filter(numero=numero)
            .exclude(cufe=cufe)
            .values_list("cufe", "naturaleza")
            .first()
        )
        if otro:
            fila.update(
                resultado="COLISION_NUMERO", detalle=f"el numero ya lo usa otro CUFE ({otro[1]})"
            )
            return fila
    else:
        ref = dto.get("referencia") or {}
        ref_cufe = ref.get("cufe") or dto.get("ref_factura_cufe")
        ref_num = ref.get("numero") or dto.get("ref_factura_numero")
        en_bd = (
            (ref_cufe and Factura.objects.filter(cufe=ref_cufe).exists())
            or (ref_num and Factura.objects.filter(numero=ref_num).exists())
        )  # fmt: skip
        en_lote = ref_cufe in vistos or any(
            d.get("numero") == ref_num for d in vistos.get("__numeros__", [])
        )
        if not (en_bd or en_lote):
            fila.update(resultado="NC_SIN_FACTURA", detalle=f"referencia {ref_num or ref_cufe}")
            return fila
    vistos.setdefault("__numeros__", []).append({"numero": numero})
    fila.update(resultado="NUEVO", detalle="se crearia")
    return fila


# --------------------------------------------------------------------------------------
# Carga real por lote + reversion
# --------------------------------------------------------------------------------------
ORIGEN = "carga_historica"


def _sha(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


def cargar_lote(items, *, anio: int, mes: int, ejecutar: bool, perfil=None) -> dict:
    """Carga los documentos NUEVO de un mes. `items` = [(nombre, bytes, fila_clasificada)].

    Facturas primero y notas credito/debito al final (la nota se vincula a su factura). Cada archivo va
    en su propio savepoint: uno que falle no tumba el lote. Con `ejecutar=False` no escribe nada.
    """
    from django.db import transaction
    from django.utils import timezone

    from apps.facturas.models import Factura, FacturaImportBatch, FacturaImportRow, NotaCredito
    from apps.facturas.services.business_service import FacturaBusinessService

    items = sorted(items, key=lambda it: (it[2]["tipo"] != "FE", it[2]["fecha_emision"], it[0]))
    resumen = {
        "anio": anio,
        "mes": mes,
        "total": len(items),
        "creados": 0,
        "fallidos": 0,
        "filas": [],
    }
    if not ejecutar or not items:
        resumen["batch"] = None
        return resumen

    previos = FacturaImportBatch.objects.filter(
        source=FacturaImportBatch.Source.CARGA_HISTORICA, metadata__anio=anio, metadata__mes=mes
    ).count()
    huella = "|".join(sorted(_sha(c) for _, c, _ in items))
    batch = FacturaImportBatch.objects.create(
        filename=f"carga_historica_{anio}-{mes:02d}",
        format="xml",
        sha256=_sha(f"{ORIGEN}|{anio}|{mes}|{previos}|{huella}".encode()),
        source=FacturaImportBatch.Source.CARGA_HISTORICA,
        status=FacturaImportBatch.Status.PROCESSING,
        rows_total=len(items),
        created_by=perfil,
        metadata={"tipo": ORIGEN, "ejercicio": anio, "anio": anio, "mes": mes},
    )
    for n, (nombre, contenido, fila) in enumerate(items, start=1):
        base = Path(nombre.replace("\\", "/")).name
        row = FacturaImportRow(
            batch=batch,
            row_number=n,
            raw_data={"archivo": base, "sha256": _sha(contenido), "cufe": fila["cufe"]},
            normalized_data={
                k: fila[k] for k in ("numero", "tipo", "naturaleza", "fecha_emision", "total")
            },
        )
        try:
            with transaction.atomic():
                payload, codigo = FacturaBusinessService.importar_documento(
                    contenido, filename=base, preview=False
                )
                if (
                    codigo not in (200, 201)
                    or payload.get("created") is False
                    or payload.get("error")
                ):
                    raise RuntimeError(f"{codigo} {payload.get('error') or payload.get('message')}")
                if fila["tipo"] == "NC":
                    nota = NotaCredito.objects.select_related("factura").get(cude=fila["cufe"])
                    row.matched_factura = nota.factura
                    row.normalized_data["nota_credito_uuid"] = str(nota.uuid)
                else:
                    row.matched_factura = Factura.objects.get(cufe=fila["cufe"])
                row.status = FacturaImportRow.Status.CREATED
                row.save()
            resumen["creados"] += 1
        except Exception as exc:
            row.status = FacturaImportRow.Status.FAILED
            row.error_code = type(exc).__name__[:50]
            row.error_message = str(exc)[:1000]
            row.matched_factura = None
            row.save()
            resumen["fallidos"] += 1
        resumen["filas"].append((base, row.status, row.error_message))
    batch.rows_created = resumen["creados"]
    batch.rows_invalid = resumen["fallidos"]
    batch.status = (
        FacturaImportBatch.Status.COMPLETED
        if not resumen["fallidos"]
        else FacturaImportBatch.Status.PARTIAL
    )
    batch.finished_at = timezone.now()
    batch.save()
    resumen["batch"] = str(batch.uuid)
    return resumen


def revertir_lote(batch_uuid: str, *, ejecutar: bool) -> dict:
    """Borra lo creado por un lote (solo si nada se apoya en ello) y lo marca CANCELED."""
    from django.db import transaction
    from django.db.models import ProtectedError

    from apps.contabilidad.models import AsientoContable
    from apps.facturas.models import FacturaImportBatch, FacturaImportRow, NotaCredito

    batch = FacturaImportBatch.objects.get(
        uuid=batch_uuid, source=FacturaImportBatch.Source.CARGA_HISTORICA
    )
    if batch.status == FacturaImportBatch.Status.CANCELED:
        return {"batch": batch_uuid, "error": "el lote ya estaba revertido"}
    filas = list(
        batch.rows.filter(status=FacturaImportRow.Status.CREATED).select_related("matched_factura")
    )
    bloqueos = []
    for fila in filas:
        f = fila.matched_factura
        if (
            f is not None
            and AsientoContable.objects.filter(
                documento_origen_modelo__iexact="Factura", documento_origen_id=f.id
            ).exists()
        ):
            bloqueos.append(f"{f.numero}: tiene asiento contable")
    if bloqueos:
        return {"batch": batch_uuid, "bloqueos": bloqueos, "revertidas": 0}
    if not ejecutar:
        return {"batch": batch_uuid, "revertidas": 0, "por_revertir": len(filas)}
    try:
        with transaction.atomic():
            for fila in filas:
                if fila.normalized_data.get("tipo") == "NC":
                    NotaCredito.objects.filter(
                        uuid=fila.normalized_data["nota_credito_uuid"]
                    ).delete()
            for fila in filas:
                if fila.normalized_data.get("tipo") != "NC" and fila.matched_factura_id:
                    fila.matched_factura.delete()
            batch.status = FacturaImportBatch.Status.CANCELED
            batch.metadata = {**batch.metadata, "revertido": True}
            batch.save()
    except ProtectedError as exc:
        return {"batch": batch_uuid, "bloqueos": [str(exc)[:300]], "revertidas": 0}
    return {"batch": batch_uuid, "revertidas": len(filas)}
