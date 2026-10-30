"""
Reporte de retenciones para el F-350 (`reporte-retenciones`): solo asientos APROBADO del rango, sin reversadas,
agrupado por tarifa y cuadrado contra las cuentas 2365/2367/2368 del PUC.
"""

from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable, Retencion

URL = "/api/v1/contabilidad/asientos-contables/reporte-retenciones/"


def _asiento(numero, fecha, estado="APROBADO"):
    return AsientoContable.objects.create(
        numero=numero, fecha=fecha, descripcion=numero, estado=estado
    )


def _retencion(
    asiento, tipo, porcentaje, base, monto, *, naturaleza="COMPRA", reversada=False, n=1
):
    return Retencion.objects.create(
        tipo=tipo,
        porcentaje=Decimal(porcentaje),
        base=Decimal(base),
        monto=Decimal(monto),
        documento_origen_app="gastos",
        documento_origen_modelo="DocumentoSoporte",
        documento_origen_id=n,
        asiento_contable=asiento,
        naturaleza=naturaleza,
        reversada=reversada,
    )


def _mov(asiento, cuenta, debe="0", haber="0"):
    return MovimientoContable.objects.create(
        asiento=asiento,
        cuenta_codigo=cuenta,
        debe=Decimal(debe),
        haber=Decimal(haber),
        descripcion=cuenta,
        orden=1,
    )


@pytest.mark.django_db
class TestReporteRetenciones:
    def test_agrupa_por_tarifa_y_cuadra_con_el_puc(self, api_admin):
        a1 = _asiento("AS-R1", "2026-09-10")
        _retencion(a1, "RETEFUENTE", "11.00", "1000000", "110000", n=1)
        _retencion(a1, "RETEFUENTE", "4.00", "500000", "20000", n=2)
        _retencion(a1, "RETEIVA", "15.00", "190000", "28500", n=3)
        _mov(a1, "236510", haber="110000")
        _mov(a1, "236515", haber="20000")
        _mov(a1, "236799", haber="28500")

        resp = api_admin.get(URL, {"periodo": "2026-09"})

        assert resp.status_code == 200, resp.content
        body = resp.json()
        rtf = body["practicadas"]["RETEFUENTE"]
        assert rtf["monto"] == "130000.00"
        assert rtf["base"] == "1500000.00"
        assert [t["porcentaje"] for t in rtf["por_tarifa"]] == ["4.000", "11.000"]
        assert body["practicadas"]["RETEIVA"]["monto"] == "28500.00"
        cuadre = {c["tipo"]: c for c in body["cuadre"]}
        assert cuadre["RETEFUENTE"]["cuenta"] == "2365"
        assert cuadre["RETEFUENTE"]["diferencia"] == "0.00"
        assert cuadre["RETEIVA"]["diferencia"] == "0.00"

    def test_diferencia_si_la_cuenta_trae_mas_que_las_retenciones(self, api_admin):
        a1 = _asiento("AS-R2", "2026-09-10")
        _retencion(a1, "RETEFUENTE", "11.00", "1000000", "110000")
        _mov(a1, "236510", haber="110000")
        _mov(a1, "236505", haber="40000")  # retencion de salarios: no pasa por Retencion

        body = api_admin.get(URL, {"periodo": "2026-09"}).json()

        cuadre = {c["tipo"]: c for c in body["cuadre"]}
        assert cuadre["RETEFUENTE"]["diferencia"] == "40000.00"

    def test_ignora_borradores_reversadas_otros_periodos_y_sufridas(self, api_admin):
        borrador = _asiento("AS-R3", "2026-09-05", estado="BORRADOR")
        _retencion(borrador, "RETEFUENTE", "11.00", "100", "11", n=1)
        ok = _asiento("AS-R4", "2026-09-06")
        _retencion(ok, "RETEFUENTE", "11.00", "100", "11", reversada=True, n=2)
        _retencion(ok, "RETEFUENTE", "3.50", "1000", "35", naturaleza="VENTA", n=3)
        otro_mes = _asiento("AS-R5", "2026-10-01")
        _retencion(otro_mes, "RETEFUENTE", "11.00", "100", "11", n=4)

        body = api_admin.get(URL, {"periodo": "2026-09"}).json()

        assert body["practicadas"]["RETEFUENTE"]["monto"] == "0.00"
        assert body["sufridas"]["RETEFUENTE"]["monto"] == "35.00"
        assert body["sufridas"]["RETEFUENTE"]["por_tarifa"][0]["porcentaje"] == "3.500"

    def test_periodo_invalido_es_400_y_sin_login_no_entra(self, api_admin, client):
        assert api_admin.get(URL, {"periodo": "2026-13"}).status_code == 400
        assert client.get(URL, {"periodo": "2026-09"}).status_code in (401, 403)
