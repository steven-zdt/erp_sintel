"""Lote 5, B-06: borrar un extracto con conciliaciones/aplicaciones exige forzar=true."""

import pytest

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria

EXT = "/api/v1/bancos/extractos/"


@pytest.fixture
def extracto(db):
    cuenta = CuentaBancaria.objects.create(nombre="C", banco="B", tipo="AHORROS", numero="L5-1")
    return ExtractoBancario.objects.create(cuenta=cuenta, mes=1, anio=2026)


def _tx(extracto, conciliado):
    return TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha="2026-01-05",
        descripcion="x",
        valor=100,
        saldo=100,
        conciliado=conciliado,
    )


@pytest.mark.django_db
def test_extracto_sin_conciliaciones_se_borra_normal(api_admin, extracto):
    _tx(extracto, False)
    assert api_admin.delete(f"{EXT}{extracto.uuid}/").status_code == 204


@pytest.mark.django_db
def test_extracto_con_conciliadas_exige_forzar(api_admin, extracto):
    _tx(extracto, True)
    resp = api_admin.delete(f"{EXT}{extracto.uuid}/")
    assert resp.status_code in (400, 422), resp.content
    assert "forzar" in resp.content.decode()
    assert ExtractoBancario.objects.filter(pk=extracto.pk).exists()

    resp = api_admin.delete(f"{EXT}{extracto.uuid}/?forzar=true")
    assert resp.status_code == 204
    assert not ExtractoBancario.objects.filter(pk=extracto.pk).exists()
