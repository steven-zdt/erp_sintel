"""Planeacion: el proveedor sugerido se compara con el tipo del item (aviso, nunca bloqueo) y la solicitud de compra
generada conserva la categoria del recurso (decision del usuario 2026-12-06)."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.compras.models import PlantillaOrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra
from apps.empresa.models import Sede
from apps.proveedores.models import Proveedor
from apps.proyectos.models import ItemPresupuestoProyecto, Proyecto

pytestmark = pytest.mark.django_db

PRY = "/api/v1/proyectos/"


@pytest.fixture
def planeacion():
    cliente = Cliente.objects.create(
        razon_social="Cliente Sum", numero_documento="900222333", tipo_documento="NIT"
    )
    sede = Sede.objects.create(nombre="Sede Sum")
    PlantillaOrdenCompra.objects.create(
        nombre="Plantilla Req Sum",
        tipo_documento="REQUISICION",
        prefijo="RQ",
        rango_desde=1,
        rango_hasta=999,
        consecutivo_actual=1,
        vigente=True,
    )
    return Proyecto.objects.create(
        nombre="Planeacion suministro",
        fase_actual="PLANEACION",
        cliente_id=cliente.id,
        cliente_nombre=cliente.razon_social,
        fecha_inicio=dt.date.today(),
        responsable_comercial_id=1,
        alcance_vendido="Alcance",
        responsable_tecnico_id=2,
        sede=sede,
    )


def _item(proyecto, categoria):
    return ItemPresupuestoProyecto.objects.create(
        proyecto=proyecto,
        categoria=categoria,
        descripcion=f"Item {categoria}",
        cantidad=Decimal("1"),
        valor_unitario=Decimal("1000"),
        subtotal=Decimal("1000"),
    )


def _prov(nit, tipos):
    return Proveedor.objects.create(
        razon_social=f"Prov {nit}",
        numero_documento=nit,
        tipo_documento="NIT",
        tipos_suministro=tipos,
    )


def _estado(api, proyecto, item):
    base = f"{PRY}{proyecto.uuid}/abastecimiento/"
    filas = api.get(base).json()["items"]
    return next(f for f in filas if f["uuid"] == str(item.uuid))


def test_el_aviso_de_suministro_segun_el_proveedor_sugerido(api_admin, planeacion):
    item = _item(planeacion, "EQUIPOS")
    base = f"{PRY}{planeacion.uuid}/abastecimiento/"

    assert _estado(api_admin, planeacion, item)["proveedor_suministro"] is None  # sin proveedor

    for proveedor, esperado in (
        (_prov("900800001", ["EQUIPOS"]), "COINCIDE"),
        (_prov("900800002", ["MATERIALES"]), "NO_DECLARA"),
        (_prov("900800003", []), "SIN_CLASIFICAR"),
    ):
        r = api_admin.post(
            f"{base}actualizar-item/",
            {"item_uuid": str(item.uuid), "proveedor_id": proveedor.id},
            format="json",
        )
        assert r.status_code == 200, r.content  # un aviso NUNCA bloquea
        fila = _estado(api_admin, planeacion, item)
        assert fila["proveedor_suministro"] == esperado
        assert bool(fila["proveedor_suministro_aviso"]) == (esperado != "COINCIDE")


def test_la_requisicion_generada_conserva_la_categoria_del_recurso(api_admin, planeacion):
    mat = _item(planeacion, "MATERIALES")
    mo = _item(planeacion, "MANO_OBRA")

    r = api_admin.post(
        f"{PRY}{planeacion.uuid}/generar-requisiciones/",
        {"items": [str(mat.uuid), str(mo.uuid)]},
        format="json",
    )
    assert r.status_code == 201, r.content

    requisicion = RequisicionCompra.objects.get(uuid=r.json()["requisiciones"][0]["uuid"])
    por_descripcion = {i.descripcion: i for i in requisicion.items.all()}
    assert por_descripcion["Item MATERIALES"].categoria_recurso == "MATERIALES"
    assert por_descripcion["Item MATERIALES"].tipo_item == "BIEN"
    assert por_descripcion["Item MANO_OBRA"].categoria_recurso == "MANO_OBRA"
    assert por_descripcion["Item MANO_OBRA"].tipo_item == "SERVICIO"
