"""Tarjetas del directorio de Proveedores: conteos por estado y deuda con proveedores."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.selectors import ProveedorSelector

pytestmark = pytest.mark.django_db

HOY = dt.date.today()
KPIS = "/api/v1/proveedores/render-kpis/"


def _proveedor(doc, nombre, **extra):
    datos = {
        "tipo_persona": "JURIDICA",
        "tipo_documento": "NIT",
        "numero_documento": doc,
        "razon_social": nombre,
        "regimen_tributario": "ORDINARIO",
    }
    datos.update(extra)
    return Proveedor.objects.create(**datos)


def _cuenta(proveedor, numero, total, pagado, dias_al_vencimiento):
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=numero,
        fecha_emision=HOY - dt.timedelta(days=60),
        fecha_vencimiento=HOY + dt.timedelta(days=dias_al_vencimiento),
        valor_total=Decimal(total),
        valor_pagado=Decimal(pagado),
    )


def test_get_kpis_cuenta_por_estado_y_retenedores():
    _proveedor("820000001", "Activo Retenedor", es_retenedor=True)
    _proveedor("820000002", "Activo Normal")
    _proveedor("820000003", "Inactivo", activo=False)

    assert ProveedorSelector.get_kpis() == {
        "total": 3,
        "activos": 2,
        "inactivos": 1,
        "retenedores": 1,
    }


def test_render_kpis_no_muestra_saldos(api_admin):
    proveedor = _proveedor("820000010", "Proveedor con Deuda")
    _cuenta(proveedor, "FC-1", "1000000", "0", -10)  # vencida
    _cuenta(proveedor, "FC-2", "500000", "200000", 15)  # parcial, vigente
    _cuenta(proveedor, "FC-3", "900000", "900000", -40)  # pagada: no cuenta

    resp = api_admin.get(KPIS)

    assert resp.status_code == 200
    html = resp.content.decode()
    # Los saldos viven en Cuentas por pagar (decision del usuario 2026-11-23).
    assert "1.300.000" not in html and "Por pagar" not in html
    assert 'data-filtro-prov="ACTIVO"' in html
    assert 'data-filtro-prov="RETENEDOR"' in html
    assert 'data-filtro-prov="INACTIVO"' in html


def test_render_kpis_sin_deuda_tampoco_muestra_saldos(api_admin):
    _proveedor("820000020", "Proveedor Sin Deuda")

    html = api_admin.get(KPIS).content.decode()

    assert "No debes nada" not in html
    assert "vencido" not in html


def test_render_kpis_lo_ve_tambien_un_visor(api_visor):
    resp = api_visor.get(KPIS)

    assert resp.status_code == 200
