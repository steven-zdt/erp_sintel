"""
Lo que Bancos deshace al eliminar en cascada (decisiones del usuario 2026-11-30).

Al borrar un documento se quitan las aplicaciones y propuestas que lo apuntaban; el movimiento del extracto se
conserva (es un hecho del banco) y vuelve a quedar pendiente. Al borrar una aplicacion, un movimiento, un
extracto o una cuenta se deshace lo que esa aplicacion habia abonado, y los asientos cargados desde el
movimiento se borran con el (Contabilidad avisa que no se pueden volver a generar).
"""

from decimal import Decimal

from apps.core.eliminacion import CUALQUIERA, Eliminacion, antes_de_eliminar

CERO = Decimal("0")


def _referencias(objeto, eliminacion: Eliminacion) -> None:
    from apps.bancos.models import MovimientoBancarioAplicacion

    referencia = getattr(objeto, "uuid", None)
    if referencia is None or objeto._meta.app_label == "bancos":
        return
    for aplicacion in MovimientoBancarioAplicacion.objects.filter(referencia_uuid=referencia):
        eliminacion.eliminar(aplicacion)


def _revisar_movimiento(transaccion_id: int, eliminacion: Eliminacion) -> None:
    def revisar():
        from apps.bancos.models import TransaccionBancaria
        from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService

        transaccion = TransaccionBancaria.objects.filter(pk=transaccion_id).first()
        if transaccion is not None:
            MovimientoBancarioAplicacionCRUDService._sincronizar_conciliado(transaccion)

    eliminacion.al_terminar(("movimiento_banco", transaccion_id), revisar)


def _aplicacion(aplicacion, eliminacion: Eliminacion) -> None:
    if not eliminacion.incluye("bancos.TransaccionBancaria", aplicacion.transaccion_id):
        eliminacion.aviso(
            "Los movimientos del banco se conservan; lo que tenían aplicado vuelve a quedar pendiente."
        )
        _revisar_movimiento(aplicacion.transaccion_id, eliminacion)
    referencia = aplicacion.referencia_uuid
    if referencia is None:
        return
    if aplicacion.tipo_referencia == "PRESTAMO_RECIBIDO":
        _borrar_prestamo(referencia, eliminacion)
    elif aplicacion.tipo_referencia in ("FACTURA_VENTA", "FACTURA_COMPRA"):
        _deshacer_abono(aplicacion, eliminacion)


def _borrar_prestamo(referencia, eliminacion: Eliminacion) -> None:
    """La deuda de un prestamo de socio nace con su aplicacion: se borra con ella."""
    from apps.proveedores.models import CuentasPagar

    deuda = CuentasPagar.objects.filter(
        uuid=referencia, tipo_deuda=CuentasPagar.TipoDeuda.PRESTAMO_SOCIO
    ).first()
    if deuda is None or eliminacion.incluye("proveedores.CuentasPagar", deuda.pk):
        return
    eliminacion.aviso("Se borra la deuda del préstamo del socio, con los abonos que tenga.")
    eliminacion.eliminar(deuda)


