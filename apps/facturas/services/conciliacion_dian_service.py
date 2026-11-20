"""
Conciliacion de un lote importado de la DIAN (listado o reporte) contra las facturas del ERP (conector DIAN, Fase 2).

SOLO LECTURA sobre el ERP: no crea ni modifica facturas, terceros ni asientos. Escribe unicamente su propio
resultado (`ConciliacionDian` y sus lineas). Las reglas y los estados estan en `DIAN_RECONCILIATION_RULES.md`:

- R1  documento de la fuente que el ERP no tiene            -> POR_REVISAR
- R2  factura del ERP que la fuente no trae                 -> POR_REVISAR solo si la cobertura es COMPLETA y el
                                                               periodo la cubre; si no, SIN_COBERTURA
- R3  identidad: CUFE -> CUDE -> numero + NIT (como `match_row`, pero por lotes)
- R4  importes (hoy solo el total: los listados no traen base ni IVA) dentro de la tolerancia, en `Decimal`
- R6  fecha y terceros distintos
- R7  modalidad del IVA (AIU o normal) por confirmar en Facturas -> POR_REVISAR aunque el total cuadre
- R8  estado contable del documento (informativo; no cambia el estado de la linea)
- R9  la fuente ya se rechaza en el importador si es de otro NIT
- R10 una factura que salio de un listado sin XML no es contraparte independiente de ese mismo listado

No se declara ausente en la DIAN lo que la fuente, por su cobertura, no puede demostrar.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from django.apps import apps as django_apps
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.empresa.models import Empresa
from apps.facturas.models import (
    ConciliacionDian,
    ConciliacionDianLinea,
    Factura,
    FacturaImportBatch,
    FacturaImportRow,
    NotaCredito,
)
from apps.facturas.services.business_service import same_nit

logger = logging.getLogger("facturas.conciliacion_dian")

TOLERANCIA_DOCUMENTO = Decimal("1.00")  # a aprobar por el responsable contable (reglas, seccion 3)
LOTE_CONSULTA = 1000
E = ConciliacionDianLinea.Estado
C = ConciliacionDianLinea.Contabilidad
# Lo que los listados DIAN no traen: no se compara y se dice.
NO_COMPARADO = ["subtotal", "descuentos", "iva", "retenciones"]


def _decimal(valor: Any) -> Decimal | None:
    if valor in (None, ""):
        return None
    try:
        return Decimal(str(valor))
    except InvalidOperation:
        return None


def _fecha(valor: Any) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _en_lotes(valores: list[str]):
    for i in range(0, len(valores), LOTE_CONSULTA):
        yield valores[i : i + LOTE_CONSULTA]


class ConciliacionDianService:
    # ------------------------------------------------------------------ entrada
    @staticmethod
    def ejecutar(
        batch: FacturaImportBatch,
        *,
        cobertura: str = ConciliacionDian.Cobertura.PARCIAL,
        periodo_inicio: date | None = None,
        periodo_fin: date | None = None,
        perfil=None,
    ) -> ConciliacionDian:
        empresa = Empresa.get_solo()
        if empresa is None:
            raise ValidationError({"empresa": "Configura primero los datos de la empresa (NIT)."})
        if batch.status == FacturaImportBatch.Status.FAILED:
            raise ValidationError(
                {"batch": "El lote fallo al importarse: no hay nada que conciliar."}
            )
        filas = list(batch.rows.order_by("row_number"))
        if not filas:
            raise ValidationError({"batch": "El lote no tiene filas."})

        fechas = [
            f for f in (_fecha((r.normalized_data or {}).get("issue_date")) for r in filas) if f
        ]
        inicio = periodo_inicio or (min(fechas) if fechas else None)
        fin = periodo_fin or (max(fechas) if fechas else None)
        if inicio and fin and inicio > fin:
            raise ValidationError({"periodo": "El inicio del periodo es posterior a su fin."})

        avisos: list[str] = []
        if cobertura == ConciliacionDian.Cobertura.COMPLETA and not (inicio and fin):
            raise ValidationError(
                {"periodo": "Una cobertura completa necesita el periodo que cubre."}
            )
        if cobertura == ConciliacionDian.Cobertura.PARCIAL:
            avisos.append(
                "Cobertura parcial: las facturas del ERP que la fuente no trae quedan «Sin cobertura»; "
                "no se declaran ausentes en la DIAN."
            )

        with transaction.atomic():
            conciliacion = ConciliacionDian.objects.create(
                batch=batch,
                cobertura=cobertura,
                periodo_inicio=inicio,
                periodo_fin=fin,
                tolerancia_documento=TOLERANCIA_DOCUMENTO,
                creado_por=perfil,
            )
            lineas = ConciliacionDianService._conciliar(
                conciliacion, filas, empresa, inicio, fin, cobertura
            )
            ConciliacionDianLinea.objects.bulk_create(lineas, batch_size=500)
            conciliacion.conteos = ConciliacionDianService._conteos(lineas)
            conciliacion.avisos = avisos + ConciliacionDianService._avisos(lineas)
            conciliacion.save(update_fields=["conteos", "avisos", "updated_at"])
        logger.info(
            "conciliacion_dian_ok",
            extra={"conciliacion": str(conciliacion.uuid), "conteos": conciliacion.conteos},
        )
        return conciliacion

    # ------------------------------------------------------------------ nucleo
    @staticmethod
    def _conciliar(
        conciliacion, filas, empresa, inicio, fin, cobertura
    ) -> list[ConciliacionDianLinea]:
        normalizadas = [(f, f.normalized_data or {}) for f in filas]
        facturas_por_cufe, notas_por_cude, facturas_por_numero = ConciliacionDianService._indices(
            [n for _, n in normalizadas]
        )
        lineas: list[ConciliacionDianLinea] = []
        usadas: set[int] = set()
        vistas: dict[str, int] = {}

        for fila, n in normalizadas:
            naturaleza = ConciliacionDianService._naturaleza(n, empresa)
            identidad = n.get("cufe") or n.get("cude") or n.get("document_number") or ""
            fuente = {
                "numero": n.get("document_number"),
                "fecha": n.get("issue_date"),
                "total": n.get("total"),
                "emisor_nit": n.get("emitter_nit"),
                "receptor_nit": n.get("receiver_nit"),
                "cufe": n.get("cufe"),
            }
            base = {
                "conciliacion": conciliacion,
                "fila": fila,
                "naturaleza": naturaleza or "",
                "identidad": identidad[:120],
                "valores_fuente": fuente,
            }
            if fila.status == FacturaImportRow.Status.INVALID or not identidad:
                lineas.append(
                    ConciliacionDianLinea(
                        **base,
                        regla="R3",
                        estado=E.POR_REVISAR,
                        mensaje="Fila sin identidad documental utilizable (sin CUFE ni numero).",
                    )
                )
                continue
            if identidad in vistas:
                lineas.append(
                    ConciliacionDianLinea(
                        **base,
                        regla="R3",
                        estado=E.POR_REVISAR,
                        mensaje=f"Documento repetido en el archivo (primera aparicion: fila {vistas[identidad]}).",
                    )
                )
                continue
            vistas[identidad] = fila.row_number
            if naturaleza is None:
                lineas.append(
                    ConciliacionDianLinea(
                        **base,
                        regla="R3",
                        estado=E.POR_REVISAR,
                        mensaje="Ni el emisor ni el receptor del documento son la empresa.",
                    )
                )
                continue

            factura, por = ConciliacionDianService._buscar(
                n, facturas_por_cufe, notas_por_cude, facturas_por_numero
            )
            if factura is None:
                lineas.append(
                    ConciliacionDianLinea(
                        **base,
                        regla="R1",
                        estado=E.POR_REVISAR,
                        mensaje="La fuente lo trae y el ERP no lo tiene: falta cargar su XML.",
                    )
                )
                continue
            usadas.add(factura.id)
            lineas.append(ConciliacionDianService._comparar(base, n, factura, por, naturaleza))

        # R8: estado contable de lo emparejado
        ConciliacionDianService._contabilidad(lineas)
        # R2: facturas del ERP que la fuente no trajo
        lineas.extend(
            ConciliacionDianService._solo_erp(
                conciliacion, lineas, usadas, inicio, fin, cobertura, normalizadas, empresa
            )
        )
        return lineas

    @staticmethod
    def _naturaleza(n: dict[str, Any], empresa: Empresa) -> str | None:
        if n.get("receiver_nit") and same_nit(n["receiver_nit"], empresa.nit):
            return "COMPRA"
        if n.get("emitter_nit") and same_nit(n["emitter_nit"], empresa.nit):
            return "VENTA"
        return None

    @staticmethod
    def _indices(normalizadas: list[dict[str, Any]]):
        cufes = sorted({n["cufe"] for n in normalizadas if n.get("cufe")})
        cudes = sorted({n["cude"] for n in normalizadas if n.get("cude")})
        numeros = sorted({n["document_number"] for n in normalizadas if n.get("document_number")})
        por_cufe: dict[str, Factura] = {}
        por_cude: dict[str, Factura] = {}
        por_numero: dict[str, Factura] = {}
        for lote in _en_lotes(cufes):
            for f in Factura.objects.filter(cufe__in=lote):
                por_cufe[f.cufe] = f
        for lote in _en_lotes(cudes):
            for nota in NotaCredito.objects.filter(cude__in=lote).select_related("factura"):
                if nota.factura_id:
                    por_cude[nota.cude] = nota.factura
        for lote in _en_lotes(numeros):
            for f in Factura.objects.filter(numero__in=lote):
                por_numero[f.numero] = f
        return por_cufe, por_cude, por_numero

    @staticmethod
    def _buscar(n, por_cufe, por_cude, por_numero) -> tuple[Factura | None, str]:
        if n.get("cufe") and n["cufe"] in por_cufe:
            return por_cufe[n["cufe"]], "CUFE"
        if n.get("cude") and n["cude"] in por_cude:
            return por_cude[n["cude"]], "CUDE"
        numero = n.get("document_number")
        if numero and numero in por_numero:
            f = por_numero[numero]
            confirmado = (n.get("emitter_nit") and same_nit(n["emitter_nit"], f.emisor_nit)) or (
                n.get("receiver_nit") and same_nit(n["receiver_nit"], f.receptor_nit)
            )
            return f, "NUMERO" if confirmado else "NUMERO_SIN_NIT"
        return None, ""

    @staticmethod
    def _comparar(base, n, factura: Factura, por: str, naturaleza: str) -> ConciliacionDianLinea:
        total_fuente = _decimal(n.get("total"))
        diferencias: list[dict[str, Any]] = []
        erp = {
            "numero": factura.numero,
            "fecha": timezone.localtime(factura.fecha_emision).date().isoformat()
            if factura.fecha_emision
            else None,
            "total": str(factura.total),
            "emisor_nit": factura.emisor_nit,
            "receptor_nit": factura.receptor_nit,
            "cufe": factura.cufe,
            "origen": factura.source_system,
            "modalidad_iva": factura.modalidad_iva,
        }
        conflicto = False

        if por == "NUMERO_SIN_NIT":
            return ConciliacionDianLinea(
                **base,
                factura=factura,
                regla="R3",
                estado=E.CONFLICTO,
                valores_erp=erp,
                mensaje="Mismo numero, pero ningun NIT lo confirma: puede ser otro documento.",
            )
        # terceros (R6); con CUFE exacto un NIT distinto es un conflicto, no un detalle
        for campo_f, campo_e in (("emisor_nit", "emitter_nit"), ("receptor_nit", "receiver_nit")):
            dato = n.get(campo_e)
            if dato and not same_nit(dato, getattr(factura, campo_f)):
                diferencias.append(
                    {
                        "campo": campo_f,
                        "fuente": dato,
                        "erp": getattr(factura, campo_f),
                        "regla": "R6",
                    }
                )
                conflicto = conflicto or por in ("CUFE", "CUDE")
        fecha_fuente = _fecha(n.get("issue_date"))
        if fecha_fuente and erp["fecha"] and fecha_fuente.isoformat() != erp["fecha"]:
            diferencias.append(
                {
                    "campo": "fecha",
                    "fuente": fecha_fuente.isoformat(),
                    "erp": erp["fecha"],
                    "regla": "R6",
                }
            )
        # importes (R4): hoy solo el total
        if total_fuente is not None:
            delta = factura.total - total_fuente
            if abs(delta) > TOLERANCIA_DOCUMENTO:
                diferencias.append(
                    {
                        "campo": "total",
                        "fuente": str(total_fuente),
                        "erp": str(factura.total),
                        "diferencia": str(delta),
                        "regla": "R4",
                    }
                )
        # modalidad del IVA (R7): una factura con nota AIU sin la base reducida (o al reves) queda por
        # revisar aunque el total cuadre; se corrige confirmando la modalidad en Facturas (no por propuesta).
        if factura.modalidad_iva == Factura.ModalidadIva.REVISAR:
            diferencias.append(
                {
                    "campo": "modalidad_iva",
                    "fuente": None,
                    "erp": factura.modalidad_iva,
                    "regla": "R7",
                    "detalle": "Modalidad del IVA (AIU o normal) por confirmar en Facturas.",
                }
            )
        erp["no_comparado"] = NO_COMPARADO

        if conflicto:
            estado, mensaje = E.CONFLICTO, "El mismo CUFE trae datos incompatibles con el ERP."
        elif factura.source_system == Factura.SourceSystem.DIAN_LISTADO:
            estado = E.POR_REVISAR
            mensaje = "La factura del ERP salio de un listado DIAN sin XML: no es una contraparte independiente."
        elif diferencias and all(d["regla"] == "R7" for d in diferencias):
            estado = E.POR_REVISAR
            mensaje = (
                "La modalidad del IVA (AIU o normal) esta por confirmar: confirmela en Facturas "
                "(filtro «Revisar AIU»)."
            )
        elif diferencias:
            estado, mensaje = E.POR_REVISAR, "Hay diferencias con el ERP."
        else:
            estado, mensaje = E.CONCILIADO, ""
        return ConciliacionDianLinea(
            **base,
            factura=factura,
            regla=(
                "R3"
                if conflicto or not diferencias
                else ("R7" if all(d["regla"] == "R7" for d in diferencias) else "R4")
            ),
            estado=estado,
            valores_erp=erp,
            diferencias=diferencias,
            mensaje=mensaje,
        )

    @staticmethod
    def _contabilidad(lineas: list[ConciliacionDianLinea]) -> None:
        ids = [x.factura_id for x in lineas if x.factura_id]
        if not ids:
            return
        Asiento = django_apps.get_model("contabilidad", "AsientoContable")
        estado_por_id: dict[int, str] = {}
        for lote in _en_lotes(ids):
            filas = Asiento.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id__in=lote,
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", "estado")
            for pk, estado in filas:
                # Si hay varios, manda el mas avanzado (APROBADO sobre BORRADOR)
                if estado_por_id.get(pk) != "APROBADO":
                    estado_por_id[pk] = estado
        for linea in lineas:
            if not linea.factura_id:
                continue
            estado = estado_por_id.get(linea.factura_id)
            linea.contabilidad = (
                C.SIN_ASIENTO
                if estado is None
                else (C.ASIENTO_APROBADO if estado == "APROBADO" else C.ASIENTO_BORRADOR)
            )

    @staticmethod
    def _solo_erp(conciliacion, lineas, usadas, inicio, fin, cobertura, normalizadas, empresa):
        """R2: facturas del ERP del periodo que la fuente no trajo."""
        if not (inicio and fin):
            return []
        naturalezas = {x.naturaleza for x in lineas if x.naturaleza and x.fila_id is not None}
        if not naturalezas:
            return []
        candidatas = Factura.objects.filter(
            naturaleza__in=naturalezas,
            tipo="FE",
            estado="ACEPTADA",
            fecha_emision__date__range=(inicio, fin),
        ).exclude(id__in=usadas)
        completa = cobertura == ConciliacionDian.Cobertura.COMPLETA
        resultado = []
        for f in candidatas.iterator():
            resultado.append(
                ConciliacionDianLinea(
                    conciliacion=conciliacion,
                    factura=f,
                    regla="R2",
                    estado=E.POR_REVISAR if completa else E.SIN_COBERTURA,
                    naturaleza=f.naturaleza,
                    identidad=(f.cufe or f.numero)[:120],
                    valores_erp={
                        "numero": f.numero,
                        "fecha": timezone.localtime(f.fecha_emision).date().isoformat()
                        if f.fecha_emision
                        else None,
                        "total": str(f.total),
                        "emisor_nit": f.emisor_nit,
                        "receptor_nit": f.receptor_nit,
                        "cufe": f.cufe,
                        "origen": f.source_system,
                    },
                    mensaje=(
                        "El ERP lo tiene y la fuente (cobertura completa) no lo trae."
                        if completa
                        else "El ERP lo tiene; la fuente es parcial y no permite afirmar que falte en la DIAN."
                    ),
                )
            )
        ConciliacionDianService._contabilidad(resultado)
        return resultado

    # ------------------------------------------------------------------ resumen
    @staticmethod
    def _conteos(lineas: list[ConciliacionDianLinea]) -> dict[str, Any]:
        por_estado = Counter(x.estado for x in lineas)
        por_regla = Counter(x.regla for x in lineas if x.estado != E.CONCILIADO)
        por_conta = Counter(x.contabilidad for x in lineas if x.factura_id)
        return {
            "lineas": len(lineas),
            "por_estado": dict(por_estado),
            "por_regla": dict(por_regla),
            "contabilidad": dict(por_conta),
        }

    @staticmethod
    def _avisos(lineas: list[ConciliacionDianLinea]) -> list[str]:
        avisos = [
            "Solo se compara el total: los listados DIAN no traen base, IVA ni retenciones "
            f"({', '.join(NO_COMPARADO)})."
        ]
        sin_asiento = sum(1 for x in lineas if x.contabilidad == C.SIN_ASIENTO)
        borrador = sum(1 for x in lineas if x.contabilidad == C.ASIENTO_BORRADOR)
        if sin_asiento:
            avisos.append(f"{sin_asiento} documentos emparejados no tienen asiento contable.")
        if borrador:
            avisos.append(
                f"{borrador} documentos emparejados tienen el asiento en BORRADOR (sin aprobar)."
            )
        return avisos
