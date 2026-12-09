"""
Estado de compras del proyecto (plan de sinergia, bloque 1): items -> requisicion -> orden ->
recepcion, con planeado vs ordenado vs recibido y alerta de sobrecosto.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.compras.models import (
    ItemOrdenCompra,
    OrdenCompra,
    OrdenCompraRequisicion,
    PlantillaOrdenCompra,
)
from apps.compras.requisiciones.models import RequisicionCompra
from apps.empresa.models import Sede
from apps.proveedores.models import Proveedor
from apps.proyectos.models import ItemPresupuestoProyecto, Proyecto

PRY = "/api/v1/proyectos/"


@pytest.fixture
def escenario(db, api_admin):
    cliente = Cliente.objects.create(
        razon_social="Cliente Compras", numero_documento="900333444", tipo_documento="NIT"
    )
    sede = Sede.objects.create(nombre="Sede Estado Compras")
    proyecto = Proyecto.objects.create(
        nombre="Estado compras",
        fase_actual="PLANEACION",
        cliente_nombre="Cliente Compras",
        cliente_id=cliente.id,
        sede=sede,
        fecha_inicio=dt.date.today(),
        responsable_comercial_id=1,
        alcance_vendido="Alcance",
        responsable_tecnico_id=2,
    )
    PlantillaOrdenCompra.objects.create(
        nombre="Plantilla Req Estado",
        tipo_documento="REQUISICION",
        prefijo="RQE",
        rango_desde=1,
        rango_hasta=999,
        consecutivo_actual=1,
        vigente=True,
    )
    item = ItemPresupuestoProyecto.objects.create(
        proyecto=proyecto,
        categoria="MATERIALES",
        descripcion="Cable UTP",
        cantidad=Decimal("10"),
        valor_unitario=Decimal("1000"),
        subtotal=Decimal("10000"),
    )
    otro = ItemPresupuestoProyecto.objects.create(
        proyecto=proyecto,
        categoria="MATERIALES",
        descripcion="Sin pedir",
        cantidad=Decimal("1"),
        valor_unitario=Decimal("500"),
        subtotal=Decimal("500"),
    )
    return {"proyecto": proyecto, "item": item, "otro": otro, "sede": sede}


def _estado(api, proyecto):
    r = api.get(f"{PRY}{proyecto.uuid}/estado-compras/")
    assert r.status_code == 200, r.content
    return r.json()


def _orden(escenario, requisicion, estado, subtotal, total=None, **extra):
    proveedor, _ = Proveedor.objects.get_or_create(
        numero_documento="900555666",
        defaults={"razon_social": "Prov Estado", "tipo_documento": "NIT"},
    )
    orden = OrdenCompra.objects.create(
        sede=escenario["sede"],
        consecutivo=OrdenCompra.objects.count() + 1,
        proveedor=proveedor,
        proyecto=escenario["proyecto"],
        fecha=dt.date.today(),
        estado=estado,
        subtotal=subtotal,
        total=total if total is not None else subtotal,
        **extra,
    )
    OrdenCompraRequisicion.objects.create(
        orden_compra=orden, requisicion=requisicion, monto_asignado=orden.total
    )
    return orden


@pytest.mark.django_db
def test_item_sin_requisicion_queda_sin_solicitar(api_admin, escenario):
    datos = _estado(api_admin, escenario["proyecto"])
    assert datos["requisiciones"] == []
    assert datos["totales"]["items_sin_solicitar"] == 2


@pytest.mark.django_db
def test_semaforo_avanza_de_requisicion_a_recibido(api_admin, escenario):
    proyecto, item = escenario["proyecto"], escenario["item"]
    r = api_admin.post(
        f"{PRY}{proyecto.uuid}/generar-requisiciones/", {"items": [str(item.uuid)]}, format="json"
    )
    assert r.status_code == 201, r.content
    requisicion = RequisicionCompra.objects.get(uuid=r.json()["requisiciones"][0]["uuid"])

    datos = _estado(api_admin, proyecto)
    fila = datos["requisiciones"][0]
    assert fila["estado"] == "REQUISICION_ENVIADA"
    assert datos["totales"]["items_sin_solicitar"] == 1

    orden = _orden(escenario, requisicion, "PENDIENTE", Decimal("9000"))
    assert _estado(api_admin, proyecto)["requisiciones"][0]["estado"] == "ORDEN_EN_TRAMITE"

    OrdenCompra.objects.filter(pk=orden.pk).update(estado="APROBADA")
    fila = _estado(api_admin, proyecto)["requisiciones"][0]
    assert fila["estado"] == "ORDEN_APROBADA"
    assert fila["valor_ordenado"] == "9000.00" and fila["valor_ordenado_neto"] == "9000.00"
    assert fila["alerta_sobrecosto"] is False

    ItemOrdenCompra.objects.create(
        orden_compra=orden,
        descripcion="Cable UTP",
        cantidad=Decimal("10"),
        valor_unitario=Decimal("900"),
        cantidad_recibida=Decimal("4"),
        subtotal=Decimal("9000"),
        total=Decimal("9000"),
    )
    OrdenCompra.objects.filter(pk=orden.pk).update(estado="PARCIAL")
    fila = _estado(api_admin, proyecto)["requisiciones"][0]
    assert fila["estado"] == "RECIBIDO_PARCIAL"
    assert fila["valor_recibido"] == "3600.00"

    OrdenCompra.objects.filter(pk=orden.pk).update(estado="RECIBIDA")
    assert _estado(api_admin, proyecto)["requisiciones"][0]["estado"] == "RECIBIDO"


@pytest.mark.django_db
def test_alerta_de_sobrecosto_con_neto_sobre_lo_planeado(api_admin, escenario):
    proyecto, item = escenario["proyecto"], escenario["item"]
    r = api_admin.post(
        f"{PRY}{proyecto.uuid}/generar-requisiciones/", {"items": [str(item.uuid)]}, format="json"
    )
    requisicion = RequisicionCompra.objects.get(uuid=r.json()["requisiciones"][0]["uuid"])
    # Con IVA el total supera lo planeado, pero el NETO no: no es sobrecosto.
    _orden(escenario, requisicion, "APROBADA", Decimal("10000"), total=Decimal("11900"))
    fila = _estado(api_admin, proyecto)["requisiciones"][0]
    assert fila["alerta_sobrecosto"] is False

    _orden(escenario, requisicion, "APROBADA", Decimal("2000"))
    datos = _estado(api_admin, proyecto)
    fila = datos["requisiciones"][0]
    assert fila["alerta_sobrecosto"] is True and fila["sobrecosto"] == "2000.00"
    assert any("supera" in a for a in datos["alertas"])


@pytest.mark.django_db
def test_orden_compartida_no_atribuye_recibido(api_admin, escenario):
    proyecto, item, otro = escenario["proyecto"], escenario["item"], escenario["otro"]
    # Proveedores sugeridos distintos => una solicitud de compra por proveedor.
    ItemPresupuestoProyecto.objects.filter(pk=item.pk).update(proveedor_asignado_id=1)
    ItemPresupuestoProyecto.objects.filter(pk=otro.pk).update(proveedor_asignado_id=2)
    ids = [str(item.uuid), str(otro.uuid)]
    r = api_admin.post(
        f"{PRY}{proyecto.uuid}/generar-requisiciones/", {"items": ids}, format="json"
    )
    assert r.status_code == 201, r.content
    assert len(r.json()["requisiciones"]) == 2
    primera = RequisicionCompra.objects.get(uuid=r.json()["requisiciones"][0]["uuid"])
    segunda = RequisicionCompra.objects.get(uuid=r.json()["requisiciones"][1]["uuid"])
    orden = _orden(escenario, primera, "APROBADA", Decimal("5000"))
    OrdenCompraRequisicion.objects.create(
        orden_compra=orden, requisicion=segunda, monto_asignado=Decimal("1")
    )
    for fila in _estado(api_admin, proyecto)["requisiciones"]:
        assert fila["oc_compartida"] is True
        assert fila["valor_recibido"] is None and fila["valor_ordenado_neto"] is None
        assert fila["alerta_sobrecosto"] is False
