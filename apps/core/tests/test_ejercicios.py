"""Fase 1 de ejercicios anuales: catalogo, seleccion al iniciar sesion, creacion y filtro."""

from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.contabilidad.models import PeriodoContable
from apps.core import ejercicios
from apps.core.models import Ejercicio

pytestmark = pytest.mark.django_db


def test_siembra_2026_abierto_y_2025_2024_historicos():
    e = {x.anio: x for x in Ejercicio.objects.all()}
    assert e[2026].estado == "ABIERTO" and e[2026].tratamiento_contable == "CONTABILIZA"
    for anio in (2025, 2024):
        assert e[anio].estado == "HISTORICO" and e[anio].tratamiento_contable == "SOLO_CONSULTA"
    assert (
        not e[2025].permite_contabilizar and e[2025].permite_cargar and not e[2025].permite_operar
    )


def test_ejercicio_de_fecha():
    assert ejercicios.ejercicio_de_fecha(date(2025, 12, 31)).anio == 2025
    assert ejercicios.ejercicio_de_fecha(date(2026, 1, 1)).anio == 2026
    assert ejercicios.ejercicio_de_fecha(date(2010, 1, 1)) is None


def test_crear_solo_consulta_no_crea_periodos_contables():
    antes = PeriodoContable.objects.count()
    nuevo = ejercicios.crear_ejercicio(anio=2023, tratamiento_contable="SOLO_CONSULTA")
    assert nuevo.estado == "HISTORICO"
    assert PeriodoContable.objects.count() == antes


def test_crear_contabiliza_crea_12_periodos():
    nuevo = ejercicios.crear_ejercicio(anio=2027, tratamiento_contable="CONTABILIZA")
    assert nuevo.estado == "ABIERTO"
    assert PeriodoContable.objects.filter(periodo__startswith="2027-").count() == 12


@pytest.mark.parametrize(
    "kwargs",
    [
        {"anio": 2026, "tratamiento_contable": "CONTABILIZA"},  # duplicado
        {"anio": 1999, "tratamiento_contable": "SOLO_CONSULTA"},  # fuera de rango
        {"anio": 2022, "tratamiento_contable": "CONTABILIZA"},  # contabiliza antes del corte
        {"anio": 2030, "tratamiento_contable": "SOLO_CONSULTA"},  # solo consulta despues del corte
        {"anio": 2022, "tratamiento_contable": "X"},
    ],
)
def test_crear_validaciones(kwargs):
    with pytest.raises(ValidationError):
        ejercicios.crear_ejercicio(**kwargs)


def test_filtrar_por_ejercicio_usa_date_en_datetime_y_date():
    from apps.facturas.models import Factura
    from apps.gastos.models import DocumentoSoporte

    e25 = Ejercicio.objects.get(anio=2025)
    sql = str(ejercicios.filtrar_por_ejercicio(Factura.objects.all(), e25, "fecha_emision").query)
    assert "fecha_emision" in sql and "2025-01-01" in sql
    sql = str(ejercicios.filtrar_por_ejercicio(DocumentoSoporte.objects.all(), e25, "fecha").query)
    assert "2025-12-31" in sql
    qs = Factura.objects.all()
    assert ejercicios.filtrar_por_ejercicio(qs, None, "fecha_emision") is qs


@override_settings(EJERCICIO_SELECCION_OBLIGATORIA=True)
def test_workspace_redirige_a_seleccion_y_luego_entra(client, usuario_admin):
    client.force_login(usuario_admin)
    r = client.get("/")
    assert r.status_code == 302 and r.url.startswith("/ejercicio/seleccionar/")
    e25 = Ejercicio.objects.get(anio=2025)
    r = client.post("/ejercicio/seleccionar/", {"ejercicio": str(e25.uuid), "next": "/"})
    assert r.status_code == 302 and r.url == "/"
    r = client.get("/")
    assert r.status_code == 200
    assert 'id="ejercicio-franja"' in r.content.decode()
    assert "solo consulta contable" in r.content.decode()


@override_settings(EJERCICIO_SELECCION_OBLIGATORIA=True)
def test_seleccion_ignora_next_externo(client, usuario_admin):
    client.force_login(usuario_admin)
    e = Ejercicio.objects.get(anio=2026)
    r = client.post(
        "/ejercicio/seleccionar/", {"ejercicio": str(e.uuid), "next": "https://evil.com/"}
    )
    assert r.url == "/"


def test_crear_por_pantalla_solo_admin(client, usuario_admin, usuario_operador):
    client.force_login(usuario_operador)
    client.post("/ejercicio/crear/", {"anio": 2022, "tratamiento_contable": "SOLO_CONSULTA"})
    assert not Ejercicio.objects.filter(anio=2022).exists()
    client.force_login(usuario_admin)
    client.post("/ejercicio/crear/", {"anio": 2022, "tratamiento_contable": "SOLO_CONSULTA"})
    assert Ejercicio.objects.filter(anio=2022).exists()


def test_api_lista_y_parametro_ejercicio(api_admin):
    r = api_admin.get("/api/v1/core/ejercicios/?ejercicio=2025")
    assert r.status_code == 200 and r.json()["actual"] == 2025
    r = api_admin.get("/api/v1/core/ejercicios/", HTTP_X_EJERCICIO="2024")
    assert r.json()["actual"] == 2024
    r = api_admin.get("/api/v1/core/ejercicios/?ejercicio=todos")
    assert r.json()["actual"] is None
    assert {x["anio"] for x in r.json()["results"]} >= {2024, 2025, 2026}


def test_api_crear_solo_admin(api_admin, api_operador):
    assert (
        api_operador.post(
            "/api/v1/core/ejercicios/",
            {"anio": 2021, "tratamiento_contable": "SOLO_CONSULTA"},
            format="json",
        ).status_code
        == 403
    )
    r = api_admin.post(
        "/api/v1/core/ejercicios/",
        {"anio": 2021, "tratamiento_contable": "SOLO_CONSULTA"},
        format="json",
    )
    assert r.status_code == 201, r.content
    r = api_admin.post(
        "/api/v1/core/ejercicios/",
        {"anio": 2021, "tratamiento_contable": "SOLO_CONSULTA"},
        format="json",
    )
    assert r.status_code == 400
