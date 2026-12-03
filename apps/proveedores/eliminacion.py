"""
Eliminacion en cascada de proveedores, cuentas por pagar, pagos y caja menor (decisiones del usuario
2026-11-30): borrar un proveedor borra sus representantes, ordenes de compra, gastos, obligaciones y pagos;
sus facturas se conservan sin el. Borrar una obligacion o un pago devuelve lo pagado a lo que se conserva.
"""

from collections import defaultdict
from decimal import Decimal

from apps.core.eliminacion import Eliminacion, antes_de_eliminar

CERO = Decimal("0")


def _proveedor(proveedor, eliminacion: Eliminacion) -> None:
    from apps.facturas.models import Factura

    facturas = Factura.objects.filter(proveedor_uuid=proveedor.uuid).update(proveedor_uuid=None)
    if facturas:
        eliminacion.aviso(
            f"Se conservan {facturas} factura(s) del proveedor, sin el vínculo; si lo registra de "
            "nuevo se vuelven a enlazar."
        )


def _cuenta(cuenta, eliminacion: Eliminacion) -> None:
    from apps.bancos.models import MovimientoBancarioAplicacion
    from apps.facturas.models import Factura
    from apps.proveedores.models import SolicitudPagoProveedor

    if cuenta.valor_pagado > CERO:
        eliminacion.aviso(
            "Se borran obligaciones con pagos registrados: eliminarlas no devuelve el dinero."
        )
    propias = {str(cuenta.uuid), str(cuenta.factura_uuid)}
    for solicitud in SolicitudPagoProveedor.objects.filter(
        proveedor_id=cuenta.proveedor_id, estado="PENDIENTE"
    ):
        aplicaciones = (solicitud.datos or {}).get("aplicaciones") or []
        if any(str(a.get("cuenta_pagar_uuid")) in propias for a in aplicaciones):
            eliminacion.eliminar(solicitud)
    if not cuenta.factura_uuid:
        return
    factura = Factura.objects.filter(uuid=cuenta.factura_uuid).first()
    if factura is None or eliminacion.incluye("facturas.Factura", factura.pk):
        return
    for aplicacion in MovimientoBancarioAplicacion.objects.filter(
        referencia_uuid=factura.uuid, tipo_referencia="FACTURA_COMPRA"
    ):
        eliminacion.eliminar(aplicacion)
    eliminacion.aviso("Las facturas de compra se conservan como no pagadas.")
    factura_id = factura.pk
    eliminacion.al_terminar(("sin_pagos", factura_id), lambda: _sin_pagos(factura_id))


def _sin_pagos(factura_id: int) -> None:
    from apps.facturas.services.pagos_service import PagoFacturaService

    PagoFacturaService.ajustar_pagado(factura_id, None)


def _pago(pago, eliminacion: Eliminacion) -> None:
    """Un pago y su reverso se borran juntos; la obligacion recupera la diferencia neta."""
    if eliminacion.incluye("proveedores.CuentasPagar", pago.cuenta_pagar_id):
        return
    if pago.reversa_de_id:
        original = pago.reversa_de
        # El vinculo protege al pago original: se suelta para poder borrar los dos.
        type(pago).objects.filter(pk=pago.pk).update(reversa_de=None)
        eliminacion.eliminar(original)
    cuenta_id = pago.cuenta_pagar_id
    montos = eliminacion.datos.setdefault("pagos_proveedor", defaultdict(Decimal))
    montos[cuenta_id] += pago.monto
    eliminacion.al_terminar(
        ("cuenta_pagar", cuenta_id), lambda: _devolver_saldo(cuenta_id, montos[cuenta_id])
    )


