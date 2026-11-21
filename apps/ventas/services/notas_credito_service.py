"""
Notas credito de VENTA desde el modulo Ventas (2026-11-21): cargar el XML (o el ZIP de la DIAN/Siigo), leerlo,
vincularlo a su factura de venta y listar cuantas hay y a que factura anula cada una.

No duplica la logica fiscal: el parseo es el pipeline universal (`FacturaBusinessService.importar_documento`
con preview) y la persistencia es la de Facturas (`guardar_desde_dto`: crea la `NotaCredito`, anula la factura si
la cubre, reversa retenciones y devuelve el inventario). Lo nuevo es el registro de cada archivo
(`CargaNotaCredito`): una nota cuya factura no esta en el ERP NO se pierde ni se asume; queda «Pendiente de
factura» y se vincula al sincronizar cuando la factura se cargue (regla del proyecto: sin certeza, revision).
"""

from __future__ import annotations

import hashlib
import io
import logging
import zipfile
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from apps.core.ejercicios import aplicar_ejercicio
from apps.empresa.models import Empresa
from apps.ventas.models import CargaNotaCredito

logger = logging.getLogger("ventas.notas_credito")
E = CargaNotaCredito.Estado
MAX_ARCHIVOS = 50
MAX_BYTES = 5 * 1024 * 1024


def _dec(valor: Any) -> Decimal:
    try:
        return Decimal(str(valor or "0"))
    except InvalidOperation:
        return Decimal("0")


def _facturas():
    # Import diferido: ventas ya depende de facturas en tiempo de ejecucion; evita ciclos de modulo.
    from apps.facturas.models import Factura, NotaCredito
    from apps.facturas.services.business_service import FacturaBusinessService, same_nit

    return Factura, NotaCredito, FacturaBusinessService, same_nit


