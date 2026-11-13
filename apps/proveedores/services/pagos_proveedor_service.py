"""
Pagos a proveedores (plan PLAN_ACCION_CUENTAS_POR_PAGAR_CENTRO_UNICO_OBLIGACIONES_Y_PAGOS.md, Entrega 1).

Paridad con `apps/clientes/services/pagos_cartera_service.py`: aqui se registra y se reversa cada
pago a una obligacion (factura de compra). `Factura.valor_pagado/estado_pago` es una proyeccion que
se escribe solo a traves de `CuentasPagarBusinessService.aplicar_abono` / `reversar_pago`.

Cada fila de `PagoProveedor` es la aplicacion de un pago a una obligacion; un pago que cubre varias
son varias filas con el mismo `grupo`. Un reverso es una fila de monto negativo con `reversa_de`; el
pago original queda REVERSADO y la obligacion se libera (saldo y estado vuelven).
"""

import uuid as uuid_lib
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import CuentasPagar, PagoProveedor, Proveedor
from .business_service import CuentasPagarBusinessService

CERO = Decimal("0.00")


def _decimal(valor, campo: str) -> Decimal:
    try:
        return Decimal(str(valor)).quantize(CERO)
    except Exception:
        raise ValidationError({campo: ["Valor numerico invalido."]}) from None