def _devolver_saldo(cuenta_id: int, monto: Decimal) -> None:
    from apps.facturas.models import Factura
    from apps.facturas.services.pagos_service import PagoFacturaService
    from apps.proveedores.models import CuentasPagar

    cuenta = CuentasPagar.objects.select_for_update().filter(pk=cuenta_id).first()
    if cuenta is None or monto == CERO:
        return
    factura = Factura.objects.filter(uuid=cuenta.factura_uuid).first()
    if factura is not None:
        PagoFacturaService.ajustar_pagado(factura.pk, monto)
    cuenta.valor_pagado = min(max(cuenta.valor_pagado - monto, CERO), cuenta.valor_total)
    cuenta.save()


def _egreso(egreso, eliminacion: Eliminacion) -> None:
    """El egreso se lleva su pago de la obligacion; el arqueo del fondo se vuelve a calcular."""
    pago = egreso.pago
    if pago is not None:
        # El vinculo protege al pago: se suelta para poder borrarlo.
        type(egreso).objects.filter(pk=egreso.pk).update(pago=None)
        eliminacion.eliminar(pago)
    _revisar_fondo(egreso.fondo_id, eliminacion)


def _reposicion(reposicion, eliminacion: Eliminacion) -> None:
    _revisar_fondo(reposicion.fondo_id, eliminacion)


def _revisar_fondo(fondo_id: int, eliminacion: Eliminacion) -> None:
    if eliminacion.incluye("proveedores.FondoCajaMenor", fondo_id):
        return
    eliminacion.al_terminar(("caja_menor", fondo_id), lambda: _arqueo(fondo_id, eliminacion))


def _arqueo(fondo_id: int, eliminacion: Eliminacion) -> None:
    from apps.proveedores.models import FondoCajaMenor
    from apps.proveedores.services.caja_menor_service import CajaMenorService

    fondo = FondoCajaMenor.objects.select_for_update().filter(pk=fondo_id).first()
    if fondo is None:
        return
    resumen = CajaMenorService.resumen(fondo)
    if resumen["por_reponer"] < CERO:
        eliminacion.aviso(
            f"El fondo {fondo.periodo:%Y-%m} queda con reposiciones mayores que sus egresos."
        )
    if fondo.estado != "CERRADO" or fondo.efectivo_contado is None:
        return
    diferencia = fondo.efectivo_contado - resumen["disponible"]
    if diferencia != fondo.diferencia:
        fondo.diferencia = diferencia
        fondo.save(update_fields=["diferencia", "updated_at"])
        eliminacion.aviso(
            f"El arqueo del fondo {fondo.periodo:%Y-%m} queda con una diferencia de {diferencia}."
        )


def _fondo(fondo, eliminacion: Eliminacion) -> None:
    from apps.proveedores.models import FondoCajaMenor

    if FondoCajaMenor.objects.filter(periodo__gt=fondo.periodo).exists():
        eliminacion.aviso(
            "Hay fondos de meses posteriores: su saldo inicial (el sobrante contado) no cambia."
        )


def _representante(representante, eliminacion: Eliminacion) -> None:
    from apps.proveedores.models import Representante

    if eliminacion.incluye("proveedores.Proveedor", representante.proveedor_id):
        return
    if not representante.es_principal:
        return
    otros = Representante.objects.filter(
        proveedor_id=representante.proveedor_id, es_principal=True
    ).exclude(pk=representante.pk)
    if not otros.exists():
        eliminacion.aviso("El proveedor queda sin representante principal: asigne otro.")


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso("Es la plantilla vigente: deje otra activa antes de crear proveedores.")


def conectar() -> None:
    antes_de_eliminar("proveedores.Proveedor", _proveedor)
    antes_de_eliminar("proveedores.CuentasPagar", _cuenta)
    antes_de_eliminar("proveedores.PagoProveedor", _pago)
    antes_de_eliminar("proveedores.EgresoCajaMenor", _egreso)
    antes_de_eliminar("proveedores.ReposicionCajaMenor", _reposicion)
    antes_de_eliminar("proveedores.FondoCajaMenor", _fondo)
    antes_de_eliminar("proveedores.Representante", _representante)
    antes_de_eliminar("proveedores.PlantillaProveedor", _plantilla)