def _deshacer_abono(aplicacion, eliminacion: Eliminacion) -> None:
    """Quita de la cartera o de la cuenta por pagar lo que esta aplicacion habia abonado."""
    from apps.bancos.models import SincronizacionBancaria, TransaccionBancaria
    from apps.clientes.models import Cartera, PagoCliente
    from apps.facturas.models import Factura
    from apps.proveedores.models import CuentasPagar, PagoProveedor

    referencia, monto = aplicacion.referencia_uuid, aplicacion.monto_aplicado
    factura = Factura.objects.filter(uuid=referencia).first()
    if factura is None or eliminacion.incluye("facturas.Factura", factura.pk):
        return
    fecha = (
        TransaccionBancaria.objects.filter(pk=aplicacion.transaccion_id)
        .values_list("fecha", flat=True)
        .first()
    )
    pendiente = SincronizacionBancaria.objects.filter(
        operacion="ABONO", estado="PENDIENTE", factura_uuid=referencia, monto=monto, fecha=fecha
    ).first()
    if pendiente is not None:  # el abono nunca se hizo
        eliminacion.eliminar(pendiente)
        return
    if aplicacion.tipo_referencia == "FACTURA_VENTA":
        deuda = Cartera.objects.filter(factura_uuid=referencia).first()
        pagos = PagoCliente.objects.filter(cartera=deuda)
    else:
        deuda = CuentasPagar.objects.filter(factura_uuid=referencia).first()
        pagos = PagoProveedor.objects.filter(cuenta_pagar=deuda)
    if deuda is None or eliminacion.incluye(deuda._meta.label, deuda.pk):
        return
    usados = eliminacion.datos.setdefault("pagos_bancarios", set())
    pares = [
        pago
        for pago in pagos.filter(
            origen="BANCOS", estado="CONFIRMADO", monto=monto, fecha=fecha
        ).order_by("-id")
        if (pago._meta.label, pago.pk) not in usados
    ]
    if pares:
        # Si uno ya se esta borrando, es el de esta aplicacion; los demas son iguales entre si.
        borrandose = [p for p in pares if eliminacion.incluye(p._meta.label, p.pk)]
        pago = (borrandose or pares)[0]
        usados.add((pago._meta.label, pago.pk))
        eliminacion.eliminar(pago)
        return
    if deuda.valor_pagado <= CERO:
        return
    eliminacion.aviso(
        "Hay aplicaciones sin un pago identificable: se anota la devolución del abono en la cartera "
        "o en la cuenta por pagar."
    )
    eliminacion.al_terminar(("abono", aplicacion.pk), lambda: _revertir(referencia, monto))


def _revertir(referencia, monto: Decimal) -> None:
    from apps.bancos.services.payment_application_service import PaymentApplicationService

    PaymentApplicationService.revertir_documento(
        referencia, monto, motivo="Aplicacion bancaria eliminada."
    )


def _cobro_de_banco(pago, eliminacion: Eliminacion) -> None:
    if eliminacion.incluye("clientes.Cartera", pago.cartera_id):
        return
    _quitar_aplicacion(pago, "FACTURA_VENTA", pago.cartera.factura_uuid, eliminacion)


def _pago_de_banco(pago, eliminacion: Eliminacion) -> None:
    if eliminacion.incluye("proveedores.CuentasPagar", pago.cuenta_pagar_id):
        return
    _quitar_aplicacion(pago, "FACTURA_COMPRA", pago.cuenta_pagar.factura_uuid, eliminacion)


def _quitar_aplicacion(pago, tipo: str, referencia, eliminacion: Eliminacion) -> None:
    """Un pago hecho desde Bancos que se borra se lleva su aplicacion, si se identifica con certeza."""
    from apps.bancos.models import MovimientoBancarioAplicacion

    if pago.origen != "BANCOS" or pago.monto <= CERO or pago.estado == "REVERSADO":
        return
    candidatas = list(
        MovimientoBancarioAplicacion.objects.filter(
            tipo_referencia=tipo,
            referencia_uuid=referencia,
            monto_aplicado=pago.monto,
            transaccion__fecha=pago.fecha,
        )
    )
    if any(eliminacion.incluye(a._meta.label, a.pk) for a in candidatas):
        return
    if len(candidatas) == 1:
        eliminacion.eliminar(candidatas[0])
    else:  # sin certeza de cual es, no se escoge una
        eliminacion.aviso(
            "El pago vino de Bancos y no se identifica su aplicación: quítela en Bancos."
        )


def _movimiento(transaccion, eliminacion: Eliminacion) -> None:
    from apps.bancos.models import SoportePagoCorreo
    from apps.bancos.services.crud_service import TransaccionBancariaCRUDService
    from apps.facturas.models import Factura
    from apps.proveedores.models import PagoProveedor

    if not eliminacion.incluye("bancos.ExtractoBancario", transaccion.extracto_id):
        eliminacion.aviso(
            "El extracto queda sin ese movimiento: sus saldos ya no cuadran con el archivo del banco."
        )
    if SoportePagoCorreo.objects.filter(transaccion=transaccion).update(
        transaccion=None, estado=SoportePagoCorreo.Estado.PENDIENTE
    ):
        eliminacion.aviso("Hay soportes de pago del correo que vuelven a quedar pendientes.")
    if PagoProveedor.objects.filter(respaldo_transaccion_uuid=transaccion.uuid).update(
        historico_sin_respaldo=True, respaldo_transaccion_uuid=None, respaldo_motivo=""
    ):
        eliminacion.aviso("Hay pagos a proveedores que quedan sin respaldo bancario.")
    # El vinculo directo (sin aplicacion) abono la factura: se devuelve igual.
    if transaccion.conciliado and transaccion.factura_uuid:
        factura = Factura.objects.filter(uuid=transaccion.factura_uuid).first()
        if factura is not None and not eliminacion.incluye("facturas.Factura", factura.pk):
            TransaccionBancariaCRUDService.conciliar_transaccion(transaccion, {"conciliado": False})


