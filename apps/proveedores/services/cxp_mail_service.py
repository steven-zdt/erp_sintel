"""
Cuentas por Pagar y los comprobantes de pago saliente hallados en el correo (Entrega 4 del plan de CxP).

Simetrica de `apps/clientes/services/cartera_mail_service.py`: fachada sobre Bancos/Maildigester, NO lee el
buzon por su cuenta ni duplica `SoportePagoCorreo` (`bancos.services.soportes_correo_service`). Un soporte del
correo es solo un CANDIDATO: la factura no cambia hasta que una persona lo confirma (`confirmar`), y entonces
el pago entra por `PagoProveedorService` (la unica escritora). Al confirmar se congela la evidencia
(`SoportePagoProveedor`), se intenta guardar el adjunto original y se puede generar el PDF de soporte.

Reglas (decision del usuario 2026-11-11 «Bancos es la autoridad del pago» y regla del 100 %):
- Solo son candidatos los soportes de SENTIDO SALIDA (pagos que hizo la empresa). Un sentido desconocido no se
  asume.
- Un soporte que ya tiene su movimiento en el extracto se registra desde Bancos, no desde el correo.
- Un soporte ya usado en un pago vigente no se vuelve a usar.
- El pago nace con origen CORREO y queda marcado «sin respaldo bancario» hasta que se vincule a su debito.
"""

import hashlib
import logging
import re
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import PagoProveedor, SolicitudPagoProveedor, SoportePagoProveedor
from .business_service import CuentasPagarBusinessService
from .pagos_proveedor_service import PagoProveedorService

logger = logging.getLogger(__name__)

MAX_CANDIDATOS = 20
CERO = Decimal("0.00")


def _solo_digitos(valor) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def _normalizar(valor) -> str:
    return re.sub(r"[^a-z0-9]", "", str(valor or "").lower())


def _cop(valor) -> str:
    """$ 1.234.567,00 (formato colombiano, sin redondeos ocultos)."""
    texto = f"{Decimal(valor or 0):,.2f}"
    return "$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _fecha(valor) -> str:
    if not valor:
        return ""
    if hasattr(valor, "hour"):
        valor = timezone.localtime(valor) if timezone.is_aware(valor) else valor
    return valor.strftime("%d/%m/%Y")


