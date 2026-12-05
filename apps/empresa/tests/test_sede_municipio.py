"""Municipio en Sede: fuente de verdad unica de municipios del sistema (2026-12-05)."""

import pytest
from django.core.exceptions import ValidationError

from apps.empresa.models import Sede
from apps.empresa.services.municipios import (
    municipios_de_sedes,
    sugerir_municipio,
    validar_municipio_de_sedes,
)

SEDES = "/api/v1/empresas/sedes/"


@pytest.mark.django_db
def test_sede_se_crea_con_municipio_y_se_exige_el_par(api_admin):
    r = api_admin.post(
        SEDES,
        {"nombre": "Sede Chia", "codigo_municipio": "25175", "municipio": "Chia"},
        format="json",
    )
    assert r.status_code == 201, r.content
    assert r.json()["codigo_municipio"] == "25175"
    # Codigo sin nombre (o al reves) no es una fuente confiable.
    r = api_admin.post(SEDES, {"nombre": "Sede X", "codigo_municipio": "25175"}, format="json")
    assert r.status_code in (400, 422), r.content
    r = api_admin.post(
        SEDES, {"nombre": "Sede Y", "codigo_municipio": "Chia", "municipio": "Chia"}, format="json"
    )
    assert r.status_code in (400, 422), r.content


@pytest.mark.django_db
def test_validar_municipio_solo_acepta_los_de_las_sedes():
    Sede.objects.create(nombre="Principal", codigo_municipio="11001", municipio="Bogota")
    Sede.objects.create(nombre="Sin municipio")
    assert municipios_de_sedes() == {"11001": "Bogota"}
    assert validar_municipio_de_sedes("11001") == "11001"
    assert validar_municipio_de_sedes("") == ""
    with pytest.raises(ValidationError):
        validar_municipio_de_sedes("25175")
    with pytest.raises(ValidationError):
        validar_municipio_de_sedes("Bogota")


@pytest.mark.django_db
def test_sugerencia_desde_sede():
    con = Sede.objects.create(nombre="Con", codigo_municipio="25175", municipio="Chia")
    sin = Sede.objects.create(nombre="Sin")
    assert sugerir_municipio(con) == {"codigo": "25175", "nombre": "Chia", "sede": "Con"}
    assert sugerir_municipio(sin) is None
    assert sugerir_municipio(None) is None
