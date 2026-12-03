"""
Eliminacion en cascada de clientes y cartera (decisiones del usuario 2026-11-30): borrar un cliente borra sus
contactos, cartera, pagos y ventas; sus facturas, cotizaciones y requisiciones se conservan sin el. Borrar una
cartera o un cobro devuelve el saldo de la factura que se conserva.
"""

from collections import defaultdict
from decimal import Decimal

from apps.core.eliminacion import Eliminacion, antes_de_eliminar, conservar_al_eliminar

CERO = Decimal("0")


def _cliente(cliente, eliminacion: Eliminacion) -> None:
    from apps.facturas.models import Factura

    facturas = Factura.objects.filter(cliente_uuid=cliente.uuid).update(cliente_uuid=None)
    if facturas:
        eliminacion.aviso(f"Se conservan {facturas} factura(s) del cliente, sin el vínculo.")


def _cartera(cartera, eliminacion: Eliminacion) -> None:
    from apps.bancos.models import MovimientoBancarioAplicacion
    from apps.facturas.models import Factura

    if cartera.valor_pagado > CERO:
        eliminacion.aviso(
            "Se borra cartera con cobros registrados: eliminarla no devuelve el dinero."
        )
    factura = Factura.objects.filter(uuid=cartera.factura_uuid).first()
    if factura is None or eliminacion.incluye("facturas.Factura", factura.pk):
        return
    for aplicacion in MovimientoBancarioAplicacion.objects.filter(
        referencia_uuid=factura.uuid, tipo_referencia="FACTURA_VENTA"
    ):
        eliminacion.eliminar(aplicacion)
    if eliminacion.incluye("clientes.Cliente", cartera.cliente_id):
        eliminacion.aviso("Las facturas se conservan como no pagadas.")
    else:
        eliminacion.aviso(
            "Las facturas se conservan como no pagadas; si siguen vencidas, la cartera se vuelve a crear sola."
        )
    factura_id = factura.pk
    eliminacion.al_terminar(("sin_cobros", factura_id), lambda: _sin_cobros(factura_id))


def _sin_cobros(factura_id: int) -> None:
    from apps.facturas.services.pagos_service import PagoFacturaService

    PagoFacturaService.ajustar_pagado(factura_id, None)


def _cobro(pago, eliminacion: Eliminacion) -> None:
    """Un cobro y su reverso se borran juntos; la cartera recupera la diferencia neta."""
    if eliminacion.incluye("clientes.Cartera", pago.cartera_id):
        return
    if pago.reversa_de_id:
        original = pago.reversa_de
        # El vinculo protege al cobro original: se suelta para poder borrar los dos.
        type(pago).objects.filter(pk=pago.pk).update(reversa_de=None)
        eliminacion.eliminar(original)
    cartera_id = pago.cartera_id
    montos = eliminacion.datos.setdefault("cobros", defaultdict(Decimal))
    montos[cartera_id] += pago.monto
    eliminacion.al_terminar(
        ("cartera", cartera_id), lambda: _devolver_saldo(cartera_id, montos[cartera_id])
    )


def _devolver_saldo(cartera_id: int, monto: Decimal) -> None:
    from apps.clientes.models import Cartera
    from apps.facturas.models import Factura
    from apps.facturas.services.pagos_service import PagoFacturaService

    cartera = Cartera.objects.select_for_update().filter(pk=cartera_id).first()
    if cartera is None or monto == CERO:
        return
    factura = Factura.objects.filter(uuid=cartera.factura_uuid).first()
    if factura is not None:
        PagoFacturaService.ajustar_pagado(factura.pk, monto)
    cartera.valor_pagado = max(cartera.valor_pagado - monto, CERO)
    cartera.save()


def _contacto(contacto, eliminacion: Eliminacion) -> None:
    from apps.clientes.models import ContactoCliente

    if eliminacion.incluye("clientes.Cliente", contacto.cliente_id):
        return
    if not (contacto.es_representante_legal and contacto.activo):
        return
    if contacto.cliente.tipo_persona != "JURIDICA":
        return
    otros = ContactoCliente.objects.filter(
        cliente_id=contacto.cliente_id, es_representante_legal=True, activo=True
    ).exclude(pk=contacto.pk)
    if not otros.exists():
        eliminacion.aviso("El cliente queda sin representante legal activo: registre otro.")


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso("Es la plantilla vigente: deje otra activa antes de crear clientes.")


def conectar() -> None:
    conservar_al_eliminar("compras_requisiciones.RequisicionCompra.cliente")
    antes_de_eliminar("clientes.Cliente", _cliente)
    antes_de_eliminar("clientes.Cartera", _cartera)
    antes_de_eliminar("clientes.PagoCliente", _cobro)
    antes_de_eliminar("clientes.ContactoCliente", _contacto)
    antes_de_eliminar("clientes.PlantillaCliente", _plantilla)
