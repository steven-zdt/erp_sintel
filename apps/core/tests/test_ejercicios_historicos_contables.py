"""Periodos historicos: el Libro Diario no los llama "pendientes" y el Dashboard avisa el periodo."""

from decimal import Decimal

import pytest
from django.test import override_settings

from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db


def _factura(numero, fecha):
    return Factura.objects.create(
        numero=numero,
        prefijo="LD",
        consecutivo=int("".join(c for c in numero if c.isdigit()) or 1),
        tipo="FE",
        naturaleza="COMPRA",
        estado="ACEPTADA",
        fecha_emision=fecha,
        emisor_nit="800111222",
        emisor_razon_social="Proveedor Libro SAS",
        receptor_nit="900123456",
        receptor_razon_social="Sintel Pruebas SAS",
        subtotal=Decimal("1000.00"),
        impuestos=Decimal("190.00"),
        total=Decimal("1190.00"),
        cufe=f"CUFE-{numero}-{'X' * 20}",
    )


@override_settings(EJERCICIO_FILTRAR_LISTADOS=True)
def test_libro_diario_marca_los_documentos_de_2025_como_anteriores_al_corte(api_admin):
    _factura("LD-2025", "2025-06-10T12:00:00Z")
    _factura("LD-2026", "2026-02-10T12:00:00Z")

    r = api_admin.get(
        "/api/v1/contabilidad/libro-diario/?fecha_inicio=2025-01-01&fecha_fin=2026-12-31"
    )
    assert r.status_code == 200, r.content
    estados = {d["numero"]: d["estado_contable"] for d in r.json()["documentos"]}
    assert estados.get("LD-2025") == "ANTERIOR_AL_CORTE"
    assert estados.get("LD-2026") != "ANTERIOR_AL_CORTE"
    resumen = r.json()["resumen"]
    assert resumen["anteriores_al_corte"] >= 1
    assert (
        resumen["pendientes"] + resumen["anteriores_al_corte"] + resumen["contabilizados"]
        == (resumen["total_documentos"])
    )


@override_settings(EJERCICIO_FILTRAR_LISTADOS=True)
def test_dashboard_avisa_periodo_historico(api_admin):
    for ejercicio, esperado in (("2025", True), ("2026", False), ("todos", False)):
        r = api_admin.get(f"/api/v1/dashboard/metricas/?ejercicio={ejercicio}")
        assert r.status_code == 200, r.content
        assert r.json()["periodo_historico"] is esperado, ejercicio


@override_settings(EJERCICIO_FILTRAR_LISTADOS=True)
def test_dashboard_proveedores_historico_usa_lo_facturado_y_sin_cartera(api_admin, empresa):
    _factura("DP-2025", "2025-06-10T12:00:00Z")
    _factura("DP-2026", "2026-02-10T12:00:00Z")

    p25 = api_admin.get("/api/v1/dashboard/metricas/?ejercicio=2025").json()["proveedores"]
    assert Decimal(p25["total_gastos"]) == Decimal("1190.00")
    assert Decimal(p25["cartera_pendiente"]) == Decimal("0.00")
