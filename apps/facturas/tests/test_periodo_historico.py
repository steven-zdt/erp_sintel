"""Periodos historicos (SOLO_CONSULTA): el pago de sus documentos "no se gestiona" y solo un ADMIN los modifica."""

from decimal import Decimal

import pytest
from django.test import override_settings

from apps.core import ejercicios
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db


def _factura(numero, fecha, naturaleza="COMPRA", estado="ACEPTADA"):
    return Factura.objects.create(
        numero=numero,
        prefijo="H",
        consecutivo=int("".join(c for c in numero if c.isdigit()) or 1),
        tipo="FE",
        naturaleza=naturaleza,
        estado=estado,
        fecha_emision=fecha,
        emisor_nit="800111222",
        emisor_razon_social="Proveedor Historico SAS",
        receptor_nit="900123456",
        receptor_razon_social="Sintel Pruebas SAS",
        subtotal=Decimal("1000.00"),
        impuestos=Decimal("190.00"),
        total=Decimal("1190.00"),
        cufe=f"CUFE-{numero}-{'X' * 20}",
    )


def test_pago_no_gestionado_solo_en_ejercicios_que_no_operan():
    import datetime

    assert ejercicios.pago_no_gestionado(datetime.date(2025, 6, 1)) is True
    assert ejercicios.pago_no_gestionado(datetime.date(2026, 6, 1)) is False
    assert ejercicios.pago_no_gestionado(None) is False


@override_settings(EJERCICIO_FILTRAR_LISTADOS=True)
def test_listados_de_2025_marcan_pago_no_gestionado(api_admin):
    _factura("H-2025", "2025-06-10T12:00:00Z")
    _factura("H-2026", "2026-02-10T12:00:00Z")

    r = api_admin.get("/api/v1/facturas/?ejercicio=todos")
    filas = {f["numero"]: f for f in r.json()["results"]}
    assert filas["H-2025"]["pago_no_gestionado"] is True
    assert filas["H-2026"]["pago_no_gestionado"] is False

    cxp = api_admin.get("/api/v1/proveedores/cuentas-pagar/?ejercicio=2025").json()
    fila = next(f for f in cxp["results"] if f["numero_factura"] == "H-2025")
    assert fila["pago_no_gestionado"] is True and fila["estado_pago_display"] == "No gestionado"


@override_settings(EJERCICIO_FILTRAR_LISTADOS=True)
def test_resumenes_avisan_periodo_historico(api_admin):
    for url in (
        "/api/v1/facturas/summary/",
        "/api/v1/clientes/cartera/kpis/",
        "/api/v1/proveedores/cuentas-pagar/dashboard-kpis/",
    ):
        assert api_admin.get(f"{url}?ejercicio=2025").json()["pagos_no_gestionados"] is True
        assert api_admin.get(f"{url}?ejercicio=2026").json()["pagos_no_gestionados"] is False
        assert api_admin.get(f"{url}?ejercicio=todos").json()["pagos_no_gestionados"] is False


def test_modificar_documentos_sigue_siendo_solo_de_admin(api_admin, api_operador):
    """Facturas ya es IsAdminOrReadOnly: en un periodo historico solo un ADMIN modifica el documento."""
    historica = _factura("H-2025-B", "2025-03-10T12:00:00Z")
    url = f"/api/v1/facturas/{historica.uuid}/"
    assert api_operador.patch(url, {"estado_pago": "PAGADA"}, format="json").status_code == 403
    assert api_operador.delete(url).status_code == 403
    assert api_admin.patch(url, {"estado_pago": "PAGADA"}, format="json").status_code != 403
