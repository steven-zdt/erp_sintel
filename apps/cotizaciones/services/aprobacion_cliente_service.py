"""
Aprobacion de la cotizacion por el cliente (decision del usuario 2026-11-30).

Un ADMIN marca la cotizacion como aprobada por el cliente y puede anexar la aprobacion escrita o la
orden de compra. La cotizacion queda APROBADA y sigue la cascada de siempre (venta, proyecto,
factura, requisiciones). El documento es opcional y se puede anexar despues.

La venta exige un Cliente registrado y una cotizacion aprobada ya no se edita: si no tiene cliente, se
elige al aprobar.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import Cotizacion, CotizacionSoporteAprobacion
from .business_service import CotizacionService
from .factura_link_service import _digitos, _mismo_documento
from .plantilla_service import GobernanzaCotizacion, reglas_de_snapshot
from .selectors import CotizacionSelector

TAMANO_MAXIMO_BYTES = 10 * 1024 * 1024

_ZIP = (b"PK\x03\x04",)
_OLE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)
_JPG = (b"\xff\xd8\xff",)
# Extension -> firmas binarias validas del contenido (la extension sola no demuestra el tipo).
FIRMAS = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": _JPG,
    ".jpeg": _JPG,
    ".docx": _ZIP,
    ".xlsx": _ZIP,
    ".doc": _OLE,
    ".xls": _OLE,
    ".msg": _OLE,
    ".eml": (),  # texto: se comprueban sus encabezados
}
_ENCABEZADOS_CORREO = (b"from:", b"subject:", b"date:", b"received:", b"mime-version:")


def validar_archivo(archivo) -> None:
    nombre = (archivo.name or "").lower()
    extension = next((e for e in FIRMAS if nombre.endswith(e)), None)
    if extension is None:
        raise ValidationError(
            {"archivo": [f"Tipo de archivo no permitido. Se aceptan: {', '.join(FIRMAS)}."]}
        )
    if not archivo.size:
        raise ValidationError({"archivo": ["El archivo está vacío."]})
    if archivo.size > TAMANO_MAXIMO_BYTES:
        raise ValidationError({"archivo": ["El archivo supera el máximo de 10 MB."]})
    archivo.seek(0)
    inicio = archivo.read(4096)
    archivo.seek(0)
    if extension == ".eml":
        valido = any(e in inicio.lower() for e in _ENCABEZADOS_CORREO)
    else:
        valido = inicio.startswith(FIRMAS[extension])
    if not valido:
        raise ValidationError({"archivo": ["El contenido del archivo no corresponde a su tipo."]})


class AprobacionClienteService:
    ESTADOS_APROBABLES = (Cotizacion.Estado.BORRADOR, Cotizacion.Estado.ENVIADA)

    @staticmethod
    def _bloquear(cotizacion) -> Cotizacion:
        fila = Cotizacion.objects.select_for_update().filter(pk=cotizacion.pk).first()
        if not fila:
            raise ValidationError({"cotizacion": ["No encontrada."]})
        return fila

    @classmethod
    @transaction.atomic
    def registrar(
        cls,
        cotizacion,
        *,
        fecha_aprobacion,
        usuario=None,
        tipo="",
        referencia="",
        observacion="",
        archivo=None,
        cliente=None,
    ) -> Cotizacion:
        """BORRADOR o ENVIADA -> APROBADA por decision del cliente. Todo o nada."""
        cot = cls._bloquear(cotizacion)
        if cot.estado == Cotizacion.Estado.APROBADA:
            raise ValidationError(
                {"estado": ["La cotización ya está aprobada. Use «Anexar soporte»."]}
            )
        if cot.estado not in cls.ESTADOS_APROBABLES:
            raise ValidationError(
                {"estado": [f"Una cotización {cot.estado.lower()} no se puede aprobar."]}
            )
        if not fecha_aprobacion:
            raise ValidationError(
                {"fecha_aprobacion": ["Indique la fecha en que el cliente aprobó."]}
            )
        if fecha_aprobacion > timezone.localdate():
            raise ValidationError({"fecha_aprobacion": ["La fecha no puede ser futura."]})
        referencia = (referencia or "").strip()
        observacion = (observacion or "").strip()
        if archivo is not None:
            cls._validar_soporte(tipo, archivo)
        asignar_cliente = cls._cliente_a_asignar(cot, cliente)

        motivo = f"Aprobada por el cliente el {fecha_aprobacion:%d/%m/%Y}"
        if referencia:
            motivo += f" · Referencia: {referencia}"
        if observacion:
            motivo += f" · {observacion}"
        if asignar_cliente:
            motivo += f" · Cliente asignado: {asignar_cliente.razon_social}"
            cot.cliente = asignar_cliente
            cot.save(update_fields=["cliente", "updated_at"])

        if cot.estado == Cotizacion.Estado.BORRADOR:
            # Lo mismo que se exige para enviarla (norma AIU y reglas de la plantilla).
            GobernanzaCotizacion.validar_envio(reglas_de_snapshot(cot.plantilla_snapshot), cot)
            from apps.approvals.services.business_service import ApprovalBusinessService

            ApprovalBusinessService.cancelar_pendientes_de_documento(
                cot.uuid, "Cancelada automáticamente: el cliente aprobó la cotización.", usuario
            )
            CotizacionService.cambiar_estado(
                cot, Cotizacion.Estado.ENVIADA, usuario=usuario, motivo=motivo
            )
        cot = CotizacionService.cambiar_estado(
            cot, Cotizacion.Estado.APROBADA, usuario=usuario, motivo=motivo
        )
        cot.fecha_aprobacion_cliente = fecha_aprobacion
        cot.save(update_fields=["fecha_aprobacion_cliente", "updated_at"])
        if archivo is not None:
            cls._guardar(cot, tipo, archivo, referencia, usuario)
        return cot

    @classmethod
    @transaction.atomic
    def anexar(cls, cotizacion, *, tipo, archivo, referencia="", usuario=None):
        """Otro documento del cliente para una cotizacion ya aprobada (p. ej. la OC que llega despues)."""
        cot = cls._bloquear(cotizacion)
        if cot.estado != Cotizacion.Estado.APROBADA:
            raise ValidationError(
                {"estado": ["Solo se anexan soportes a una cotización aprobada."]}
            )
        if archivo is None:
            raise ValidationError({"archivo": ["Seleccione el archivo."]})
        cls._validar_soporte(tipo, archivo)
        return cls._guardar(cot, tipo, archivo, (referencia or "").strip(), usuario)

    @staticmethod
    def _cliente_a_asignar(cot, cliente):
        """El Cliente que hay que ponerle a la cotizacion al aprobarla (None si ya tiene el suyo)."""
        if cot.cliente_id:
            if cliente is not None and cliente.pk != cot.cliente_id:
                raise ValidationError(
                    {"cliente": ["La cotización ya tiene otro cliente; no se cambia al aprobar."]}
                )
            return None
        if cliente is None:
            raise ValidationError(
                {
                    "cliente": [
                        "Elija el cliente que aprobó. Si no está en la lista, regístrelo primero "
                        "en el módulo Clientes."
                    ]
                }
            )
        if _digitos(cot.tercero_documento) and not _mismo_documento(
            cot.tercero_documento, cliente.numero_documento
        ):
            raise ValidationError(
                {
                    "cliente": [
                        f"El documento del cliente elegido no coincide con el de la cotización "
                        f"({cot.tercero_documento})."
                    ]
                }
            )
        return cliente

    @staticmethod
    def _validar_soporte(tipo, archivo) -> None:
        if tipo not in CotizacionSoporteAprobacion.Tipo.values:
            raise ValidationError(
                {"tipo": ["Indique si es la aprobación escrita o la orden de compra."]}
            )
        validar_archivo(archivo)

    @staticmethod
    def _guardar(cotizacion, tipo, archivo, referencia, usuario):
        nombre = archivo.name.replace("\\", "/").rsplit("/", 1)[-1]
        return CotizacionSoporteAprobacion.objects.create(
            cotizacion=cotizacion,
            tipo=tipo,
            referencia=referencia,
            archivo=archivo,
            nombre_original=nombre[-255:],
            subido_por=usuario,
        )

    @staticmethod
    def soportes(cotizacion):
        return cotizacion.soportes_aprobacion.select_related("subido_por__user").order_by(
            "created_at", "id"
        )

    @classmethod
    def contexto_detalle(cls, cotizacion) -> dict:
        """Lo que el panel de detalle muestra de la aprobacion y de la cascada."""
        from apps.facturas.models import Factura
        from apps.ventas.models import Venta

        from .factura_link_service import CotizacionFacturaService
        from .procesos_service import proyecto_de, requisiciones_de

        factura = (
            Factura.objects.filter(cotizacion_uuid=cotizacion.uuid)
            .only("uuid", "numero", "fecha_emision", "total")
            .first()
        )
        sin_factura = cotizacion.estado == Cotizacion.Estado.APROBADA and not factura

        return {
            "clientes_aprobacion": None
            if cotizacion.cliente_id
            else CotizacionSelector.get_clientes_activos(),
            "soportes": cls.soportes(cotizacion),
            "venta": Venta.objects.filter(cotizacion_uuid=cotizacion.uuid)
            .select_related("factura_asociada")
            .first(),
            "proyecto": proyecto_de(cotizacion),
            "requisiciones": requisiciones_de(cotizacion),
            "factura": factura,
            "facturas_disponibles": CotizacionFacturaService.facturas_disponibles(cotizacion)
            if sin_factura
            else [],
        }
