"""
Eliminacion en cascada de facturas y notas credito (decisiones del usuario 2026-11-30): borrar una factura
borra su venta, su cartera, su obligacion por pagar y los pagos; la orden de compra y la cotizacion se
conservan, y el documento del correo vuelve a quedar disponible para cargarlo. El item suelto solo se borra en
borrador (sus valores vienen del documento fiscal).
"""

from decimal import Decimal

from django.db.models import Q

from apps.core.eliminacion import Eliminacion, antes_de_eliminar

AVISO_DIAN = "Eliminar aquí un documento fiscal no lo anula ante la DIAN."


def _factura(factura, eliminacion: Eliminacion) -> None:
    from apps.clientes.models import Cartera
    from apps.compras.models import OrdenCompra
    from apps.facturas.models import FacturaRevisionManual
    from apps.inventario.models import MovimientoInventario
    from apps.proveedores.models import CuentasPagar
    from apps.proyectos.models import Proyecto, ProyectoFacturaVenta
    from apps.ventas.models import Venta

    if factura.cufe:
        eliminacion.aviso(AVISO_DIAN)
    for venta in Venta.objects.filter(factura_asociada_id=factura.pk):
        eliminacion.eliminar(venta)
    for cartera in Cartera.objects.filter(factura_uuid=factura.uuid):
        eliminacion.eliminar(cartera)
    for cuenta in CuentasPagar.objects.filter(factura_uuid=factura.uuid):
        if cuenta.valor_pagado > Decimal("0"):
            eliminacion.aviso(
                "Se borran obligaciones con pagos registrados: eliminarlas no devuelve el dinero."
            )
        eliminacion.eliminar(cuenta)
    for vinculo in ProyectoFacturaVenta.objects.filter(factura_uuid=factura.uuid):
        eliminacion.aviso("Hay proyectos que pierden esta factura de venta.")
        eliminacion.eliminar(vinculo)
    for revision in FacturaRevisionManual.objects.filter(factura_id=factura.pk):
        eliminacion.eliminar(revision)
    movimientos = MovimientoInventario.objects.filter(factura_uuid=factura.uuid)
    if movimientos.update(factura_uuid=None):
        eliminacion.aviso(
            "Hay movimientos de inventario que se conservan sin la factura vinculada."
        )
    if OrdenCompra.objects.filter(factura_asociada_id=factura.pk).exists():
        eliminacion.aviso("La orden de compra vinculada se conserva, sin la factura.")
    if Proyecto.objects.filter(factura_costo_id=factura.pk).exists():
        eliminacion.aviso("Hay proyectos que quedan sin su factura de costo.")
    _devolver_a_pendientes(factura, eliminacion)


def _devolver_a_pendientes(factura, eliminacion: Eliminacion) -> None:
    """El documento hallado en el correo vuelve a la bandeja: se puede cargar otra vez (no se carga solo)."""
    from apps.facturas.models import MailIngestionCandidate as Candidato

    mismo = Q(factura_id=factura.pk)
    if factura.cufe:
        mismo |= Q(cufe=factura.cufe)
    cantidad = Candidato.objects.filter(
        mismo, status__in=(Candidato.Status.IMPORTED, Candidato.Status.ALREADY_IMPORTED)
    ).update(
        status=Candidato.Status.READY,
        factura=None,
        validation_message="La factura se eliminó: se puede volver a cargar.",
    )
    if cantidad:
        eliminacion.aviso("El documento del correo vuelve a quedar pendiente por cargar.")


def _nota_credito(nota, eliminacion: Eliminacion) -> None:
    from apps.ventas.models import CargaNotaCredito

    if nota.cude:
        eliminacion.aviso(AVISO_DIAN)
    for carga in CargaNotaCredito.objects.filter(nota_credito_id=nota.pk):
        eliminacion.eliminar(carga)
    factura_id = nota.factura_id
    if nota.anula_factura and not eliminacion.incluye("facturas.Factura", factura_id):
        eliminacion.al_terminar(
            ("anulacion", factura_id), lambda: _revivir_factura(factura_id, eliminacion)
        )


def _revivir_factura(factura_id: int, eliminacion: Eliminacion) -> None:
    """La anulacion nacio de la nota borrada: sin otra que la anule, la factura vuelve a estar vigente."""
    from apps.facturas.models import Factura, NotaCredito
    from apps.facturas.services.business_service import FacturaBusinessService

    factura = Factura.objects.filter(pk=factura_id, estado=Factura.Estado.ANULADA).first()
    if factura is None or any(n.anula_factura for n in NotaCredito.objects.filter(factura=factura)):
        return
    factura.estado = Factura.Estado.ACEPTADA
    factura.save(update_fields=["estado", "updated_at"])
    FacturaBusinessService._sincronizar_venta(factura)
    eliminacion.aviso(f"La factura {factura.numero} vuelve a quedar vigente.")


def _plantilla(plantilla, eliminacion: Eliminacion) -> None:
    if plantilla.activa:
        eliminacion.aviso(
            "Es la plantilla vigente: deje otra activa antes de cargar documentos de ese tipo."
        )


def conectar() -> None:
    antes_de_eliminar("facturas.Factura", _factura)
    antes_de_eliminar("facturas.NotaCredito", _nota_credito)
    antes_de_eliminar("facturas.PlantillaFactura", _plantilla)
