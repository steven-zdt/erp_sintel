"""
Balance real del proyecto (plan de sinergia, bloque 2): costo neto desde el contrato fiscal de las
facturas de compra (IVA y retenciones aparte), utilidad real, y cartera del cliente.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cartera, Cliente
from apps.compras.models import OrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra, RequisicionFactura
from apps.empresa.models import Sede
from apps.facturas.models import Factura
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor
from apps.proyectos.models import ItemPresupuestoProyecto, Proyecto, ProyectoFacturaVenta

PRY = "/api/v1/proyectos/"


def _factura(
    numero, naturaleza, estado="ACEPTADA", tipo="FE", subtotal="0", impuestos="0", total="0"
):
    return Factura.objects.create(
        numero=numero,
        consecutivo=1,
        tipo=tipo,
        estado=estado,
        naturaleza=naturaleza,
        fecha_emision=dt.date(2026, 6, 1),
        emisor_nit="900111000",
        emisor_razon_social="Emisor",
        receptor_nit="900123456",
        receptor_razon_social="Cliente Balance",
        subtotal=Decimal(subtotal),
        impuestos=Decimal(impuestos),
        total=Decimal(total),
    )


@pytest.fixture
def proyecto(db):
    p = Proyecto.objects.create(
        nombre="Balance real",
        fase_actual="EJECUCION",
        cliente_nombre="Cliente Balance",
        fecha_inicio=dt.date.today(),
        costo_planeado_total=Decimal("6000"),
    )
    ItemPresupuestoProyecto.objects.create(
        proyecto=p,
        categoria="MATERIALES",
        descripcion="Equipos",
        cantidad=Decimal("1"),
        valor_unitario=Decimal("10000"),
        subtotal=Decimal("10000"),
    )
    return p


def _orden(proyecto, factura=None, estado="APROBADA", subtotal="5000"):
    proveedor, _ = Proveedor.objects.get_or_create(
        numero_documento="900777888", defaults={"razon_social": "Prov", "tipo_documento": "NIT"}
    )
    sede, _ = Sede.objects.get_or_create(nombre="Sede Balance")
    return OrdenCompra.objects.create(
        sede=sede,
        consecutivo=OrdenCompra.objects.count() + 1,
        proveedor=proveedor,
        proyecto=proyecto,
        fecha=dt.date.today(),
        estado=estado,
        subtotal=Decimal(subtotal),
        total=Decimal(subtotal) * Decimal("1.19"),
        factura_asociada=factura,
    )


def _balance(api, proyecto):
    r = api.get(f"{PRY}{proyecto.uuid}/cierre/")
    assert r.status_code == 200, r.content
    return r.json()["balance_real"]


@pytest.mark.django_db
def test_costo_es_el_subtotal_y_el_iva_va_aparte(api_admin, proyecto):
    compra = _factura("FC-1", "COMPRA", subtotal="5000", impuestos="950", total="5950")
    _orden(proyecto, factura=compra)
    b = _balance(api_admin, proyecto)
    assert b["columnas"]["ejecutado"]["compras_neto"] == "5000.00"
    assert b["columnas"]["ejecutado"]["total"] == "5000.00"
    assert b["columnas"]["comprometido"]["ordenes_neto"] == "5000.00"
    assert b["columnas"]["vendido"]["cotizado"] == "10000.00"
    assert b["columnas"]["planeado"] == "6000.00"
    assert b["utilidad"]["bruta_real"] == "5000.00"  # 10000 cotizado - 5000 de costo
    assert b["utilidad"]["bruta_real_pct"] == "50.00"
    assert b["utilidad"]["planeada"] == "4000.00"
    assert b["utilidad"]["desviacion_vs_planeada"] == "1000.00"
    # Contrato fiscal: sin IVA discriminado no se infiere de total - subtotal.
    assert [f["numero"] for f in b["compras"]["sin_iva_discriminado"]] == ["FC-1"]
    assert b["impuestos"]["iva_compras"] == "0.00"


@pytest.mark.django_db
def test_factura_por_orden_y_requisicion_cuenta_una_vez_y_anulada_se_excluye(
    api_admin, usuario_admin, proyecto
):
    compra = _factura("FC-2", "COMPRA", subtotal="3000", total="3000")
    anulada = _factura("FC-3", "COMPRA", estado="ANULADA", subtotal="9000", total="9000")
    _orden(proyecto, factura=compra)
    _orden(proyecto, factura=anulada)
    sede = Sede.objects.get(nombre="Sede Balance")
    solicitante, _ = Perfil.objects.get_or_create(
        user=usuario_admin, defaults={"cargo": "Comprador"}
    )
    req = RequisicionCompra.objects.create(
        sede=sede,
        consecutivo=1,
        solicitante=solicitante,
        proyecto=proyecto,
        justificacion="x",
        fecha_necesidad=dt.date.today(),
    )
    RequisicionFactura.objects.create(requisicion=req, factura=compra)
    b = _balance(api_admin, proyecto)
    assert b["columnas"]["ejecutado"]["compras_neto"] == "3000.00"
    assert [f["numero"] for f in b["compras"]["excluidas"]] == ["FC-3"]
    assert any("no se cuentan" in a for a in b["advertencias"])


@pytest.mark.django_db
def test_cartera_y_facturacion_pendiente(api_admin, proyecto):
    cliente = Cliente.objects.create(
        razon_social="Cliente Balance", numero_documento="900123456", tipo_documento="NIT"
    )
    venta = _factura("FV-1", "VENTA", subtotal="4000", impuestos="760", total="4760")
    ProyectoFacturaVenta.objects.create(
        proyecto=proyecto, factura_uuid=venta.uuid, factura_numero="FV-1"
    )
    Cartera.objects.create(
        cliente=cliente,
        numero_factura="FV-1",
        factura_uuid=venta.uuid,
        valor_total=Decimal("4760"),
        valor_pagado=Decimal("1000"),
        fecha_emision=dt.date(2020, 1, 1),
        fecha_vencimiento=dt.date(2020, 2, 1),
    )
    b = _balance(api_admin, proyecto)
    assert b["columnas"]["vendido"]["facturado"] == "4000.00"
    assert b["columnas"]["vendido"]["base_utilidad"] == "FACTURADO"
    assert b["cartera"]["facturado"] == "4760.00" and b["cartera"]["recaudado"] == "1000.00"
    assert b["cartera"]["saldo"] == "3760.00" and b["cartera"]["vencido"] == "3760.00"
    texto = " ".join(b["advertencias"])
    assert "Falta facturar $ 6.000,00" in texto and "Saldo vencido" in texto


@pytest.mark.django_db
def test_venta_sin_cartera_no_asume_recaudo(api_admin, proyecto):
    venta = _factura("FV-2", "VENTA", subtotal="4000", total="4000")
    ProyectoFacturaVenta.objects.create(
        proyecto=proyecto, factura_uuid=venta.uuid, factura_numero="FV-2"
    )
    b = _balance(api_admin, proyecto)
    assert [f["numero"] for f in b["cartera"]["sin_cartera"]] == ["FV-2"]
    assert any("recaudo no es verificable" in a for a in b["advertencias"])


@pytest.mark.django_db
def test_municipio_se_sugiere_desde_la_sede_y_no_se_escribe_solo(api_admin, proyecto):
    sede = Sede.objects.create(nombre="Sede Chia Proy", codigo_municipio="25175", municipio="Chia")
    Proyecto.objects.filter(pk=proyecto.pk).update(sede=sede)
    venta = _factura("FV-3", "VENTA", subtotal="4000", total="4000")
    ProyectoFacturaVenta.objects.create(
        proyecto=proyecto, factura_uuid=venta.uuid, factura_numero="FV-3"
    )
    r = api_admin.get(f"{PRY}{proyecto.uuid}/cierre/")
    fv = r.json()["inicio"]["facturas_venta"]
    assert fv["municipio_sugerido"] == {
        "codigo": "25175",
        "nombre": "Chia",
        "sede": "Sede Chia Proy",
    }
    assert fv["facturas"][0]["municipio_prestacion"] == ""
    assert any("sin municipio" in a for a in r.json()["balance_real"]["advertencias"])
    venta.refresh_from_db()
    assert venta.municipio_prestacion == ""  # nunca se propaga solo

    # Confirmado por una persona (PATCH validado contra Sedes) desaparece la advertencia.
    r = api_admin.patch(
        f"/api/v1/facturas/{venta.uuid}/", {"municipio_prestacion": "25175"}, format="json"
    )
    assert r.status_code == 200, r.content
    r = api_admin.get(f"{PRY}{proyecto.uuid}/cierre/")
    assert not any("sin municipio" in a for a in r.json()["balance_real"]["advertencias"])