class NotasCreditoVentaService:
    # ------------------------------------------------------------------ archivos
    @staticmethod
    def expandir_archivos(archivos: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
        """XML sueltos o ZIP (los de la DIAN/Siigo traen XML + PDF): devuelve solo los XML."""
        salida: list[tuple[str, bytes]] = []
        for nombre, contenido in archivos:
            if len(contenido) > MAX_BYTES:
                raise ValidationError({"archivos": f"{nombre}: supera 5 MB."})
            bajo = nombre.lower()
            if bajo.endswith(".zip"):
                try:
                    with zipfile.ZipFile(io.BytesIO(contenido)) as z:
                        for info in z.infolist():
                            if (
                                info.filename.lower().endswith(".xml")
                                and info.file_size <= MAX_BYTES
                            ):
                                salida.append((info.filename.rsplit("/", 1)[-1], z.read(info)))
                except zipfile.BadZipFile as exc:
                    raise ValidationError(
                        {"archivos": f"{nombre}: el ZIP no se puede abrir."}
                    ) from exc
            elif bajo.endswith(".xml"):
                salida.append((nombre, contenido))
            else:
                raise ValidationError({"archivos": f"{nombre}: solo se aceptan .xml o .zip."})
        if not salida:
            raise ValidationError({"archivos": "No llego ningun XML."})
        if len(salida) > MAX_ARCHIVOS:
            raise ValidationError({"archivos": f"Maximo {MAX_ARCHIVOS} notas por carga."})
        return salida

    # ------------------------------------------------------------------ parseo
    @staticmethod
    def parsear(contenido: bytes, nombre: str = "nota.xml") -> dict[str, Any]:
        """Lee el XML de una nota credito (CreditNote o AttachedDocument) sin guardar nada.

        Devuelve {ok, estado?, mensaje?, dto, datos}: `datos` son los campos que muestra la lista.
        """
        _, _, FacturaBS, same_nit = _facturas()
        resultado, code = FacturaBS.importar_documento(contenido, filename=nombre, preview=True)
        if code >= 400 or not isinstance(resultado, dict) or not resultado.get("dto"):
            mensaje = (
                (resultado or {}).get("message") if isinstance(resultado, dict) else None
            ) or "No se pudo leer el XML."
            return {"ok": False, "estado": E.ERROR, "mensaje": str(mensaje)[:500], "datos": {}}
        dto = resultado["dto"]
        tipo = f"{dto.get('document_type') or ''} {dto.get('type') or ''}".lower()
        emisor = dto.get("emisor") or {}
        receptor = dto.get("receptor") or {}
        totales = dto.get("totales") or {}
        ref = dto.get("referencia") or {}
        ident = dto.get("identificadores") or {}
        fecha = (
            parse_datetime(str(dto.get("fecha_emision") or ""))
            if dto.get("fecha_emision")
            else None
        )
        datos = {
            "numero": str(dto.get("numero") or ident.get("numero") or "")[:200],
            "cude": str(ident.get("cude") or ident.get("cufe") or "")[:200],
            "fecha_emision": fecha,
            "cliente_nit": str(receptor.get("nit") or "")[:40],
            "cliente_nombre": str(receptor.get("razon_social") or "")[:255],
            "subtotal": _dec(totales.get("subtotal")),
            "impuestos": _dec(totales.get("impuestos")),
            "total": _dec(totales.get("total")),
            "motivo": str(dto.get("motivo") or ""),
            "ref_factura_numero": str(ref.get("numero") or dto.get("ref_factura_numero") or "")[
                :200
            ],
            "ref_factura_cufe": str(ref.get("cufe") or dto.get("ref_factura_cufe") or "")[:200],
        }
        if "creditnote" not in tipo:
            return {
                "ok": False,
                "estado": E.NO_ES_NOTA,
                "mensaje": f"El archivo es un documento «{dto.get('type') or 'desconocido'}», no una nota credito.",
                "dto": dto,
                "datos": datos,
            }
        empresa = Empresa.get_solo()
        if empresa is None or not same_nit(emisor.get("nit"), empresa.nit):
            return {
                "ok": False,
                "estado": E.AJENA,
                "mensaje": f"La emitio el NIT {emisor.get('nit') or '(sin NIT)'}: no es una nota de venta de la empresa.",
                "dto": dto,
                "datos": datos,
            }
        if not datos["numero"] or not (datos["ref_factura_numero"] or datos["ref_factura_cufe"]):
            return {
                "ok": False,
                "estado": E.ERROR,
                "mensaje": "La nota no trae su numero o la factura que anula.",
                "dto": dto,
                "datos": datos,
            }
        return {"ok": True, "dto": dto, "datos": datos}

    # ------------------------------------------------------------------ procesamiento
    @staticmethod
    def _factura_referida(datos: dict[str, Any]):
        Factura, *_ = _facturas()
        qs = Factura.objects.filter(naturaleza="VENTA").exclude(tipo="NC")
        if datos["ref_factura_cufe"]:
            f = qs.filter(cufe=datos["ref_factura_cufe"]).first()
            if f:
                return f
        if datos["ref_factura_numero"]:
            return qs.filter(numero=datos["ref_factura_numero"]).first()
        return None

    @staticmethod
    def _procesar(carga: CargaNotaCredito, contenido: bytes) -> CargaNotaCredito:
        Factura, NotaCredito, FacturaBS, _ = _facturas()
        leido = NotasCreditoVentaService.parsear(contenido, carga.nombre_archivo)
        for campo, valor in leido.get("datos", {}).items():
            setattr(carga, campo, valor if valor is not None else getattr(carga, campo))
        carga.procesado_en = timezone.now()
        if not leido["ok"]:
            carga.estado, carga.mensaje = leido["estado"], leido["mensaje"]
            carga.save()
            return carga

        datos = leido["datos"]
        existente = (
            NotaCredito.objects.filter(cude=datos["cude"]).first() if datos["cude"] else None
        ) or NotaCredito.objects.filter(numero=datos["numero"]).first()
        if existente:
            carga.estado, carga.nota_credito = E.VINCULADA, existente
            carga.mensaje = (
                f"La nota ya estaba en el ERP, vinculada a la factura {existente.factura.numero}."
            )
            carga.save()
            return carga

        factura = NotasCreditoVentaService._factura_referida(datos)
        if factura is None:
            carga.estado = E.PENDIENTE_FACTURA
            carga.mensaje = (
                f"La factura {datos['ref_factura_numero'] or datos['ref_factura_cufe'][:16]} no esta en el ERP: "
                "cargue su XML en Facturas y luego pulse «Sincronizar»."
            )
            carga.save()
            return carga
        otra = NotaCredito.objects.filter(factura=factura).first()
        if otra:
            carga.estado = E.CONFLICTO
            carga.mensaje = f"La factura {factura.numero} ya tiene la nota credito {otra.numero}; el ERP admite una por factura."
            carga.save()
            return carga

        xml_text = contenido.decode("utf-8", errors="ignore")
        payload, code = FacturaBS.guardar_desde_dto(
            leido["dto"], xml_text=xml_text, file_bytes=contenido
        )
        nota = (
            NotaCredito.objects.filter(cude=datos["cude"]).first() if datos["cude"] else None
        ) or NotaCredito.objects.filter(numero=datos["numero"]).first()
        if code in (200, 201) and nota:
            carga.estado, carga.nota_credito = E.VINCULADA, nota
            carga.mensaje = f"Vinculada a la factura {factura.numero}."
        else:
            carga.estado = E.CONFLICTO
            mensaje = payload.get("message") if isinstance(payload, dict) else None
            carga.mensaje = f"Facturas la rechazo: {mensaje or code}"[:500]
        carga.save()
        logger.info("nc_venta_procesada", extra={"numero": carga.numero, "estado": carga.estado})
        return carga

    @staticmethod
    def cargar(archivos: list[tuple[str, bytes]], *, perfil=None) -> list[CargaNotaCredito]:
        """Procesa cada XML (los ZIP se abren). Idempotente por sha256: un archivo ya subido se reprocesa
        solo si estaba pendiente; si ya quedo vinculado devuelve su registro sin repetir nada."""
        resultados = []
        for nombre, contenido in NotasCreditoVentaService.expandir_archivos(archivos):
            sha = hashlib.sha256(contenido).hexdigest()
            carga = CargaNotaCredito.objects.filter(sha256=sha).first()
            if carga and carga.estado == E.VINCULADA:
                resultados.append(carga)
                continue
            if carga is None:
                carga = CargaNotaCredito(
                    nombre_archivo=nombre[:255],
                    sha256=sha,
                    xml_content=contenido.decode("utf-8", errors="ignore"),
                    estado=E.ERROR,
                    subido_por=perfil,
                )
            resultados.append(NotasCreditoVentaService._procesar(carga, contenido))
        return resultados

    @staticmethod
    def sincronizar() -> dict[str, int]:
        """Reintenta las notas pendientes de factura (y los conflictos, por si se resolvieron)."""
        conteo = {"revisadas": 0, "vinculadas": 0}
        for carga in CargaNotaCredito.objects.filter(
            estado__in=(E.PENDIENTE_FACTURA, E.CONFLICTO)
        ).exclude(xml_content=""):
            conteo["revisadas"] += 1
            NotasCreditoVentaService._procesar(carga, carga.xml_content.encode("utf-8"))
            if carga.estado == E.VINCULADA:
                conteo["vinculadas"] += 1
        return conteo

    # ------------------------------------------------------------------ lectura
    @staticmethod
    def listado(buscar: str = "") -> dict[str, Any]:
        """Notas credito de venta del ejercicio (vinculadas) + las cargas que no se pudieron vincular."""
        Factura, NotaCredito, *_ = _facturas()
        from apps.ventas.models import Venta

        notas = aplicar_ejercicio(
            NotaCredito.objects.filter(factura__naturaleza="VENTA").select_related("factura"),
            "fecha_emision",
        )
        if buscar:
            notas = notas.filter(
                Q(numero__icontains=buscar)
                | Q(factura__numero__icontains=buscar)
                | Q(factura__receptor_razon_social__icontains=buscar)
            )
        notas = list(notas.order_by("-fecha_emision"))
        ventas = {
            v.factura_asociada_id: v
            for v in Venta.objects.filter(
                factura_asociada_id__in=[n.factura_id for n in notas]
            ).only("uuid", "estado", "factura_asociada_id")
        }
        cargadas_aqui = set(
            CargaNotaCredito.objects.filter(nota_credito__in=notas).values_list(
                "nota_credito_id", flat=True
            )
        )
        filas = []
        for n in notas:
            f = n.factura
            v = ventas.get(f.id)
            filas.append(
                {
                    "uuid": str(n.uuid),
                    "estado": E.VINCULADA,
                    "numero": n.numero,
                    "fecha": timezone.localtime(n.fecha_emision).date().isoformat()
                    if n.fecha_emision
                    else None,
                    "cliente": f.receptor_razon_social,
                    "cliente_nit": f.receptor_nit,
                    "subtotal": str(n.subtotal),
                    "impuestos": str(n.impuestos),
                    "total": str(n.total),
                    "motivo": n.motivo,
                    "factura": {
                        "uuid": str(f.uuid),
                        "numero": f.numero,
                        "fecha": timezone.localtime(f.fecha_emision).date().isoformat()
                        if f.fecha_emision
                        else None,
                        "total": str(f.total),
                        "estado": f.estado,
                        "anulada_por_completo": n.total >= f.total,
                    },
                    "venta": {"uuid": str(v.uuid), "estado": v.estado} if v else None,
                    "origen": "VENTAS" if n.id in cargadas_aqui else "FACTURAS",
                    "mensaje": "",
                }
            )
        pendientes = CargaNotaCredito.objects.exclude(estado=E.VINCULADA)
        if buscar:
            pendientes = pendientes.filter(
                Q(numero__icontains=buscar)
                | Q(ref_factura_numero__icontains=buscar)
                | Q(cliente_nombre__icontains=buscar)
            )
        for c in pendientes.order_by("-created_at"):
            filas.append(
                {
                    "uuid": str(c.uuid),
                    "estado": c.estado,
                    "numero": c.numero or c.nombre_archivo,
                    "fecha": timezone.localtime(c.fecha_emision).date().isoformat()
                    if c.fecha_emision
                    else None,
                    "cliente": c.cliente_nombre,
                    "cliente_nit": c.cliente_nit,
                    "subtotal": str(c.subtotal),
                    "impuestos": str(c.impuestos),
                    "total": str(c.total),
                    "motivo": c.motivo,
                    "factura": {"numero": c.ref_factura_numero, "cufe": c.ref_factura_cufe}
                    if (c.ref_factura_numero or c.ref_factura_cufe)
                    else None,
                    "venta": None,
                    "origen": "VENTAS",
                    "mensaje": c.mensaje,
                }
            )
        valor = sum((n.total for n in notas), Decimal("0"))
        return {
            "kpis": {
                "notas": len(notas),
                "valor_total": str(valor),
                "facturas_anuladas": sum(1 for n in notas if n.total >= n.factura.total),
                "pendientes_factura": CargaNotaCredito.objects.filter(
                    estado=E.PENDIENTE_FACTURA
                ).count(),
                "con_problema": CargaNotaCredito.objects.filter(
                    estado__in=(E.CONFLICTO, E.NO_ES_NOTA, E.AJENA, E.ERROR)
                ).count(),
                "valor_pendiente": str(
                    CargaNotaCredito.objects.filter(estado=E.PENDIENTE_FACTURA).aggregate(
                        s=Sum("total")
                    )["s"]
                    or Decimal("0")
                ),
            },
            "filas": filas,
        }
