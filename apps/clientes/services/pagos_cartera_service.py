"""
Pagos de Cartera (plan PLAN_ACCION_MODULO_CARTERA_ERP_SINTEL.md, Fase 1).

Cartera es la UNICA escritora del pago de las facturas de venta: aqui se registra, confirma y
reversa cada pago. `Factura.valor_pagado/estado_pago` son una proyeccion que solo se escribe a
traves de `CarteraBusinessService.aplicar_abono` / `reversar_pago`. Un candidato (p. ej. un correo
con un comprobante) NO es un pago: solo existe lo que una persona confirma.

Cada fila de `PagoCliente` es la aplicacion de un pago a una factura; un pago que cubre varias
facturas son varias filas con el mismo `grupo`. Un reverso es una fila de monto negativo con
`reversa_de`; el cobro original queda REVERSADO y la factura se libera (saldo y estado vuelven).
"""

import uuid as uuid_lib
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import Cartera, Cliente, PagoCliente
from .business_service import CarteraBusinessService

CERO = Decimal("0.00")


def _decimal(valor, campo: str) -> Decimal:
    try:
        return Decimal(str(valor)).quantize(CERO)
    except Exception:
        raise ValidationError({campo: ["Valor numerico invalido."]}) from None


class PagoCarteraService:
    @staticmethod
    @transaction.atomic
    def registrar_pago(
        *,
        aplicaciones: list[dict],
        fecha=None,
        medio: str = "",
        referencia: str = "",
        observaciones: str = "",
        valor_recibido=None,
        origen: str = "MANUAL",
        soporte_correo_uuid=None,
        perfil=None,
        contabilizar: bool = True,
    ) -> list[PagoCliente]:
        """
        Registra un pago confirmado y lo aplica a una o varias facturas del MISMO cliente.

        `aplicaciones`: `[{"cartera_uuid": <uuid de la Cartera o de la Factura de venta>,
        "valor": <monto recibido para esa factura>}]`. Si el valor supera el saldo (o le faltan solo
        centavos) se abona el saldo: no hay saldo a favor y la diferencia queda anotada en el cobro.
        `valor_recibido` (opcional) debe igualar la suma de los valores indicados.
        """
        if not aplicaciones:
            raise ValidationError({"aplicaciones": ["Indique al menos una factura a pagar."]})
        fecha = fecha or timezone.localdate()
        if fecha > timezone.localdate():
            raise ValidationError({"fecha": ["La fecha del pago no puede ser futura."]})
        medio = (medio or "").strip().upper()
        if medio and medio not in dict(PagoCliente.MEDIOS):
            raise ValidationError({"medio": ["Medio de pago no valido."]})
        referencia = (referencia or "").strip()
        if origen not in dict(PagoCliente.ORIGENES):
            raise ValidationError({"origen": ["Origen de pago no valido."]})

        # Se resuelven (y materializan) las carteras; el orden por pk evita interbloqueos.
        resueltas: dict[int, tuple[Cartera, Decimal]] = {}
        for item in aplicaciones:
            valor = _decimal(item.get("valor"), "valor")
            if valor <= CERO:
                raise ValidationError({"valor": ["El valor aplicado debe ser mayor a cero."]})
            cartera = CarteraBusinessService.resolver_cartera(item.get("cartera_uuid"))
            if cartera is None:
                raise ValidationError({"cartera_uuid": ["La factura de venta no existe."]})
            if cartera.pk in resueltas:
                raise ValidationError(
                    {"aplicaciones": [f"La factura {cartera.numero_factura} esta repetida."]}
                )
            resueltas[cartera.pk] = (cartera, valor)

        clientes = {c.cliente_id for c, _ in resueltas.values()}
        if len(clientes) != 1:
            raise ValidationError(
                {"aplicaciones": ["Un pago solo puede aplicarse a facturas de un mismo cliente."]}
            )
        cliente = Cliente.objects.select_for_update().get(pk=clientes.pop())

        total = sum((v for _, v in resueltas.values()), CERO)
        if valor_recibido not in (None, ""):
            recibido = _decimal(valor_recibido, "valor_recibido")
            if recibido != total:
                raise ValidationError(
                    {
                        "valor_recibido": [
                            f"El valor recibido ({recibido}) no coincide con la suma de los "
                            f"valores por factura ({total})."
                        ]
                    }
                )
        recibido = total

        PagoCarteraService._validar_cobrables(resueltas)
        PagoCarteraService._validar_duplicados(
            cliente, medio, referencia, soporte_correo_uuid, fecha
        )

        grupo = uuid_lib.uuid4()
        ahora = timezone.now()
        detalle_base = {
            "medio": medio,
            "referencia": referencia,
            "grupo": grupo,
            "valor_recibido": recibido,
            "soporte_correo_uuid": soporte_correo_uuid,
            "registrado_por": perfil,
            "confirmado_por": perfil,
            "confirmado_at": ahora,
            "observaciones": (observaciones or "")[:300],
        }
        pagos = []
        for pk in sorted(resueltas):
            cartera, valor = resueltas[pk]
            _c, _m, pago = CarteraBusinessService.aplicar_abono(
                cartera.uuid,
                valor,
                fecha=fecha,
                origen=origen,
                contabilizar=contabilizar,
                detalle=detalle_base,
            )
            pagos.append(pago)
        return pagos

    @staticmethod
    def _validar_cobrables(resueltas: dict) -> None:
        """No se aplica a facturas anuladas o rechazadas, ni antes de su emision."""
        from apps.facturas.models import Factura

        for cartera, _valor in resueltas.values():
            if not cartera.factura_uuid:
                continue
            factura = (
                Factura.objects.filter(uuid=cartera.factura_uuid)
                .only("estado", "naturaleza")
                .first()
            )
            if factura and (
                factura.naturaleza != Factura.Naturaleza.VENTA
                or factura.estado in (Factura.Estado.ANULADA, Factura.Estado.RECHAZADA)
            ):
                raise ValidationError(
                    {
                        "aplicaciones": [
                            f"La factura {cartera.numero_factura} no es cobrable "
                            "(anulada, rechazada o no es de venta)."
                        ]
                    }
                )

    @staticmethod
    def _validar_duplicados(cliente, medio, referencia, soporte_correo_uuid, fecha) -> None:
        vivos = PagoCliente.objects.filter(
            cartera__cliente=cliente, estado="CONFIRMADO", monto__gt=0
        )
        if soporte_correo_uuid and vivos.filter(soporte_correo_uuid=soporte_correo_uuid).exists():
            raise ValidationError(
                {"soporte_correo_uuid": ["Este soporte de correo ya se aplico a un pago."]}
            )
        if referencia and medio and vivos.filter(medio=medio, referencia=referencia).exists():
            raise ValidationError(
                {
                    "referencia": [
                        f"Ya existe un pago de este cliente con {medio} y la referencia "
                        f"'{referencia}'."
                    ]
                }
            )

    @staticmethod
    @transaction.atomic
    def reversar_pago(*, pago_uuid, motivo: str, perfil=None) -> PagoCliente:
        """
        Reversa una aplicacion de pago confirmada: la factura se LIBERA (el saldo y el estado de
        pago vuelven a como estaban). Nunca se borra el cobro: queda REVERSADO y se agrega una fila
        de monto negativo (lo que Contabilidad lee para anular el recaudo).
        """
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValidationError({"motivo": ["Indique el motivo del reverso."]})

        pago = PagoCliente.objects.select_for_update().filter(uuid=pago_uuid).first()
        if pago is None:
            raise ValidationError({"pago_uuid": ["El pago no existe."]})
        if pago.monto <= CERO or pago.reversa_de_id:
            raise ValidationError({"pago_uuid": ["Solo se reversa un pago, no un reverso."]})
        if pago.estado == "REVERSADO":
            raise ValidationError({"pago_uuid": ["El pago ya fue reversado."]})

        cartera = Cartera.objects.select_for_update().get(pk=pago.cartera_id)
        if pago.monto > cartera.valor_pagado:
            raise ValidationError(
                {"pago_uuid": ["El reverso supera lo pagado de la factura (revise la cartera)."]}
            )
        if cartera.factura_uuid:
            from apps.facturas.models import Factura
            from apps.facturas.services.pagos_service import PagoFacturaService

            factura = Factura.objects.select_for_update().filter(uuid=cartera.factura_uuid).first()
            if factura:
                factura = PagoFacturaService.revertir_abono(factura, pago.monto, bloquear=False)
                cartera.valor_pagado = factura.valor_pagado
            else:
                cartera.valor_pagado -= pago.monto
        else:
            cartera.valor_pagado -= pago.monto
        cartera.save()

        reverso = PagoCliente.objects.create(
            cartera=cartera,
            fecha=timezone.localdate(),
            monto=-pago.monto,
            origen=pago.origen,
            contabilizar=pago.contabilizar,
            medio=pago.medio,
            referencia=pago.referencia,
            grupo=pago.grupo,
            reversa_de=pago,
            motivo_reverso=motivo[:300],
            observaciones=f"Reverso: {motivo}"[:300],
            registrado_por=perfil,
            confirmado_por=perfil,
            confirmado_at=timezone.now(),
        )
        pago.estado = "REVERSADO"
        pago.save(update_fields=["estado", "updated_at"])
        return reverso
