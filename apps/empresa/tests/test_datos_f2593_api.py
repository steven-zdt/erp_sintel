"""API de los datos del contador para el F-2593 (plan DIAN 5.2, 2026-11-20)."""

from decimal import Decimal

import pytest

from apps.empresa.models import DatoContadorF2593

URL = "/api/v1/empresas/datos-f2593/"


@pytest.mark.django_db
def test_admin_registra_y_corrige_y_el_borrador_los_usa(api_admin, empresa):
    r = api_admin.post(
        URL,
        {
            "anio": 2026,
            "periodo": 3,
            "aportes_pension": "1260654",
            "tarifas_ica": {"25175": "7", "25754": 9.66},
            "fuente": "PILA y MUISCA",
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    d = DatoContadorF2593.objects.get(anio=2026, periodo=3)
    assert d.aportes_pension == Decimal("1260654") and d.tarifas_ica == {
        "25175": "7",
        "25754": "9.66",
    }
    # mismo bimestre otra vez -> 4xx (se corrige con PATCH)
    assert (
        400
        <= api_admin.post(
            URL, {"anio": 2026, "periodo": 3, "fuente": "x"}, format="json"
        ).status_code
        < 500
    )
    r = api_admin.patch(f"{URL}{d.uuid}/", {"tarifas_ica": {"25175": "8"}}, format="json")
    assert r.status_code == 200, r.content
    d.refresh_from_db()
    assert d.tarifas_ica == {"25175": "8"}


@pytest.mark.django_db
def test_validaciones_y_roles(api_admin, api_operador, api_visor, empresa):
    base = {"anio": 2026, "periodo": 2, "fuente": "PILA"}
    assert (
        400
        <= api_admin.post(URL, {**base, "tarifas_ica": {"Chia": "7"}}, format="json").status_code
        < 500
    )
    assert 400 <= api_admin.post(URL, {**base, "periodo": 7}, format="json").status_code < 500
    assert api_operador.post(URL, base, format="json").status_code == 403
    assert api_operador.get(URL).status_code == 200
    assert api_visor.get(URL).status_code == 403
