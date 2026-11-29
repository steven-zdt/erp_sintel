"""Libro auxiliar: cada movimiento aprobado de unas cuentas, con saldo corrido y el asiento del que sale."""

import itertools
from datetime import date
from decimal import Decimal as D

import pytest

from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services.conciliaciones_service import conciliaciones
from apps.contabilidad.services.selectors import libro_auxiliar_selector

pytestmark = pytest.mark.django_db
URL = "/api/v1/contabilidad/asientos-contables/reporte-libro-auxiliar/"
_contador = itertools.count(1)


def _asiento(fecha, lineas, estado="APROBADO", **campos):
    asiento = AsientoContable.objects.create(
        numero=f"AUX-{next(_contador)}",
        fecha=fecha,
        descripcion="auxiliar",
        estado=estado,
        **campos,
    )
    for cuenta, debe, haber, nit in lineas:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber), tercero_nit=nit
        )
    return asiento


def _cartera():
    _asiento(date(2025, 12, 31), [("130505", 100, 0, "900123456-7"), ("310505", 0, 100, None)])
    venta = _asiento(
        date(2026, 2, 10),
        [("130505", 500, 0, "900.123.456"), ("413595", 0, 500, "900123456")],
        documento_origen_numero="FV-1",
    )
    _asiento(date(2026, 2, 20), [("111005", 200, 0, None), ("130505", 0, 200, "900123456")])
    _asiento(date(2026, 2, 25), [("130505", 40, 0, ""), ("413595", 0, 40, None)])
    _asiento(date(2026, 3, 1), [("130505", 900, 0, "811000111"), ("413595", 0, 900, None)])
    _asiento(date(2026, 2, 11), [("130505", 7, 0, "900123456")], estado="BORRADOR")
    _asiento(date(2026, 4, 1), [("130505", 3, 0, "900123456")])
    return venta


def test_saldo_anterior_corrido_y_final_por_tercero():
    venta = _cartera()
    libro = libro_auxiliar_selector(["1305"], date(2026, 1, 1), date(2026, 3, 31), "900123456")

    assert libro["naturaleza"] == "DEBITO"
    assert libro["saldo_anterior"] == D("100")
    assert [m["saldo"] for m in libro["movimientos"]] == [D("600"), D("400")]
    assert (libro["total_debe"], libro["total_haber"]) == (D("500"), D("200"))
    assert libro["saldo_final"] == D("400")
    primero = libro["movimientos"][0]
    assert primero["asiento_uuid"] == str(venta.uuid) and primero["documento"] == "FV-1"


def test_sin_tercero_y_todos_los_terceros():
    _cartera()
    rango = (date(2026, 1, 1), date(2026, 3, 31))
    assert libro_auxiliar_selector(["1305"], *rango, "-")["saldo_final"] == D("40")
    assert libro_auxiliar_selector(["1305"], *rango)["saldo_final"] == D("1340")


def test_las_cuentas_credito_suman_por_el_haber_y_varias_cuentas():
    _asiento(
        date(2026, 1, 5),
        [("519595", 90, 0, None), ("220505", 0, 60, "1"), ("233595", 0, 30, "2")],
    )
    libro = libro_auxiliar_selector(["22", "2335"], date(2026, 1, 1), date(2026, 1, 31))
    assert libro["naturaleza"] == "CREDITO"
    assert [m["cuenta"] for m in libro["movimientos"]] == ["220505", "233595"]
    assert libro["saldo_final"] == D("90")
    assert str(libro["saldo_anterior"]) == "0.00"  # no "-0.00"


def test_la_depreciacion_acumulada_es_de_naturaleza_credito():
    _asiento(date(2026, 1, 31), [("516005", 25, 0, None), ("159215", 0, 25, None)])
    libro = libro_auxiliar_selector(["1592"], date(2026, 1, 1), date(2026, 1, 31))
    assert (libro["naturaleza"], libro["saldo_final"]) == ("CREDITO", D("25"))


@pytest.mark.parametrize("corte", [date(2025, 12, 31), date(2026, 3, 31)])
def test_cada_conciliacion_cuadra_con_su_auxiliar(corte):
    _cartera()
    _asiento(
        date(2025, 12, 31),
        [("152805", 1000, 0, None), ("159215", 0, 300, None), ("220505", 0, 700, "1")],
    )
    for partida in conciliaciones(corte)["partidas"]:
        cuentas = [c.strip() for c in partida["cuentas"].split(",")]
        libro = libro_auxiliar_selector(cuentas, date(2025, 12, 31), corte)
        assert libro["saldo_final"] == partida["libro"], partida["clave"]


def test_api_la_consulta_cualquier_rol_y_devuelve_importes_exactos(api_visor):
    _cartera()
    r = api_visor.get(
        URL,
        {
            "cuentas": "1305",
            "tercero": "900123456",
            "fecha_inicio": "2026-01-01",
            "fecha_fin": "2026-03-31",
        },
    )
    assert r.status_code == 200, r.content
    assert r.data["saldo_final"] == "400.00" and len(r.data["movimientos"]) == 2


@pytest.mark.parametrize(
    "parametros",
    [
        {},
        {"cuentas": "13a5"},
        {"cuentas": "1305", "tercero": "' or 1=1"},
        {"cuentas": "1305", "fecha_inicio": "2026-03-01", "fecha_fin": "2026-01-01"},
    ],
)
def test_api_rechaza_filtros_invalidos(api_admin, parametros):
    rango = {"fecha_inicio": "2026-01-01", "fecha_fin": "2026-03-31"}
    r = api_admin.get(URL, rango | parametros)
    assert r.status_code in (400, 422), r.content


def test_api_exige_sesion(client):
    assert client.get(URL, {"cuentas": "1305"}).status_code in (401, 403)
