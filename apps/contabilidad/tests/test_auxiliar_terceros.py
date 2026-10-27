"""
Auxiliar por tercero para la informacion exogena (`reporte-auxiliar-terceros`): solo asientos APROBADO,
flujos del rango, saldos acumulados a la fecha final y movimientos sin NIT aparte.
"""

from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable

URL = "/api/v1/contabilidad/asientos-contables/reporte-auxiliar-terceros/"


def _asiento(numero, fecha, estado="APROBADO"):
    return AsientoContable.objects.create(
        numero=numero, fecha=fecha, descripcion=numero, estado=estado
    )


def _mov(asiento, cuenta, debe="0", haber="0", nit="900111222", razon="PROVEEDOR UNO"):
    return MovimientoContable.objects.create(
        asiento=asiento,
        cuenta_codigo=cuenta,
        debe=Decimal(debe),
        haber=Decimal(haber),
        descripcion=cuenta,
        orden=1,
        tercero_nit=nit,
        tercero_razon_social=razon if nit else None,
    )


def _por_nit(body):
    return {t["nit"]: t for t in body["terceros"]}


@pytest.mark.django_db
class TestAuxiliarTerceros:
    def test_agrupa_por_tercero_en_el_anio(self, api_admin):
        compra = _asiento("AX-1", "2026-03-10")
        _mov(compra, "519595", debe="1000000")
        _mov(compra, "236540", haber="35000")
        _mov(compra, "220505", haber="965000")
        venta = _asiento("AX-2", "2026-04-05")
        _mov(venta, "130505", debe="2000000", nit="800333444", razon="CLIENTE UNO")
        _mov(venta, "413595", haber="2000000", nit="800333444", razon="CLIENTE UNO")
        _mov(venta, "135515", debe="70000", nit="800333444", razon="CLIENTE UNO")
        _mov(venta, "130505", haber="70000", nit="800333444", razon="CLIENTE UNO")

        body = api_admin.get(URL, {"anio": "2026"}).json()

        t = _por_nit(body)
        prov = t["900111222"]
        assert prov["costos_gastos"] == "1000000.00"
        assert prov["retenciones_practicadas"] == "35000.00"
        assert prov["saldo_cxp"] == "965000.00"
        assert prov["razon_social"] == "PROVEEDOR UNO"
        cli = t["800333444"]
        assert cli["ingresos"] == "2000000.00"
        assert cli["retenciones_sufridas"] == "70000.00"
        # 1355 no cuenta como cartera: 2.000.000 - 70.000 en la 13xxxx
        assert cli["saldo_cxc"] == "1930000.00"
        assert body["totales"]["ingresos"] == "2000000.00"
        assert body["sin_tercero"]["ingresos"] == "0.00"

    def test_ignora_borradores_y_otros_anios_pero_el_saldo_es_acumulado(self, api_admin):
        _mov(_asiento("AX-3", "2026-02-01", estado="BORRADOR"), "519595", debe="500")
        _mov(_asiento("AX-4", "2025-11-01"), "519595", debe="700")
        _mov(_asiento("AX-5", "2025-11-01"), "220505", haber="900")

        body = api_admin.get(URL, {"anio": "2026"}).json()

        prov = _por_nit(body)["900111222"]
        assert prov["costos_gastos"] == "0.00"  # el gasto de 2025 y el borrador no son de 2026
        assert prov["saldo_cxp"] == "900.00"  # pero lo adeudado al 31-dic-2026 incluye 2025

    def test_movimientos_sin_nit_van_aparte(self, api_admin):
        a = _asiento("AX-6", "2026-05-02")
        _mov(a, "519595", debe="300", nit=None)
        _mov(a, "413595", haber="900", nit="")

        body = api_admin.get(URL, {"anio": "2026"}).json()

        assert body["terceros"] == []
        assert body["sin_tercero"]["costos_gastos"] == "300.00"
        assert body["sin_tercero"]["ingresos"] == "900.00"

    def test_rango_por_fechas_y_validaciones(self, api_admin, client):
        a = _asiento("AX-7", "2026-06-15")
        _mov(a, "519595", debe="100")

        ok = api_admin.get(URL, {"fecha_inicio": "2026-06-01", "fecha_fin": "2026-06-30"})
        assert ok.status_code == 200
        assert ok.json()["terceros"][0]["costos_gastos"] == "100.00"
        assert api_admin.get(URL, {"anio": "26"}).status_code == 400
        assert api_admin.get(URL).status_code == 400
        assert client.get(URL, {"anio": "2026"}).status_code in (401, 403)
