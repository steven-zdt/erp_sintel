"""N5 (auditoria approvals 2026-10-28): retirar o anular una orden en revision cierra su solicitud del
Centro de Aprobaciones; si se edita y se reenvia, la solicitud nueva lleva el snapshot actual."""

from datetime import date
from decimal import Decimal

import pytest

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services.business_service import ApprovalBusinessService
from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.requisiciones.services.business_service import RequisicionCompraBusinessService
from apps.compras.services.business_service import OrdenCompraBusinessService as OCS
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import Proveedor

E = SolicitudAprobacion.Estado


@pytest.fixture
def oc_pendiente(db, usuario_admin, usuario_operador):
    """Orden creada por un OPERADOR: pasa a PENDIENTE con su solicitud en el Centro."""
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    operador = PerfilCRUDService.perfil_de(usuario_operador)
    sede = Sede.objects.create(nombre="Sede N5")
    proveedor = Proveedor.objects.create(
        razon_social="Prov N5", tipo_documento="NIT", numero_documento="900111222", activo=True
    )
    plantilla = PlantillaOrdenCompra.objects.create(
        nombre="Plantilla N5",
        prefijo="N5OC",
        rango_desde=1,
        rango_hasta=1000,
        consecutivo_actual=1,
        vigente=True,
    )
    cot = Cotizacion.objects.create(numero_cotizacion="COT-N5", fecha_vencimiento=date.today())
    ok, req, _ = RequisicionCompraBusinessService.crear_requisicion(
        {
            "fecha_necesidad": date.today(),
            "tipo": "BIEN",
            "prioridad": "MEDIA",
            "justificacion": "n5",
            "observaciones": "",
            "proyecto": None,
            "responsable_aprobacion": None,
            "cotizaciones": [cot],
            **datos_numeracion_requisicion(),
        },
        [
            {
                "tipo_item": "BIEN",
                "descripcion": "Item",
                "cantidad_solicitada": "1",
                "valor_unitario_estimado": "10000",
                "porcentaje_iva": "0",
                "unidad_medida": "UND",
            }
        ],
        sede,
        admin,
    )
    assert ok, req
    RequisicionCompraBusinessService.aplicar_politica_de_aprobacion(req, admin)
    ok, orden, _ = OCS.crear_orden_compra(
        {
            "plantilla": str(plantilla.uuid),
            "proveedor": str(proveedor.uuid),
            "fecha": date.today(),
            "requisiciones": [str(req.uuid)],
        },
        [
            {
                "descripcion": "Item OC",
                "cantidad": "1",
                "valor_unitario": "10000",
                "porcentaje_iva": "0",
            }
        ],
        sede,
    )
    assert ok, orden
    orden = OCS.aplicar_politica_de_aprobacion(orden, operador)
    assert orden.estado == "PENDIENTE"
    return orden, admin, operador


def _solicitudes(orden):
    return SolicitudAprobacion.objects.filter(objeto_uuid=orden.uuid).order_by("id")


@pytest.mark.parametrize("destino", ["ANULADA", "BORRADOR"])
def test_salir_de_pendiente_cancela_la_solicitud(oc_pendiente, destino):
    orden, admin, _ = oc_pendiente
    ok, _r, code = OCS.cambiar_estado_orden_compra(str(orden.uuid), destino, usuario=admin)
    assert ok and code == 200
    sol = _solicitudes(orden).get()
    assert sol.estado == E.CANCELADA
    assert sol.historial.filter(evento="CANCELADA").count() == 1


def test_aprobar_la_orden_no_cancela_nada(oc_pendiente):
    orden, admin, _ = oc_pendiente
    sol = _solicitudes(orden).get()
    ok, _r, _c = ApprovalBusinessService.aprobar(str(sol.uuid), admin)
    assert ok
    sol.refresh_from_db()
    assert sol.estado == E.APROBADA


def test_retirar_editar_y_reenviar_deja_una_solicitud_aprobable(oc_pendiente):
    orden, admin, operador = oc_pendiente
    OCS.cambiar_estado_orden_compra(str(orden.uuid), "BORRADOR", usuario=operador)
    OrdenCompra.objects.filter(pk=orden.pk).update(total=Decimal("99999.00"))  # edicion en BORRADOR
    ok, _r, _c = OCS.cambiar_estado_orden_compra(str(orden.uuid), "PENDIENTE", usuario=operador)
    assert ok

    vieja, nueva = _solicitudes(orden)
    assert vieja.estado == E.CANCELADA and nueva.estado == E.PENDIENTE
    assert nueva.snapshot_financiero["valor"] == "99999.00"
    ok, _r, code = ApprovalBusinessService.aprobar(str(nueva.uuid), admin)
    assert ok and code == 200


def test_editar_estando_pendiente_y_reenviar_reemplaza_la_solicitud(oc_pendiente):
    """El camino sin pasar por BORRADOR: PENDIENTE -> PENDIENTE tras cambiar la orden."""
    orden, admin, operador = oc_pendiente
    OrdenCompra.objects.filter(pk=orden.pk).update(total=Decimal("77777.00"))
    ok, _r, _c = OCS.cambiar_estado_orden_compra(str(orden.uuid), "PENDIENTE", usuario=operador)
    assert ok
    vieja, nueva = _solicitudes(orden)
    assert (vieja.estado, nueva.estado) == (E.CANCELADA, E.PENDIENTE)
    ok, _r, code = ApprovalBusinessService.aprobar(str(nueva.uuid), admin)
    assert ok and code == 200


def test_devolver_desde_el_centro_no_se_cancela_dos_veces(oc_pendiente):
    orden, admin, _ = oc_pendiente
    sol = _solicitudes(orden).get()
    ok, _r, _c = ApprovalBusinessService.devolver_para_correccion(str(sol.uuid), admin, "ajustar")
    assert ok
    sol.refresh_from_db()
    assert sol.estado == E.DEVUELTA_CORRECCION
    assert sol.historial.filter(evento="CANCELADA").count() == 0