class CxpMailService:
    # ------------------------------------------------------------------ candidatos
    @staticmethod
    def _ids_de_soportes_usados(excluir_solicitud=None) -> set:
        """Soportes que ya respaldan un pago vigente o que reserva una solicitud de pago pendiente de aprobacion."""
        usados = set(
            PagoProveedor.objects.filter(
                soporte_correo_uuid__isnull=False, estado="CONFIRMADO", monto__gt=0
            ).values_list("soporte_correo_uuid", flat=True)
        )
        reservados = SolicitudPagoProveedor.objects.filter(
            estado="PENDIENTE", soporte_correo_uuid__isnull=False
        )
        if excluir_solicitud:
            reservados = reservados.exclude(uuid=excluir_solicitud)
        return usados | set(reservados.values_list("soporte_correo_uuid", flat=True))

    @staticmethod
    def _puntuar(soporte, cuenta, proveedor) -> tuple[int, list[str], bool]:
        """(puntos, razones, hay_senal_fuerte): NIT del beneficiario, mencion de la factura, valor igual al
        saldo o nombre del beneficiario. Solo con una senal fuerte un soporte es candidato."""
        puntos, razones, fuerte = 0, [], False
        doc = _solo_digitos(proveedor.numero_documento)
        if doc and doc == _solo_digitos(soporte.documento_tercero):
            puntos += 3
            fuerte = True
            razones.append("El NIT del comprobante es el del proveedor")
        numero = _normalizar(cuenta.numero_factura)
        if numero and numero in _normalizar(soporte.facturas_referidas):
            puntos += 3
            fuerte = True
            razones.append("El comprobante menciona esta factura")
        if soporte.monto:
            if soporte.monto == cuenta.saldo:
                puntos += 2
                fuerte = True
                razones.append(
                    "El valor es igual al saldo pendiente (verifique que el beneficiario sea el proveedor)"
                )
            elif CERO < soporte.monto < cuenta.saldo:
                puntos += 1
                razones.append("El valor es menor al saldo (pago parcial posible)")
        nombre = _normalizar(proveedor.razon_social)
        if nombre and len(nombre) > 4 and nombre in _normalizar(soporte.beneficiario):
            puntos += 1
            fuerte = True
            razones.append("El beneficiario coincide con el proveedor")
        if (
            soporte.fecha_pago
            and cuenta.fecha_emision <= soporte.fecha_pago <= timezone.localdate()
        ):
            puntos += 1
            razones.append("La fecha del pago es posterior a la emision")
        return puntos, razones, fuerte

    @classmethod
    def candidatos(cls, cuenta_pagar_uuid) -> list[dict]:
        """
        Soportes de pago saliente ya indexados por Bancos que pueden corresponder a esta factura de compra, del
        mas al menos probable. No cambia nada. Sin saldo pendiente no hay nada que buscar.
        """
        from apps.bancos.models import SoportePagoCorreo

        cuenta = CuentasPagarBusinessService.resolver_cuenta_pagar(cuenta_pagar_uuid)
        if cuenta is None:
            raise ValidationError({"cuenta_pagar_uuid": ["La factura de compra no existe."]})
        if cuenta.anulada or cuenta.saldo <= CERO:
            return []
        usados = cls._ids_de_soportes_usados()
        qs = (
            SoportePagoCorreo.objects.exclude(estado=SoportePagoCorreo.Estado.IGNORADO)
            .filter(sentido="SALIDA")
            .exclude(uuid__in=usados)
            # con movimiento en el extracto se registra desde Bancos (la autoridad del pago)
            .filter(transaccion__isnull=True)
            .filter(Q(recibido_en__isnull=True) | Q(recibido_en__date__gte=cuenta.fecha_emision))
        )
        salida = []
        for soporte in qs.order_by("-recibido_en")[:500]:
            puntos, razones, fuerte = cls._puntuar(soporte, cuenta, cuenta.proveedor)
            if not fuerte:
                continue
            salida.append(
                {
                    "uuid": soporte.uuid,
                    "puntos": puntos,
                    "nivel": "ALTO" if puntos >= 5 else "MEDIO" if puntos >= 3 else "BAJO",
                    "razones": razones,
                    "remitente": soporte.remitente,
                    "recibido_en": soporte.recibido_en,
                    "asunto": soporte.asunto,
                    "nombre_adjunto": soporte.nombre_adjunto,
                    "banco": soporte.banco,
                    "monto": soporte.monto,
                    "fecha_pago": soporte.fecha_pago,
                    "referencia": soporte.referencia,
                    "beneficiario": soporte.beneficiario,
                }
            )
        salida.sort(
            key=lambda c: (-c["puntos"], -(c["recibido_en"].timestamp() if c["recibido_en"] else 0))
        )
        return salida[:MAX_CANDIDATOS]

    # ------------------------------------------------------------------ busqueda en el buzon
    @classmethod
    def buscar(
        cls,
        cuenta_pagar_uuid,
        desde: date | None = None,
        hasta: date | None = None,
        buzon_uuid=None,
        cliente_imap=None,
    ) -> dict:
        """
        Pide a Bancos/Maildigester que revise el buzon (solo lectura, avanza su cursor) y devuelve el resumen
        mas los candidatos para esta factura. Primero conviene mirar `candidatos()`: lo ya indexado no se
        vuelve a descargar.
        """
        from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService

        cuenta = CuentasPagarBusinessService.resolver_cuenta_pagar(cuenta_pagar_uuid)
        if cuenta is None:
            raise ValidationError({"cuenta_pagar_uuid": ["La factura de compra no existe."]})
        desde = desde or cuenta.fecha_emision
        if hasta and hasta < desde:
            raise ValidationError({"hasta": ["La fecha final es anterior a la inicial."]})
        resumen = SoportesPagoCorreoService.buscar_en_buzon(
            desde, hasta, None, buzon_uuid, cliente=cliente_imap
        )
        resumen["candidatos"] = cls.candidatos(cuenta_pagar_uuid)
        return resumen

    # ------------------------------------------------------------------ confirmacion
    @classmethod
    @transaction.atomic
    def confirmar(
        cls,
        *,
        soporte_uuid,
        aplicaciones: list[dict],
        fecha=None,
        medio: str = "",
        referencia: str = "",
        observaciones: str = "",
        perfil=None,
        confirmado_por=None,
        solicitud_uuid=None,
    ) -> SoportePagoProveedor:
        """
        Confirma un soporte del correo: registra el pago (origen CORREO), congela la evidencia y devuelve
        `SoportePagoProveedor`. La fecha efectiva es, en este orden: la que indique quien confirma, la leida
        del comprobante o, si el comprobante no trae fecha, la de RECEPCION del correo (mismo criterio que
        Cartera, decision del usuario 2026-11-11). Nunca se inventa otra.
        """
        from apps.bancos.models import SoportePagoCorreo

        soporte = SoportePagoCorreo.objects.select_for_update().filter(uuid=soporte_uuid).first()
        if soporte is None:
            raise ValidationError({"soporte_uuid": ["El soporte del correo no existe."]})
        if soporte.estado == SoportePagoCorreo.Estado.IGNORADO:
            raise ValidationError({"soporte_uuid": ["Este soporte fue marcado como ignorado."]})
        if soporte.sentido != "SALIDA":
            raise ValidationError(
                {
                    "soporte_uuid": [
                        "Este soporte no es un pago saliente: no sirve para pagar a un proveedor."
                    ]
                }
            )
        if soporte.uuid in cls._ids_de_soportes_usados(excluir_solicitud=solicitud_uuid):
            raise ValidationError(
                {"soporte_uuid": ["Este soporte ya respalda un pago vigente: no se usa dos veces."]}
            )
        # Bancos es la autoridad del pago: si el soporte ya tiene su movimiento en el extracto, se registra
        # desde Bancos, no desde el correo.
        from apps.bancos.services.guard_doble_pago import validar_confirmacion_desde_correo

        validar_confirmacion_desde_correo(soporte)

        if fecha:
            origen_fecha = "USUARIO"
        elif soporte.fecha_pago:
            fecha, origen_fecha = soporte.fecha_pago, "COMPROBANTE"
        elif soporte.recibido_en:
            fecha, origen_fecha = timezone.localtime(soporte.recibido_en).date(), "CORREO"
        else:
            raise ValidationError(
                {"fecha": ["El comprobante no trae fecha y no hay fecha de recepcion: indiquela."]}
            )

        pagos = PagoProveedorService.registrar_pago(
            aplicaciones=aplicaciones,
            fecha=fecha,
            medio=medio,
            referencia=referencia or soporte.referencia,
            observaciones=observaciones,
            origen="CORREO",
            soporte_correo_uuid=soporte.uuid,
            perfil=perfil,
            confirmado_por=confirmado_por,
        )
        return SoportePagoProveedor.objects.create(
            grupo=pagos[0].grupo,
            soporte_correo_uuid=soporte.uuid,
            remitente=soporte.remitente,
            asunto=soporte.asunto,
            recibido_en=soporte.recibido_en,
            buzon_uuid=soporte.buzon_uuid,
            message_uid=soporte.message_uid,
            message_id_header=soporte.message_id_header,
            nombre_adjunto=soporte.nombre_adjunto,
            sha256=soporte.sha256,
            banco_detectado=soporte.banco,
            monto_detectado=soporte.monto,
            fecha_detectada=soporte.fecha_pago,
            referencia_detectada=soporte.referencia,
            beneficiario_detectado=soporte.beneficiario,
            fecha_efectiva=fecha,
            fecha_efectiva_origen=origen_fecha,
            valor_pagado=pagos[0].valor_total_pago,
            medio=pagos[0].medio,
            referencia=pagos[0].referencia,
            observaciones=observaciones[:300],
            confirmado_por=confirmado_por or perfil,
            confirmado_at=timezone.now(),
            adjunto_estado="SIN_ADJUNTO" if not soporte.nombre_adjunto else "NO_DISPONIBLE",
        )

    # ------------------------------------------------------------------ adjunto original
    @staticmethod
    def archivar_adjunto(
        evidencia: SoportePagoProveedor, cliente_imap=None
    ) -> SoportePagoProveedor:
        """
        Vuelve a bajar del buzon el adjunto original (Bancos solo guarda sus datos extraidos) y lo guarda en
        almacenamiento privado, verificando que su SHA-256 sea el del soporte. Nunca propaga una excepcion: si
        falla, el estado queda NO_DISPONIBLE y el pago sigue valido.
        """
        if not evidencia.nombre_adjunto:
            return evidencia
        try:
            from apps.empresa.models import MailInboxConfig
            from apps.empresa.services.mailbox_provider import build_mailbox_config

            config = MailInboxConfig.objects.filter(uuid=evidencia.buzon_uuid).first()
            if config is None or evidencia.message_uid is None:
                return evidencia
            if cliente_imap is None:
                from services.maildigester.inbox_client import RealIMAPClient

                cliente_imap = RealIMAPClient()
            cliente_imap.connect(build_mailbox_config(config))
            try:
                for mensaje in cliente_imap.fetch_messages_by_uid_list([evidencia.message_uid]):
                    for adjunto in cliente_imap.get_attachments(mensaje):
                        contenido = adjunto["content"]
                        if hashlib.sha256(contenido).hexdigest() != evidencia.sha256:
                            continue
                        nombre = (
                            re.sub(r"[^\w.\-]", "_", adjunto["filename"])[:120] or "soporte.pdf"
                        )
                        evidencia.adjunto_original.save(
                            f"{evidencia.grupo}_{nombre}", ContentFile(contenido), save=False
                        )
                        evidencia.adjunto_estado = "GUARDADO"
                        evidencia.save(
                            update_fields=["adjunto_original", "adjunto_estado", "updated_at"]
                        )
                        return evidencia
            finally:
                cliente_imap.disconnect()
        except Exception:
            logger.exception("cxp: no se pudo guardar el adjunto del soporte %s", evidencia.pk)
        return evidencia

    # ------------------------------------------------------------------ PDF de soporte
    @staticmethod
    def pdf_soporte(grupo) -> bytes:
        """PDF del soporte de pago: datos extraidos del correo aparte de los confirmados."""
        from xhtml2pdf import pisa

        from apps.empresa.models import Empresa

        evidencia = (
            SoportePagoProveedor.objects.select_related("confirmado_por__user")
            .filter(grupo=grupo)
            .first()
        )
        if evidencia is None:
            raise ValidationError({"grupo": ["No hay un soporte de pago para ese pago."]})
        aplicaciones = list(
            PagoProveedor.objects.filter(grupo=grupo, monto__gt=0)
            .select_related("cuenta_pagar", "cuenta_pagar__proveedor")
            .order_by("id")
        )
        proveedor = aplicaciones[0].cuenta_pagar.proveedor if aplicaciones else None
        user = getattr(evidencia.confirmado_por, "user", None)
        contexto = {
            "empresa": Empresa.objects.first(),
            "proveedor": proveedor,
            "e": evidencia,
            "estados": sorted({a.estado for a in aplicaciones}),
            "aplicaciones": [
                {
                    "factura": a.cuenta_pagar.numero_factura,
                    "valor": _cop(a.monto),
                    "estado": a.get_estado_display(),
                }
                for a in aplicaciones
            ],
            "valor_pagado": _cop(evidencia.valor_pagado),
            "valor_detectado": _cop(evidencia.monto_detectado) if evidencia.monto_detectado else "",
            "fecha_efectiva": _fecha(evidencia.fecha_efectiva),
            "fecha_detectada": _fecha(evidencia.fecha_detectada),
            "recibido_en": _fecha(evidencia.recibido_en)
            + (
                " " + timezone.localtime(evidencia.recibido_en).strftime("%H:%M")
                if evidencia.recibido_en
                else ""
            ),
            "confirmado_at": timezone.localtime(evidencia.confirmado_at).strftime("%d/%m/%Y %H:%M"),
            "confirmado_por": (user.get_full_name() or user.get_username()) if user else "—",
            "origen_fecha": evidencia.get_fecha_efectiva_origen_display(),
        }
        html = render_to_string("proveedores/pdf/soporte_pago.html", contexto)
        salida = BytesIO()
        estado = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), salida, encoding="UTF-8")
        if estado.err:
            raise ValidationError({"detail": ["No se pudo generar el PDF del soporte."]})
        return salida.getvalue()