def _propuesta(propuesta, eliminacion: Eliminacion) -> None:
    if propuesta.estado_aplicacion == "APLICADA" and not eliminacion.incluye(
        "bancos.TransaccionBancaria", propuesta.transaccion_id
    ):
        eliminacion.aviso(
            "La propuesta ya estaba aplicada: su aplicación en Bancos y el abono se conservan."
        )


def _soporte(soporte, eliminacion: Eliminacion) -> None:
    eliminacion.aviso("El soporte se puede volver a traer buscando de nuevo en el correo.")


def _factura(factura, eliminacion: Eliminacion) -> None:
    from apps.bancos.models import (
        CorrelacionPropuesta,
        PropuestaPagoProveedor,
        SincronizacionBancaria,
        TransaccionBancaria,
    )

    for transaccion in TransaccionBancaria.objects.filter(factura_uuid=factura.uuid):
        TransaccionBancaria.objects.filter(pk=transaccion.pk).update(factura_uuid=None)
        eliminacion.aviso("Hay movimientos del banco que quedan sin la factura vinculada.")
        _revisar_movimiento(transaccion.pk, eliminacion)
    for pendiente in SincronizacionBancaria.objects.filter(factura_uuid=factura.uuid):
        eliminacion.eliminar(pendiente)
    # Una propuesta sin aplicar sobre una factura borrada ya no sirve; las aplicadas quedan como historia.
    uuid = str(factura.uuid)
    for modelo in (CorrelacionPropuesta, PropuestaPagoProveedor):
        for propuesta in modelo.objects.exclude(estado_aplicacion="APLICADA"):
            if any(str(a.get("factura_uuid")) == uuid for a in propuesta.asignaciones or []):
                eliminacion.eliminar(propuesta)


def _cliente(cliente, eliminacion: Eliminacion) -> None:
    from apps.bancos.models import TransaccionBancaria

    for transaccion in TransaccionBancaria.objects.filter(cliente_uuid=cliente.uuid):
        TransaccionBancaria.objects.filter(pk=transaccion.pk).update(cliente_uuid=None)
        _revisar_movimiento(transaccion.pk, eliminacion)


def _proveedor(proveedor, eliminacion: Eliminacion) -> None:
    from apps.bancos.models import PropuestaPagoProveedor, TransaccionBancaria

    for transaccion in TransaccionBancaria.objects.filter(proveedor_uuid=proveedor.uuid):
        TransaccionBancaria.objects.filter(pk=transaccion.pk).update(proveedor_uuid=None)
        _revisar_movimiento(transaccion.pk, eliminacion)
    for propuesta in PropuestaPagoProveedor.objects.filter(proveedor_uuid=proveedor.uuid).exclude(
        estado_aplicacion="APLICADA"
    ):
        eliminacion.eliminar(propuesta)


def conectar() -> None:
    antes_de_eliminar(CUALQUIERA, _referencias)
    antes_de_eliminar("bancos.MovimientoBancarioAplicacion", _aplicacion)
    antes_de_eliminar("bancos.TransaccionBancaria", _movimiento)
    antes_de_eliminar("bancos.CorrelacionPropuesta", _propuesta)
    antes_de_eliminar("bancos.PropuestaPagoProveedor", _propuesta)
    antes_de_eliminar("bancos.SoportePagoCorreo", _soporte)
    antes_de_eliminar("clientes.PagoCliente", _cobro_de_banco)
    antes_de_eliminar("proveedores.PagoProveedor", _pago_de_banco)
    antes_de_eliminar("facturas.Factura", _factura)
    antes_de_eliminar("clientes.Cliente", _cliente)
    antes_de_eliminar("proveedores.Proveedor", _proveedor)
