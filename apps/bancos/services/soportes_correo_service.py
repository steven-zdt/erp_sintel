"""
Busqueda de soportes de pago (comprobantes, desprendibles, soportes de transferencia) en el buzon de correo
para identificar las cuentas de origen y los bancos que usan los clientes y apoyar la conciliacion bancaria.

Solo LEE el buzon (no marca, mueve ni borra correos). Cada hallazgo queda en `SoportePagoCorreo`, unico por
sha256: una busqueda posterior no vuelve a mostrar lo ya registrado ni lo ya ignorado.

Con 2+ buzones de `empresa.MailInboxConfig` activos, `buscar_en_buzon` exige elegir cual inspeccionar
(`_resolver_buzon`; antes tomaba el primero por id en silencio). Cada buzon tiene su propio cursor
incremental (`SoportesPagoBuzonEstado`, mismo patron que `facturas.MailInboxState` pero propio de
Bancos): una busqueda sin `after_uid` explicito retoma donde quedo la anterior EN ESE buzon, asi que
no vuelve a descargar ni reclasificar (PDF incluido) los correos ya revisados, sean o no un soporte.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from html import unescape

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.bancos.models import CuentaBancaria, SoportePagoCorreo, TransaccionBancaria
from services.maildigester import soportes_pago
from services.maildigester.clasificador_pdf import extraer_texto

logger = logging.getLogger(__name__)

MAX_NUEVOS_POR_BUSQUEDA = 20
MAX_CORREOS_POR_BUSQUEDA = 200
LOTE_DESCARGA = 20
VENTANA_DIAS_SUGERENCIA = 3


def _texto_cuerpo(mensaje: dict) -> str:
    msg = mensaje.get("_email_message")
    if msg is None:
        return ""
    partes = []
    for parte in msg.walk():
        if parte.is_multipart() or parte.get_filename():
            continue
        tipo = parte.get_content_type()
        if tipo not in ("text/plain", "text/html"):
            continue
        try:
            bruto = parte.get_payload(decode=True) or b""
            texto = bruto.decode(parte.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if tipo == "text/html":
            sin_scripts = re.sub(r"(?is)<(script|style).*?</\1>", " ", texto)
            texto = unescape(re.sub(r"<[^>]+>", " ", sin_scripts))
        partes.append(re.sub(r"[ \t\r\f\v]+", " ", texto))
    return "\n".join(partes).strip()


def _fecha_correo(mensaje: dict):
    crudo = mensaje.get("date")
    if hasattr(crudo, "tzinfo"):
        return crudo
    try:
        return parsedate_to_datetime(str(crudo))
    except Exception:
        return None


def _cuenta_propia(datos: dict) -> CuentaBancaria | None:
    """Cuenta propia del soporte: coincide por los ultimos 4 digitos del destino u origen (si es unica)."""
    for clave in ("cuenta_destino", "cuenta_origen"):
        digitos = re.sub(r"\D", "", datos.get(clave) or "")
        if len(digitos) < 4:
            continue
        cola = digitos[-4:]
        candidatas = [
            c
            for c in CuentaBancaria.objects.filter(activo=True)
            if re.sub(r"\D", "", c.numero).endswith(cola)
        ]
        if len(candidatas) == 1:
            return candidatas[0]
    return None


class SoportesPagoCorreoService:
    @staticmethod
    def _candidatos(mensaje: dict, cliente) -> list[dict]:
        """Documentos del correo que pueden ser un soporte: sus PDF y, si no trae adjuntos, el cuerpo."""
        asunto = mensaje.get("subject") or ""
        adjuntos = cliente.get_attachments(mensaje)
        nombres = [a["filename"] for a in adjuntos]
        cuerpo = _texto_cuerpo(mensaje)
        salida = []
        for adj in adjuntos:
            nombre = adj["filename"]
            es_pdf = adj.get("content_type") == "application/pdf" or nombre.lower().endswith(".pdf")
            if not es_pdf:
                continue
            texto = extraer_texto(adj["content"])
            clase, motivo = soportes_pago.clasificar(asunto, [nombre], texto or cuerpo)
            if clase:
                salida.append(
                    {
                        "sha256": hashlib.sha256(adj["content"]).hexdigest(),
                        "nombre": nombre,
                        "texto": texto or cuerpo,
                        "cuerpo": cuerpo,
                        "clase": clase,
                        "motivo": motivo,
                    }
                )
        sin_documentos = not any(n.lower().endswith((".pdf", ".xml", ".zip")) for n in nombres)
        if not salida and sin_documentos:
            clase, motivo = soportes_pago.clasificar(asunto, nombres, cuerpo)
            if clase and cuerpo:
                huella = f"{mensaje.get('uid')}|{mensaje.get('id')}|{asunto}|{cuerpo[:500]}"
                salida.append(
                    {
                        "sha256": hashlib.sha256(huella.encode()).hexdigest(),
                        "nombre": "",
                        "texto": cuerpo,
                        "cuerpo": cuerpo,
                        "clase": clase,
                        "motivo": motivo,
                    }
                )
        return salida

    @staticmethod
    def _registrar(mensaje: dict, candidato: dict, buzon_uuid) -> bool:
        """Crea el soporte si su huella es nueva. Devuelve True si lo creo."""
        if SoportePagoCorreo.objects.filter(sha256=candidato["sha256"]).exists():
            return False
        asunto = mensaje.get("subject") or ""
        remitente = mensaje.get("from") or ""
        datos = soportes_pago.extraer_datos(candidato["texto"], asunto, remitente)
        # El cuerpo del correo se guarda aunque haya PDF: ahi el cliente dice a que facturas va el pago.
        cuerpo = candidato.get("cuerpo", "")
        adjunto = candidato["texto"] if candidato["texto"] != cuerpo else ""
        detalle = soportes_pago.detalle_facturas(asunto, cuerpo, adjunto)
        citadas = [f for f in (datos["facturas"] or "").split(", ") if f]
        citadas += [d["numero"] for d in detalle if d["numero"] not in citadas]
        recibido = _fecha_correo(mensaje)
        if recibido is not None and timezone.is_naive(recibido):
            recibido = timezone.make_aware(recibido)
        SoportePagoCorreo.objects.create(
            sha256=candidato["sha256"],
            buzon_uuid=buzon_uuid,
            message_uid=mensaje.get("uid"),
            recibido_en=recibido,
            asunto=asunto[:500],
            remitente=remitente[:255],
            nombre_adjunto=candidato["nombre"][:255],
            clase=candidato["clase"],
            motivo_clasificacion=candidato["motivo"][:200],
            banco=datos["banco"],
            monto=datos["monto"],
            fecha_pago=datos["fecha_pago"],
            referencia=datos["referencia"][:40],
            cuenta_origen=datos["cuenta_origen"][:40],
            cuenta_destino=datos["cuenta_destino"][:40],
            beneficiario=datos["beneficiario"],
            pagador=datos["pagador"],
            sentido=datos["sentido"],
            facturas_referidas=", ".join(citadas)[:120],
            documento_tercero=datos["documento_tercero"][:20],
            texto_resumen=candidato["texto"][:2000],
            cuerpo_correo=cuerpo[:4000],
            detalle_facturas=detalle,
            cuenta_bancaria=_cuenta_propia(datos),
        )
        return True

    @classmethod
    def escanear(
        cls,
        cliente,
        desde: date,
        hasta: date | None = None,
        after_uid: int | None = None,
        buzon_uuid=None,
        max_nuevos: int = MAX_NUEVOS_POR_BUSQUEDA,
        max_correos: int = MAX_CORREOS_POR_BUSQUEDA,
    ) -> dict:
        """
        Recorre el buzon (ya conectado) desde `desde` y registra los soportes nuevos. Acota el trabajo por
        llamada: si quedan correos por revisar devuelve `has_more` y `resume_after_uid` para continuar
        (None cuando termina, el mismo contrato de siempre).

        `ultimo_uid_revisado` (nuevo) nunca se limpia a None al terminar: es el UID mas alto
        efectivamente revisado en esta llamada (haya o no producido un soporte), lo use
        `buscar_en_buzon` para avanzar el cursor del buzon sin tocar el contrato de
        `resume_after_uid` que ya consumen la UI y las pruebas.
        """
        uids = sorted(
            cliente.search_uids_by_date_range(
                desde.isoformat(), hasta.isoformat() if hasta else None
            )
        )
        if after_uid:
            uids = [u for u in uids if u > after_uid]
        resumen = {
            "total_correos": len(uids),
            "revisados": 0,
            "nuevos": 0,
            "ya_registrados": 0,
            "has_more": False,
            "resume_after_uid": None,
            "ultimo_uid_revisado": None,
        }
        for inicio in range(0, len(uids), LOTE_DESCARGA):
            for mensaje in cliente.fetch_messages_by_uid_list(
                uids[inicio : inicio + LOTE_DESCARGA]
            ):
                if resumen["nuevos"] >= max_nuevos or resumen["revisados"] >= max_correos:
                    resumen["has_more"] = True
                    return resumen
                resumen["revisados"] += 1
                resumen["resume_after_uid"] = mensaje.get("uid")
                resumen["ultimo_uid_revisado"] = mensaje.get("uid")
                try:
                    for candidato in cls._candidatos(mensaje, cliente):
                        with transaction.atomic():
                            if cls._registrar(mensaje, candidato, buzon_uuid):
                                resumen["nuevos"] += 1
                            else:
                                resumen["ya_registrados"] += 1
                except Exception:
                    logger.exception(
                        "[SOPORTES_PAGO] correo uid=%s no se pudo analizar", mensaje.get("uid")
                    )
        resumen["resume_after_uid"] = None
        return resumen

    @staticmethod
    def _resolver_buzon(buzon_uuid):
        """El buzon pedido, o el unico activo; con 2+ activos y ninguno elegido, exige escoger
        (antes se tomaba el primero por id en silencio, un buzon al azar segun cual se creo primero)."""
        from apps.empresa.models import MailInboxConfig

        configs = MailInboxConfig.objects.filter(is_active=True)
        if buzon_uuid:
            config = configs.filter(uuid=buzon_uuid).first()
            if config is None:
                raise ValidationError({"buzon": "Ese buzon no existe o no esta activo."})
            return config
        activos = list(configs.order_by("nombre", "id"))
        if not activos:
            raise ValidationError({"buzon": "No hay un buzon de correo activo configurado."})
        if len(activos) > 1:
            nombres = ", ".join(f"{c.nombre} ({c.email_address})" for c in activos)
            raise ValidationError(
                {
                    "buzon": f"Hay {len(activos)} buzones activos, elige cual inspeccionar: {nombres}."
                }
            )
        return activos[0]

    @classmethod
    def buscar_en_buzon(
        cls,
        desde: date,
        hasta: date | None = None,
        after_uid: int | None = None,
        buzon_uuid=None,
        cliente=None,
    ) -> dict:
        """
        Conecta al buzon pedido (solo lectura), busca soportes de pago y desconecta.

        Si no se pide `after_uid`, arranca despues del cursor que dejo la ultima busqueda en ESE
        buzon (`SoportesPagoBuzonEstado`): no vuelve a descargar ni reclasificar correos ya
        revisados (sean o no un soporte). Al terminar, el cursor avanza al UID mas alto
        efectivamente revisado en esta llamada.
        """
        from apps.bancos.models import SoportesPagoBuzonEstado
        from apps.empresa.services.mailbox_provider import (
            MailboxCredentialsError,
            build_mailbox_config,
        )

        config = cls._resolver_buzon(buzon_uuid)
        estado, _creado = SoportesPagoBuzonEstado.objects.get_or_create(mailbox_config=config)
        if after_uid is None:
            after_uid = estado.ultimo_uid_visto
        if cliente is None:
            from services.maildigester.inbox_client import RealIMAPClient

            cliente = RealIMAPClient()
        try:
            cliente.connect(build_mailbox_config(config))
        except MailboxCredentialsError as exc:
            raise ValidationError({"buzon": str(exc)}) from exc
        try:
            resumen = cls.escanear(
                cliente, desde, hasta, after_uid=after_uid, buzon_uuid=config.uuid
            )
        finally:
            cliente.disconnect()
        ultimo = resumen.pop("ultimo_uid_revisado", None)
        if ultimo is not None:
            estado.ultimo_uid_visto = max(estado.ultimo_uid_visto or 0, ultimo)
            estado.total_revisados += resumen["revisados"]
            estado.ultima_busqueda_en = timezone.now()
            estado.save(
                update_fields=[
                    "ultimo_uid_visto",
                    "total_revisados",
                    "ultima_busqueda_en",
                    "updated_at",
                ]
            )
        resumen["buzon"] = config.email_address
        resumen["buzon_uuid"] = str(config.uuid)
        return resumen

    # ------------------------------------------------------------------ relectura del cuerpo
    @staticmethod
    def completar_detalle(cliente, soportes) -> dict:
        """
        Relee del buzon (ya conectado, solo lectura) los correos de soportes ya registrados para guardar el
        cuerpo del correo y el detalle por factura, que antes se descartaba si el correo traia PDF. Solo toca
        `cuerpo_correo`, `detalle_facturas` y `facturas_referidas`; nada mas del soporte cambia. Si el correo
        que devuelve el buzon con ese UID no tiene el mismo asunto, no se toca (el UID pudo cambiar).
        """
        por_uid: dict[int, list[SoportePagoCorreo]] = {}
        for s in soportes:
            if s.message_uid:
                por_uid.setdefault(int(s.message_uid), []).append(s)
        resumen = {"correos": len(por_uid), "actualizados": 0, "sin_cambio": 0, "no_coincide": 0}
        resumen["no_encontrados"] = 0
        uids = sorted(por_uid)
        vistos = set()
        for inicio in range(0, len(uids), LOTE_DESCARGA):
            for mensaje in cliente.fetch_messages_by_uid_list(
                uids[inicio : inicio + LOTE_DESCARGA]
            ):
                uid = int(mensaje.get("uid"))
                vistos.add(uid)
                asunto = mensaje.get("subject") or ""
                cuerpo = _texto_cuerpo(mensaje)
                for s in por_uid.get(uid, []):
                    if asunto[:500].strip() != (s.asunto or "").strip():
                        resumen["no_coincide"] += 1
                        continue
                    adjunto = s.texto_resumen if s.nombre_adjunto else ""
                    detalle = soportes_pago.detalle_facturas(asunto, cuerpo, adjunto)
                    citadas = [f for f in (s.facturas_referidas or "").split(", ") if f]
                    citadas += [d["numero"] for d in detalle if d["numero"] not in citadas]
                    nuevo = (cuerpo[:4000], detalle, ", ".join(citadas)[:120])
                    if nuevo == (s.cuerpo_correo, s.detalle_facturas, s.facturas_referidas):
                        resumen["sin_cambio"] += 1
                        continue
                    s.cuerpo_correo, s.detalle_facturas, s.facturas_referidas = nuevo
                    s.save(
                        update_fields=[
                            "cuerpo_correo",
                            "detalle_facturas",
                            "facturas_referidas",
                            "updated_at",
                        ]
                    )
                    resumen["actualizados"] += 1
        resumen["no_encontrados"] = sum(len(v) for u, v in por_uid.items() if u not in vistos)
        return resumen

    @classmethod
    def completar_detalle_desde_buzon(cls, buzon_uuid, solo_faltantes: bool = True, cliente=None):
        """Conecta al buzon de esos soportes (solo lectura), completa su detalle y desconecta."""
        from apps.empresa.models import MailInboxConfig
        from apps.empresa.services.mailbox_provider import (
            MailboxCredentialsError,
            build_mailbox_config,
        )

        config = MailInboxConfig.objects.filter(uuid=buzon_uuid).first()
        if config is None:
            raise ValidationError({"buzon": "Ese buzon no existe."})
        soportes = SoportePagoCorreo.objects.filter(buzon_uuid=config.uuid).exclude(
            message_uid__isnull=True
        )
        if solo_faltantes:
            soportes = soportes.filter(cuerpo_correo="")
        if cliente is None:
            from services.maildigester.inbox_client import RealIMAPClient

            cliente = RealIMAPClient()
        try:
            cliente.connect(build_mailbox_config(config))
        except MailboxCredentialsError as exc:
            raise ValidationError({"buzon": str(exc)}) from exc
        try:
            resumen = cls.completar_detalle(cliente, list(soportes))
        finally:
            cliente.disconnect()
        resumen["buzon"] = config.email_address
        return resumen

    # ------------------------------------------------------------------ conciliacion
    @staticmethod
    def sugerir_transacciones(soporte: SoportePagoCorreo):
        """Movimientos del extracto que coinciden en monto (y fecha +-3 dias si se leyo) con el soporte."""
        if not soporte.monto:
            return TransaccionBancaria.objects.none()
        qs = TransaccionBancaria.objects.filter(
            valor__in=[soporte.monto, -soporte.monto]
        ).select_related("extracto")
        if soporte.fecha_pago:
            ventana = timedelta(days=VENTANA_DIAS_SUGERENCIA)
            qs = qs.filter(
                fecha__gte=soporte.fecha_pago - ventana, fecha__lte=soporte.fecha_pago + ventana
            )
        if soporte.cuenta_bancaria_id:
            qs = qs.filter(extracto__cuenta_id=soporte.cuenta_bancaria_id)
        return qs.order_by("-fecha")[:10]

    @staticmethod
    @transaction.atomic
    def vincular(soporte: SoportePagoCorreo, transaccion_uuid) -> SoportePagoCorreo:
        try:
            transaccion = TransaccionBancaria.objects.select_related("extracto").get(
                uuid=transaccion_uuid
            )
        except (TransaccionBancaria.DoesNotExist, ValueError, TypeError) as exc:
            raise ValidationError({"transaccion": "El movimiento bancario no existe."}) from exc
        soporte.transaccion = transaccion
        soporte.estado = SoportePagoCorreo.Estado.VINCULADO
        if soporte.cuenta_bancaria_id is None:
            soporte.cuenta_bancaria = transaccion.extracto.cuenta
        soporte.save(update_fields=["transaccion", "estado", "cuenta_bancaria", "updated_at"])
        return soporte

    @staticmethod
    def cambiar_estado(soporte: SoportePagoCorreo, estado: str) -> SoportePagoCorreo:
        if estado not in (SoportePagoCorreo.Estado.IGNORADO, SoportePagoCorreo.Estado.PENDIENTE):
            raise ValidationError({"estado": "Solo se puede ignorar o devolver a pendiente."})
        soporte.estado = estado
        if estado == SoportePagoCorreo.Estado.PENDIENTE:
            soporte.transaccion = None
        soporte.save(update_fields=["estado", "transaccion", "updated_at"])
        return soporte
