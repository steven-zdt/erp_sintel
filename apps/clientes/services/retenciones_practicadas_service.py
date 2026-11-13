"""
Retenciones que el CLIENTE practico sobre una factura de venta (ReteFuente, ReteICA, ReteIVA).

Caso de uso: el cliente paga el neto y lo informa en su estado de cuenta o certificado. La retencion no
es plata que vaya a entrar; se registra en la factura como `contabilidad.Retencion` (naturaleza VENTA,
documento origen `facturas.Factura`), igual que las calcula Ventas, y:

- Cartera la descuenta del saldo (`Cartera.valor_retenciones`, recalculado al guardar).
- Contabilidad la lleva al asiento de la venta si aun no se causo, o emite el ajuste
  (anticipo de impuesto contra CxC) con `extractores/retenciones_cliente.py` si ya se causo.

Reglas: solo facturas de venta FE (no notas credito); un tipo por factura (si ya existe uno vigente se
rechaza: hay que reversarlo antes); la suma nueva no puede pasar del saldo por cobrar de la factura;
el monto se toma tal como lo informa el cliente (es lo que dejo de pagar), con base y porcentaje de soporte.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction
from rest_framework.exceptions import ValidationError

TIPOS = ("RETEFUENTE", "RETEICA", "RETEIVA")
CERO = Decimal("0")


def _dec(valor, campo: str) -> Decimal:
    try:
        return Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError({campo: [f"Valor no valido: {valor}"]}) from exc


class RetencionesPracticadasService:
    @staticmethod
    @transaction.atomic
    def registrar(factura_uuid, retenciones: list[dict], notas: str = "") -> dict:
        """`retenciones`: [{"tipo", "monto", "base", "porcentaje"}]. Devuelve la Cartera y lo creado."""
        from apps.contabilidad.models import Retencion
        from apps.contabilidad.services.retenciones_service import RetencionesService
        from apps.facturas.models import Factura

        from .business_service import CarteraBusinessService

        factura = Factura.objects.select_for_update().filter(uuid=factura_uuid).first()
        if factura is None:
            raise ValidationError({"factura": ["La factura no existe."]})
        if factura.naturaleza != Factura.Naturaleza.VENTA or factura.tipo != Factura.TipoFactura.FE:
            raise ValidationError(
                {"factura": [f"{factura.numero} no es una factura de venta por cobrar."]}
            )
        if not retenciones:
            raise ValidationError({"retenciones": ["Indique al menos una retencion."]})

        cartera = CarteraBusinessService.resolver_cartera(str(factura.uuid))
        if cartera is None:
            raise ValidationError({"factura": [f"{factura.numero} no tiene cliente en Cartera."]})

        vistos, filas, total = set(), [], CERO
        for r in retenciones:
            tipo = str(r.get("tipo") or "").upper()
            if tipo not in TIPOS:
                raise ValidationError(
                    {"tipo": [f"Tipo de retencion no valido: {tipo or '(vacio)'}"]}
                )
            if tipo in vistos:
                raise ValidationError({"tipo": [f"{tipo} esta repetida."]})
            vistos.add(tipo)
            monto = _dec(r.get("monto"), "monto").quantize(Decimal("0.01"))
            if monto <= CERO:
                raise ValidationError({"monto": [f"El monto de {tipo} debe ser mayor a cero."]})
            if Retencion.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id=factura.id,
                tipo=tipo,
                reversada=False,
            ).exists():
                raise ValidationError(
                    {"tipo": [f"{factura.numero} ya tiene {tipo} registrada: reversela antes."]}
                )
            filas.append(
                (
                    tipo,
                    monto,
                    _dec(r.get("base", 0), "base"),
                    _dec(r.get("porcentaje", 0), "porcentaje"),
                )
            )
            total += monto
        if total > cartera.saldo:
            raise ValidationError(
                {
                    "retenciones": [
                        f"Las retenciones ({total}) superan el saldo por cobrar de {factura.numero} "
                        f"({cartera.saldo})."
                    ]
                }
            )

        creadas = [
            RetencionesService.crear_retencion(
                tipo=tipo,
                porcentaje=porcentaje,
                base=base,
                monto=monto,
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id=factura.id,
                naturaleza="VENTA",
                notas=(notas or "Retencion practicada por el cliente")[:500],
            )
            for tipo, monto, base, porcentaje in filas
        ]
        cartera.refresh_from_db()
        cartera.save()  # recalcula valor_retenciones, saldo y estado
        return {"cartera": cartera, "retenciones": creadas}
