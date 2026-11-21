"""
Buscar notas credito en los buzones de correo desde Ventas > Notas credito (2026-11-21).

Reusa el mail digester tal cual (Facturas, Fase 6): `iniciar_escaneo` recorre cada buzon por meses en segundo plano
(Celery), es de SOLO LECTURA (no marca ni mueve correos) y deja cada XML en la bandeja
(`MailIngestionCandidate`, unica por sha256: nada se duplica entre busquedas). Este servicio solo agrega:
- lanzar el escaneo en varios buzones a la vez y seguir su progreso;
- filtrar en la bandeja los adjuntos que son NOTAS CREDITO (emitidas por la empresa o recibidas);
- cargar las emitidas seleccionadas con `NotasCreditoVentaService.cargar` (vincula, deja pendiente o pide
  asociacion, segun el caso) y reflejar el resultado en el candidato.
Si la limpieza nocturna ya vacio el XML del candidato, se lee el original exportado a disco (MailAttachmentRecord).
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from django.db.models import Q
from rest_framework.exceptions import ValidationError

from apps.empresa.models import Empresa, MailInboxConfig

logger = logging.getLogger("ventas.notas_credito_correo")
MAX_IMPORTAR = 50


def _mail():
    # Import diferido (ventas -> facturas solo en tiempo de ejecucion).
    from apps.facturas.models import (
        Factura,
        MailAttachmentRecord,
        MailIngestionCandidate,
        NotaCredito,
    )
    from apps.facturas.services import mail_ingestion_service
    from apps.facturas.services.business_service import same_nit

    return (
        Factura,
        MailAttachmentRecord,
        MailIngestionCandidate,
        NotaCredito,
        mail_ingestion_service,
        same_nit,
    )


class NotasCreditoCorreoService:
    @staticmethod
    def buzones() -> list[dict[str, str]]:
        return [
            {"uuid": str(c.uuid), "nombre": c.nombre, "email": c.email_address}
            for c in MailInboxConfig.objects.filter(is_active=True).order_by("id")
        ]

    @staticmethod
    def buscar(
        desde: date, hasta: date, buzones: list[str] | None = None, *, perfil=None
    ) -> list[dict[str, Any]]:
        """Lanza un escaneo por meses en cada buzon (todos los activos si no se eligen). Un buzon ocupado o sin cola
        no detiene a los demas: se informa por buzon."""
        *_, mail, _ = _mail()
        if desde > hasta:
            raise ValidationError({"desde": "La fecha inicial es posterior a la final."})
        activos = {b["uuid"]: b for b in NotasCreditoCorreoService.buzones()}
        elegidos = buzones or list(activos)
        resultado = []
        for uuid in elegidos:
            if uuid not in activos:
                raise ValidationError({"buzones": f"Buzon inexistente o inactivo: {uuid}"})
            fila = {"buzon": activos[uuid]["email"], "uuid": uuid}
            try:
                scan_id, _run = mail.iniciar_escaneo(
                    config_uuid=uuid,
                    date_from=desde,
                    date_to=hasta,
                    started_by=perfil,
                    tipo="mes",
                )
                fila["scan_id"] = scan_id
            except mail.IngestaEnCursoError:
                fila["error"] = "El buzon ya tiene una busqueda en curso: espere a que termine."
            except Exception as exc:  # cola caida u otro fallo de un buzon: los demas siguen
                logger.warning("nc_correo_buscar_fallo", extra={"buzon": uuid, "error": str(exc)})
                fila["error"] = str(exc)[:300] or "No se pudo iniciar la busqueda."
            resultado.append(fila)
        return resultado

    @staticmethod
    def progreso(scan_ids: list[str]) -> list[dict[str, Any]]:
        *_, mail, _ = _mail()
        return [r for r in (mail.resumen_escaneo(s) for s in scan_ids if s) if r]

    # ------------------------------------------------------------------ bandeja
    @staticmethod
    def _qs_notas():
        _, _, Candidato, *_ = _mail()
        return Candidato.objects.filter(
            Q(xml_text__contains="CreditNote")
            | Q(dto__type="creditnote")
            | Q(numero__istartswith="NC")
        ).exclude(status__in=("IGNORED", "UNSUPPORTED_FORMAT"))

    @staticmethod
    def candidatos(*, solo_pendientes: bool = True) -> dict[str, Any]:
        """Notas credito halladas en los correos, marcando si ya estan en el ERP y si las emitio la empresa."""
        _, _, _, NotaCredito, _, same_nit = _mail()
        from apps.ventas.models import CargaNotaCredito

        empresa = Empresa.get_solo()
        filas = []
        for c in NotasCreditoCorreoService._qs_notas().order_by("fecha_emision", "numero"):
            emitida = bool(empresa and same_nit(c.emisor_nit, empresa.nit))
            nota = None
            if c.cufe:
                nota = NotaCredito.objects.filter(cude=c.cufe).select_related("factura").first()
            if nota is None and c.numero and emitida:
                nota = NotaCredito.objects.filter(numero=c.numero).select_related("factura").first()
            carga = CargaNotaCredito.objects.filter(cude=c.cufe).first() if c.cufe else None
            en_erp = nota is not None
            if solo_pendientes and en_erp:
                continue
            filas.append(
                {
                    "uuid": str(c.uuid),
                    "numero": c.numero,
                    "fecha": c.fecha_emision.isoformat() if c.fecha_emision else None,
                    "emitida": emitida,
                    "tercero": c.receptor_razon_social if emitida else c.emisor_razon_social,
                    "tercero_nit": c.receptor_nit if emitida else c.emisor_nit,
                    "total": str(c.total) if c.total is not None else None,
                    "estado_bandeja": c.status,
                    "mensaje_bandeja": c.validation_message or "",
                    "en_erp": en_erp,
                    "factura": nota.factura.numero if nota else None,
                    "registro_ventas": carga.estado if carga else None,
                    "asunto": c.asunto,
                    "recibido": c.received_at.date().isoformat() if c.received_at else None,
                }
            )
        return {
            "total": len(filas),
            "emitidas": sum(1 for f in filas if f["emitida"]),
            "recibidas": sum(1 for f in filas if not f["emitida"]),
            "filas": filas,
        }

    @staticmethod
    def _contenido(candidato) -> tuple[str, bytes] | None:
        """XML del candidato; si la limpieza ya lo vacio, el original exportado (XML o el ZIP que lo traia)."""
        _, Registro, *_ = _mail()
        nombre = (
            candidato.internal_filename
            or candidato.source_filename
            or f"{candidato.numero or 'nota'}.xml"
        )
        if candidato.xml_text:
            return nombre.rsplit("/", 1)[-1], candidato.xml_text.encode("utf-8")
        from services.maildigester import almacen

        for reg in Registro.objects.filter(candidate=candidato).exclude(stored_path=""):
            try:
                contenido = almacen.leer_original(reg.stored_path)
            except OSError, ValueError:
                continue
            return (reg.filename or nombre), contenido
        return None

    @staticmethod
    def importar(uuids: list[str], *, perfil=None) -> dict[str, Any]:
        """Carga en Ventas > Notas credito las notas EMITIDAS elegidas. Las recibidas se cargan desde la bandeja
        de Facturas (son compras)."""
        Factura, _, Candidato, *_ = _mail()
        from apps.ventas.models import CargaNotaCredito
        from apps.ventas.services.notas_credito_service import NotasCreditoVentaService

        if not uuids:
            raise ValidationError({"candidatos": "Seleccione al menos una nota."})
        if len(uuids) > MAX_IMPORTAR:
            raise ValidationError({"candidatos": f"Maximo {MAX_IMPORTAR} notas por vez."})
        empresa = Empresa.get_solo()
        resultados = []
        for uuid in uuids:
            c = NotasCreditoCorreoService._qs_notas().filter(uuid=uuid).first()
            if c is None:
                resultados.append(
                    {
                        "uuid": uuid,
                        "estado": "NO_ENCONTRADA",
                        "mensaje": "No es una nota de la bandeja.",
                    }
                )
                continue
            from apps.facturas.services.business_service import same_nit

            if not (empresa and same_nit(c.emisor_nit, empresa.nit)):
                resultados.append(
                    {
                        "uuid": uuid,
                        "numero": c.numero,
                        "estado": "RECIBIDA",
                        "mensaje": "Es una nota de un proveedor: se carga desde la bandeja de Facturas.",
                    }
                )
                continue
            archivo = NotasCreditoCorreoService._contenido(c)
            if archivo is None:
                resultados.append(
                    {
                        "uuid": uuid,
                        "numero": c.numero,
                        "estado": "SIN_ARCHIVO",
                        "mensaje": "El XML ya no esta disponible.",
                    }
                )
                continue
            cargas = NotasCreditoVentaService.cargar([archivo], perfil=perfil)
            carga = next(
                (x for x in cargas if not c.cufe or x.cude == c.cufe), cargas[0] if cargas else None
            )
            if carga is None:
                continue
            if carga.estado == CargaNotaCredito.Estado.VINCULADA and carga.nota_credito_id:
                c.status = Candidato.Status.IMPORTED
                c.factura = (
                    Factura.objects.filter(numero=carga.nota_credito.numero).first() or c.factura
                )
                c.validation_message = f"Cargada desde Ventas > Notas credito: {carga.mensaje}"[
                    :1000
                ]
                c.save(update_fields=["status", "factura", "validation_message", "updated_at"])
            else:
                c.validation_message = (
                    f"Registrada en Ventas > Notas credito ({carga.get_estado_display()}): {carga.mensaje}"
                )[:1000]
                c.save(update_fields=["validation_message", "updated_at"])
            resultados.append(
                {
                    "uuid": uuid,
                    "numero": carga.numero,
                    "estado": carga.estado,
                    "mensaje": carga.mensaje,
                }
            )
        resumen: dict[str, int] = {}
        for r in resultados:
            resumen[r["estado"]] = resumen.get(r["estado"], 0) + 1
        return {"resumen": resumen, "resultados": resultados}
