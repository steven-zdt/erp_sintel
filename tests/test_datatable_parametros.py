"""DataTableServer (compartido por 16 modulos): parametros mal formados dan 400, nunca 500, y `length` tiene tope."""

import pytest

from apps.core.datatable import MAX_LENGTH

URL = "/api/v1/dashboard/aprobaciones/dt/"


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"draw": 1, "start": -5, "length": 10},
        {"draw": 1, "start": 0, "length": "abc"},
        {"draw": "x", "start": 0, "length": 10},
        {"draw": 1, "start": "1.5", "length": 10},
        {"draw": 1, "start": [0], "length": 10},
    ],
)
def test_parametros_invalidos_dan_400(api_admin, cuerpo):
    r = api_admin.post(URL, cuerpo, format="json")
    assert r.status_code == 400


def test_cuerpo_que_no_es_un_objeto_da_400(api_admin):
    assert api_admin.post(URL, [1, 2], format="json").status_code == 400


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"draw": 3, "start": 0, "length": 10},
        {"draw": "3", "start": "0", "length": "10"},
        {
            "draw": 1,
            "start": 0,
            "search": ["a"],
            "columns": [1, "x", None],
            "order": [5, {"column": "z"}],
        },
    ],
)
def test_parametros_validos_o_ausentes_dan_200(api_admin, cuerpo):
    assert api_admin.post(URL, cuerpo, format="json").status_code == 200


def test_el_draw_se_devuelve_tal_cual(api_admin):
    r = api_admin.post(URL, {"draw": 7, "start": 0, "length": 10}, format="json")
    assert r.json()["draw"] == 7


def test_length_tiene_tope(api_admin, monkeypatch):
    """`length=-1` ("Todos") y valores enormes se recortan a MAX_LENGTH."""
    from apps.core import datatable

    vistos = []
    original = datatable.DataTableServer._parse_request

    def espiar(self, request):
        params = original(self, request)
        vistos.append(params["length"])
        return params

    monkeypatch.setattr(datatable.DataTableServer, "_parse_request", espiar)
    for length in (-1, 10**9, MAX_LENGTH + 1):
        assert (
            api_admin.post(
                URL, {"draw": 1, "start": 0, "length": length}, format="json"
            ).status_code
            == 200
        )
    assert vistos == [MAX_LENGTH] * 3
    api_admin.post(URL, {"draw": 1, "start": 0, "length": 25}, format="json")
    assert vistos[-1] == 25


def test_health_registra_el_error_de_bd(client, monkeypatch, caplog):
    from django.db import connection

    def romper(*args, **kwargs):
        raise RuntimeError("bd caida")

    monkeypatch.setattr(connection, "cursor", romper)
    r = client.get("/health/")
    assert r.status_code == 503 and r.json()["status"] == "degraded"
    assert "la base de datos no responde" in caplog.text
