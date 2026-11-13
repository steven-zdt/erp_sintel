"""
Prestamo de un socio a la empresa (decision del usuario 2026-11-12).

El dinero entra por el extracto (Bancos es la autoridad del pago y de su fecha). Registrar el prestamo:
1. crea la deuda en Cuentas por pagar (`CuentasPagar` tipo PRESTAMO_SOCIO, con el socio como tercero, fecha
   de emision = fecha del movimiento, vencimiento a 12 meses: sin plazo fijo, solo para que no salga vencida);
2. aplica el movimiento a esa deuda (`MovimientoBancarioAplicacion` PRESTAMO_RECIBIDO), lo que lo concilia.
Contabilidad lo lee con el extractor `prestamos_recibidos` (DEBE bancos / HABER 235510 Socios). Lo que la
empresa le devuelva al socio se abona a esa CxP como cualquier pago (PagoProveedor -> 235510).

Deshacer: quitar la aplicacion en Bancos borra la deuda si todavia no tiene abonos.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.bancos.models import MovimientoBancarioAplicacion, TransaccionBancaria

PLAZO_SIN_FIJAR = timedelta(days=365)
TIPO = "PRESTAMO_RECIBIDO"


def numero_de_prestamo(tx: TransaccionBancaria) -> str:
    return f"PRESTAMO-{tx.fecha:%Y%m%d}-{tx.id}"


class PrestamoRecibidoService:
    @classmethod
    def registrar_por_uuid(
        cls, tx, proveedor_uuid, notas: str = ""
    ) -> MovimientoBancarioAplicacion:
        from apps.proveedores.models import Proveedor

        return cls.registrar(tx, Proveedor.objects.get(uuid=proveedor_uuid), notas)

    @staticmethod
    @transaction.atomic
    def registrar(
        tx: TransaccionBancaria, proveedor, notas: str = ""
    ) -> MovimientoBancarioAplicacion:
        from apps.proveedores.models import CuentasPagar

        from .crud_service import MovimientoBancarioAplicacionCRUDService as Apl

        tx = TransaccionBancaria.objects.select_for_update().get(pk=tx.pk)
        if tx.valor <= 0:
            raise ValidationError({"transaccion": "Un prestamo recibido es una ENTRADA de dinero."})
        if MovimientoBancarioAplicacion.objects.filter(transaccion=tx).exists():
            raise ValidationError(
                {
                    "transaccion": "El movimiento ya tiene aplicaciones: quitelas antes de registrarlo."
                }
            )
        if not proveedor.activo:
            raise ValidationError({"proveedor": "El socio (tercero) esta inactivo."})
        cxp = CuentasPagar.objects.create(
            proveedor=proveedor,
            numero_factura=numero_de_prestamo(tx),
            fecha_emision=tx.fecha,
            fecha_vencimiento=tx.fecha + PLAZO_SIN_FIJAR,
            valor_total=tx.valor,
            tipo_deuda=CuentasPagar.TipoDeuda.PRESTAMO_SOCIO,
            observaciones=(
                notas
                or f"Prestamo de {proveedor.razon_social} a la empresa (abono del extracto del "
                f"{tx.fecha:%d/%m/%Y}). Sin plazo fijo."
            ),
        )
        return Apl.crear_aplicacion(
            tx,
            {
                "tipo_referencia": TIPO,
                "referencia_uuid": cxp.uuid,
                "tercero_tipo": "PROVEEDOR",
                "tercero_uuid": proveedor.uuid,
                "monto_aplicado": tx.valor,
                "notas": f"Prestamo de socio: {proveedor.razon_social}",
            },
        )

    @staticmethod
    def validar_aplicacion(transaccion, referencia_uuid, monto) -> None:
        """Reglas de una aplicacion PRESTAMO_RECIBIDO (las llama `crear_aplicacion`)."""
        from apps.proveedores.models import CuentasPagar

        if transaccion.valor <= 0:
            raise ValidationError(
                {"tipo_referencia": "Un prestamo recibido solo se aplica a una ENTRADA de dinero."}
            )
        cxp = (
            CuentasPagar.objects.filter(uuid=referencia_uuid)
            .only("tipo_deuda", "valor_total")
            .first()
        )
        if cxp is None or cxp.tipo_deuda != CuentasPagar.TipoDeuda.PRESTAMO_SOCIO:
            raise ValidationError(
                {
                    "referencia_uuid": "La referencia debe ser la deuda (prestamo de socio) en Cuentas por pagar."
                }
            )
        if Decimal(monto) != cxp.valor_total:
            raise ValidationError(
                {"monto_aplicado": "El valor aplicado debe ser el valor del prestamo."}
            )

    @staticmethod
    def antes_de_quitar(aplicacion) -> None:
        """No se deshace un prestamo al que ya se le pago algo (primero se reversan esos abonos)."""
        from apps.proveedores.models import CuentasPagar

        cxp = CuentasPagar.objects.filter(uuid=aplicacion.referencia_uuid).first()
        if cxp is not None and (cxp.valor_pagado or 0) != 0:
            raise ValidationError(
                {
                    "aplicacion": (
                        f"La deuda {cxp.numero_factura} ya tiene abonos: reverselos en Cuentas por pagar "
                        "antes de quitar el prestamo."
                    )
                }
            )

    @staticmethod
    def despues_de_quitar(referencia_uuid) -> None:
        from apps.proveedores.models import CuentasPagar

        CuentasPagar.objects.filter(
            uuid=referencia_uuid,
            tipo_deuda=CuentasPagar.TipoDeuda.PRESTAMO_SOCIO,
            valor_pagado=0,
        ).delete()
