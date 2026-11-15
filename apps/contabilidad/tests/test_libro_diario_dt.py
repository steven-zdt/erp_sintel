"""
Tests del endpoint DataTables de Libro Diario (piloto DataTables 3.x
extendido a Contabilidad, ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md
y LibroDiarioViewSet.dt()).

POST /api/v1/contabilidad/libro-diario/dt/ -- contrato DataTables {draw,
recordsTotal, recordsFiltered, data, resumen}, consulta AsientoContable
directo (no los extractores cross-app de list()/get_libro_diario_periodo(),
que se dejan intactos y siguen cubiertos por test_api_contabilidad.py).

Cubre especificamente el hallazgo real corregido en esta migracion: dt()
resuelve periodo_uuid via PeriodoContable (list() nunca lo leia, solo
`periodo`/`fecha_inicio`+`fecha_fin`).
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework import status

from apps.contabilidad.models import AsientoContable, PeriodoContable
from apps.empresa.models import Empresa

User = get_user_model()

DT_URL = "/api/v1/contabilidad/libro-diario/dt/"


def _login_tenant(client, empresa, username):
    emp = Empresa.objects.first()
    user = User.objects.create_user(
        username=username, email=f"{username}@t.com", password="password", rol="ADMIN"
    )
    client.force_login(user)
    return emp


def _dt_payload(**overrides):
    payload = {
        "draw": 1,
        "start": 0,
        "length": 10,
        "search": {"value": ""},
        "order": [],
        "columns": [],
    }
    payload.update(overrides)
    return payload


@pytest.mark.django_db
def test_libro_diario_dt_requiere_autenticacion(client, empresa):
    resp = client.post(
        f"{DT_URL}?fecha_inicio=2026-01-01&fecha_fin=2026-01-31",
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)


@pytest.mark.django_db
def test_libro_diario_dt_por_rango_fechas(client, empresa):
    _login_tenant(client, empresa, "user_libro_rango")
    AsientoContable.objects.create(
        numero="LD-1",
        fecha="2026-06-15",
        descripcion="Asiento Libro Diario",
        estado="APROBADO",
        total_debe=500,
        total_haber=500,
    )
    # Fuera del rango consultado -- no debe aparecer.
    AsientoContable.objects.create(
        numero="LD-FUERA",
        fecha="2026-05-01",
        descripcion="Fuera de rango",
        estado="APROBADO",
        total_debe=100,
        total_haber=100,
    )

    resp = client.post(
        f"{DT_URL}?fecha_inicio=2026-06-01&fecha_fin=2026-06-30",
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert set(body.keys()) == {"draw", "recordsTotal", "recordsFiltered", "data", "resumen"}
    numeros = [row["numero"] for row in body["data"]]
    assert "LD-1" in numeros
    assert "LD-FUERA" not in numeros
    assert body["resumen"]["total_asientos"] == 1
    assert body["resumen"]["cuadrados"] == 1


@pytest.mark.django_db
def test_libro_diario_dt_resuelve_periodo_uuid(client, empresa):
    """
    Hallazgo real: list() (endpoint viejo) ignoraba periodo_uuid en
    silencio -- dt() debe resolverlo correctamente via PeriodoContable.
    """
    _login_tenant(client, empresa, "user_libro_periodo")
    periodo = PeriodoContable.objects.create(
        periodo="2026-07",
        fecha_inicio="2026-07-01",
        fecha_fin="2026-07-31",
        estado="ABIERTO",
    )
    AsientoContable.objects.create(
        numero="LD-PERIODO",
        fecha="2026-07-10",
        descripcion="Asiento en periodo",
        estado="APROBADO",
        total_debe=200,
        total_haber=200,
    )
    # Fuera del periodo -- no debe aparecer aunque el mes actual real lo incluyera.
    AsientoContable.objects.create(
        numero="LD-OTRO-MES",
        fecha="2026-08-05",
        descripcion="Otro mes",
        estado="APROBADO",
        total_debe=300,
        total_haber=300,
    )

    resp = client.post(
        f"{DT_URL}?periodo_uuid={periodo.uuid}",
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    numeros = [row["numero"] for row in resp.json()["data"]]
    assert "LD-PERIODO" in numeros
    assert "LD-OTRO-MES" not in numeros


@pytest.mark.django_db
def test_libro_diario_dt_sin_periodo_usa_el_ejercicio_activo(client, empresa, settings):
    """Sin periodo ni fechas, dt() muestra el ejercicio elegido, no el mes en curso."""
    from datetime import date

    from apps.core.models import Ejercicio

    settings.EJERCICIO_FILTRAR_LISTADOS = True
    _login_tenant(client, empresa, "user_libro_ejercicio")
    Ejercicio.objects.get_or_create(
        anio=2025,
        defaults={
            "fecha_inicio": date(2025, 1, 1),
            "fecha_fin": date(2025, 12, 31),
            "estado": "HISTORICO",
        },
    )
    AsientoContable.objects.create(
        numero="LD-2025",
        fecha="2025-03-10",
        descripcion="Asiento 2025",
        estado="APROBADO",
        total_debe=400,
        total_haber=400,
    )
    AsientoContable.objects.create(
        numero="LD-2024",
        fecha="2024-12-31",
        descripcion="Asiento de otro ejercicio",
        estado="APROBADO",
        total_debe=50,
        total_haber=50,
    )

    resp = client.post(
        f"{DT_URL}?ejercicio=2025",
        data=_dt_payload(),
        content_type="application/json",
    )
    assert resp.status_code == status.HTTP_200_OK
    numeros = [row["numero"] for row in resp.json()["data"]]
    assert "LD-2025" in numeros
    assert "LD-2024" not in numeros