class PagoProveedorService:
    @staticmethod
    @transaction.atomic
    def registrar_pago(
        *,
        aplicaciones: list[dict],
        fecha=None,
        medio: str = "",
        referencia: str = "",
        observaciones: str = "",
        valor_total_pago=None,
        origen: str = "MANUAL",
        perfil=None,
        contabilizar: bool = True,
        transaccion_uuid=None,
        soporte_correo_uuid=None,
        confirmado_por=None,
    ) -> list[PagoProveedor]:
        """
        Registra un pago confirmado y lo aplica a una o varias obligaciones del MISMO proveedor.

        `aplicaciones`: `[{"cuenta_pagar_uuid": <uuid de la CxP o de la Factura de compra>,
        "valor": <monto>}]`. `valor_total_pago` (opcional) debe igualar la suma: no hay saldo a
        favor, un excedente se rechaza.
        """
        if not aplicaciones:
            raise ValidationError({"aplicaciones": ["Indique al menos una factura a pagar."]})
        fecha = fecha or timezone.localdate()
        if fecha > timezone.localdate():
            raise ValidationError({"fecha": ["La fecha del pago no puede ser futura."]})
        medio = (medio or "").strip().upper()
        if medio and medio not in dict(PagoProveedor.MEDIOS):
            raise ValidationError({"medio": ["Medio de pago no valido."]})
        referencia = (referencia or "").strip()
        if origen not in dict(PagoProveedor.ORIGENES):
            raise ValidationError({"origen": ["Origen de pago no valido."]})

        # Se resuelven (y materializan) las obligaciones; el orden por pk evita interbloqueos.
        resueltas: dict[int, tuple[CuentasPagar, Decimal]] = {}
        for item in aplicaciones:
            valor = _decimal(item.get("valor"), "valor")
            if valor <= CERO:
                raise ValidationError({"valor": ["El valor aplicado debe ser mayor a cero."]})
            try:
                cuenta = CuentasPagarBusinessService.resolver_cuenta_pagar(
                    item.get("cuenta_pagar_uuid")
                )
            except Exception:
                cuenta = None
            if cuenta is None:
                raise ValidationError({"cuenta_pagar_uuid": ["La factura de compra no existe."]})
            if cuenta.pk in resueltas:
                raise ValidationError(
                    {"aplicaciones": [f"La factura {cuenta.numero_factura} esta repetida."]}
                )
            resueltas[cuenta.pk] = (cuenta, valor)

        proveedores = {c.proveedor_id for c, _ in resueltas.values()}
        if len(proveedores) != 1:
            raise ValidationError(
                {"aplicaciones": ["Un pago solo puede aplicarse a facturas de un mismo proveedor."]}
            )
        proveedor = Proveedor.objects.select_for_update().get(pk=proveedores.pop())

        total = sum((v for _, v in resueltas.values()), CERO)
        if valor_total_pago not in (None, ""):
            declarado = _decimal(valor_total_pago, "valor_total_pago")
            if declarado != total:
                raise ValidationError(
                    {
                        "valor_total_pago": [
                            f"El valor del pago ({declarado}) no coincide con lo aplicado ({total}). "
                            "Un excedente (saldo a favor) aun no se admite."
                        ]
                    }
                )

        PagoProveedorService._validar_evidencia(
            origen, medio, referencia, observaciones, transaccion_uuid
        )
        PagoProveedorService._validar_pagables(resueltas)
        PagoProveedorService._validar_duplicados(proveedor, medio, referencia)

        grupo = uuid_lib.uuid4()
        detalle_base = {
            "medio": medio,
            "referencia": referencia,
            "grupo": grupo,
            "valor_total_pago": total,
            "registrado_por": perfil,
            "confirmado_por": confirmado_por or perfil,
            "confirmado_at": timezone.now(),
            "soporte_correo_uuid": soporte_correo_uuid,
        }
        pagos = []
        for pk in sorted(resueltas):
            cuenta, valor = resueltas[pk]
            _c, pago = CuentasPagarBusinessService.aplicar_abono(
                str(cuenta.uuid),
                valor,
                observaciones,
                fecha=fecha,
                origen=origen,
                contabilizar=contabilizar,
                detalle=detalle_base,
            )
            pagos.append(pago)
        if transaccion_uuid:
            # El soporte ya esta en Bancos: se vincula al registrar (si no, el pago queda "sin respaldo").
            if len(pagos) != 1:
                raise ValidationError(
                    {
                        "transaccion_uuid": [
                            "Solo se vincula un debito a un pago de una sola factura."
                        ]
                    }
                )
            pagos = [
                PagoProveedorService.respaldar_pago(
                    pago_uuid=pagos[0].uuid,
                    transaccion_uuid=transaccion_uuid,
                    motivo="Vinculado al registrar el pago",
                    perfil=perfil,
                )
            ]
        return pagos

    @staticmethod
    def _validar_evidencia(origen, medio, referencia, observaciones, transaccion_uuid) -> None:
        """
        D-P4 (decision del usuario 2026-11-13): un pago hecho a mano (MANUAL o desde un comprobante del correo)
        debe decir como se pago y dejar rastro. Medio obligatorio; TRANSFERENCIA, PSE y CONSIGNACION exigen
        la referencia, CHEQUE el numero del cheque (como referencia), EFECTIVO y OTRO una observacion que
        explique el pago. Si el debito ya esta en Bancos (`transaccion_uuid`) Bancos es la evidencia. Los pagos
        LOTE (historicos) y BANCOS no pasan por aqui.
        """
        if origen not in ("MANUAL", "CORREO") or transaccion_uuid:
            return
        if not medio:
            raise ValidationError({"medio": ["Indique como se pago (medio de pago)."]})
        if medio in ("TRANSFERENCIA", "PSE", "CONSIGNACION") and not referencia:
            raise ValidationError(
                {"referencia": ["Indique la referencia o numero de aprobacion del pago."]}
            )
        if medio == "CHEQUE" and not referencia:
            raise ValidationError({"referencia": ["Indique el numero del cheque."]})
        if medio in ("EFECTIVO", "OTRO") and not (observaciones or "").strip():
            raise ValidationError(
                {"observaciones": ["Explique el pago en efectivo u otro medio (observaciones)."]}
            )

    @staticmethod
    def _validar_pagables(resueltas: dict) -> None:
        """No se paga una obligacion anulada, una nota credito ni una factura rechazada/anulada."""
        from apps.facturas.models import Factura

        for cuenta, _valor in resueltas.values():
            if cuenta.anulada:
                raise ValidationError(
                    {
                        "aplicaciones": [
                            f"La obligacion {cuenta.numero_factura} esta anulada: no admite pagos."
                        ]
                    }
                )
            if not cuenta.factura_uuid:
                continue
            factura = (
                Factura.objects.filter(uuid=cuenta.factura_uuid)
                .only("estado", "naturaleza", "tipo")
                .first()
            )
            if factura and (
                factura.tipo == Factura.TipoFactura.NC
                or factura.naturaleza != Factura.Naturaleza.COMPRA
                or factura.estado in (Factura.Estado.ANULADA, Factura.Estado.RECHAZADA)
            ):
                raise ValidationError(
                    {
                        "aplicaciones": [
                            f"La factura {cuenta.numero_factura} no es pagable "
                            "(anulada, rechazada, nota credito o no es de compra)."
                        ]
                    }
                )

    @staticmethod
    def _validar_duplicados(proveedor, medio, referencia) -> None:
        if not (referencia and medio):
            return
        vivos = PagoProveedor.objects.filter(
            cuenta_pagar__proveedor=proveedor, estado="CONFIRMADO", monto__gt=0
        )
        if vivos.filter(medio=medio, referencia=referencia).exists():
            raise ValidationError(
                {
                    "referencia": [
                        f"Ya existe un pago a este proveedor con {medio} y la referencia "
                        f"'{referencia}'."
                    ]
                }
            )

    @staticmethod
    @transaction.atomic
    def reversar_pago(*, pago_uuid, motivo: str, perfil=None) -> PagoProveedor:
        """
        Reversa una aplicacion de pago confirmada: la obligacion se LIBERA (saldo y estado vuelven).
        Nunca se borra el pago: queda REVERSADO y se agrega una fila de monto negativo (lo que
        Contabilidad lee para anular el egreso).
        """
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValidationError({"motivo": ["Indique el motivo del reverso."]})

        pago = PagoProveedor.objects.select_for_update().filter(uuid=pago_uuid).first()
        if pago is None:
            raise ValidationError({"pago_uuid": ["El pago no existe."]})
        if pago.monto <= CERO or pago.reversa_de_id:
            raise ValidationError({"pago_uuid": ["Solo se reversa un pago, no un reverso."]})
        if pago.estado == "REVERSADO":
            raise ValidationError({"pago_uuid": ["El pago ya fue reversado."]})
        if pago.origen == "BANCOS":
            raise ValidationError(
                {
                    "pago_uuid": [
                        "Este pago lo aplico Bancos: se reversa quitando la aplicacion del "
                        "movimiento en Bancos."
                    ]
                }
            )

        cuenta = CuentasPagar.objects.select_for_update().get(pk=pago.cuenta_pagar_id)
        if pago.monto > cuenta.valor_pagado:
            raise ValidationError(
                {"pago_uuid": ["El reverso supera lo pagado de la factura (revise la obligacion)."]}
            )
        if cuenta.factura_uuid:
            from apps.facturas.models import Factura
            from apps.facturas.services.pagos_service import PagoFacturaService

            factura = Factura.objects.select_for_update().filter(uuid=cuenta.factura_uuid).first()
            if factura:
                factura = PagoFacturaService.revertir_abono(factura, pago.monto, bloquear=False)
                cuenta.valor_pagado = factura.valor_pagado
            else:
                cuenta.valor_pagado -= pago.monto
        else:
            cuenta.valor_pagado -= pago.monto
        cuenta.save()

        reverso = PagoProveedor.objects.create(
            cuenta_pagar=cuenta,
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

    @staticmethod
    def pagos_sin_respaldo():
        """Pagos vigentes marcados como historico sin respaldo bancario (decision D-P1)."""
        return (
            PagoProveedor.objects.filter(
                historico_sin_respaldo=True, estado="CONFIRMADO", monto__gt=0
            )
            .select_related("cuenta_pagar__proveedor")
            .order_by("fecha", "id")
        )

    @staticmethod
    def debitos_candidatos(pago: PagoProveedor) -> list:
        """Debitos del extracto por el MISMO valor, sin aplicar y que no respalden ya otro pago (candidatos)."""
        from apps.bancos.models import TransaccionBancaria

        usados = PagoProveedor.objects.filter(respaldo_transaccion_uuid__isnull=False).values(
            "respaldo_transaccion_uuid"
        )
        return list(
            TransaccionBancaria.objects.filter(valor=-pago.monto, aplicaciones__isnull=True)
            .exclude(uuid__in=usados)
            .order_by("fecha")
        )

    @staticmethod
    @transaction.atomic
    def respaldar_pago(*, pago_uuid, transaccion_uuid, motivo: str, perfil=None) -> PagoProveedor:
        """
        Una persona vincula un pago historico sin respaldo con el debito del extracto que lo explica: el pago
        deja de estar marcado. No mueve saldos ni asientos (el pago ya existe); solo deja la evidencia.
        Exige MISMO valor y que el debito no este aplicado ni respalde ya otro pago.
        """
        from apps.bancos.models import TransaccionBancaria

        motivo = (motivo or "").strip()
        if len(motivo) < 5:
            raise ValidationError({"motivo": ["Escriba el motivo (al menos 5 caracteres)."]})
        pago = PagoProveedor.objects.select_for_update().filter(uuid=pago_uuid).first()
        if pago is None:
            raise ValidationError({"pago_uuid": ["El pago no existe."]})
        if pago.monto <= CERO or pago.estado != "CONFIRMADO" or not pago.historico_sin_respaldo:
            raise ValidationError(
                {
                    "pago_uuid": [
                        "Solo se respalda un pago vigente marcado como historico sin respaldo."
                    ]
                }
            )
        tx = TransaccionBancaria.objects.select_for_update().filter(uuid=transaccion_uuid).first()
        if tx is None:
            raise ValidationError({"transaccion_uuid": ["El movimiento no existe."]})
        if tx.valor >= CERO or abs(tx.valor) != pago.monto:
            raise ValidationError(
                {
                    "transaccion_uuid": [
                        f"El movimiento debe ser un debito por el mismo valor del pago ({pago.monto})."
                    ]
                }
            )
        if tx.aplicaciones.exists():
            raise ValidationError(
                {
                    "transaccion_uuid": [
                        "Ese movimiento ya esta aplicado a otro documento en Bancos."
                    ]
                }
            )
        if PagoProveedor.objects.filter(respaldo_transaccion_uuid=tx.uuid).exists():
            raise ValidationError({"transaccion_uuid": ["Ese movimiento ya respalda otro pago."]})
        pago.historico_sin_respaldo = False
        pago.respaldo_transaccion_uuid = tx.uuid
        pago.respaldo_motivo = motivo[:300]
        pago.save(
            update_fields=[
                "historico_sin_respaldo",
                "respaldo_transaccion_uuid",
                "respaldo_motivo",
                "updated_at",
            ]
        )
        return pago
