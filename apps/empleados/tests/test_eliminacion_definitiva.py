"""Eliminacion definitiva de nominas y empleados (solo ADMIN, decision del usuario 2026-11-23)."""

import json
from pathlib import Path

import pytest

from apps.contabilidad.models import AsientoContable, PeriodoContable
from apps.empleados.models import Contrato, Devengo, Empleado, ResolucionDIAN, TransmisionNominaDIAN
from apps.empleados.tests.test_anular_contabilizada import _con_asiento

EMP = "/api/v1/empleados/{}/eliminar-definitivo/"
NOM = "/api/v1/empleados/devengos/{}/eliminar-definitivo/"
MOTIVO = "Registro creado por error"


def _copia(settings, nombre):
    ruta = Path(settings.PRIVATE_MEDIA_ROOT) / "empleados_eliminados" / nombre
    return json.loads(ruta.read_text(encoding="utf-8"))


@pytest.mark.django_db
def test_nomina_pagada_se_borra_con_copia_y_sin_reverso(api_admin, empresa, settings):
    devengo, asiento = _con_asiento()
    r = api_admin.post(NOM.format(devengo.uuid), {"motivo": MOTIVO}, format="json")
    assert r.status_code == 200, r.content
    assert not Devengo.objects.filter(pk=devengo.pk).exists()
    assert AsientoContable.objects.count() == 0
    copia = _copia(settings, r.json()["copia"])
    assert copia["motivo"] == MOTIVO and copia["objetos"][0]["pk"] == devengo.pk


@pytest.mark.django_db
def test_empleado_se_borra_con_todo(api_admin, empresa, settings):
    devengo, asiento = _con_asiento()
    emp = devengo.empleado
    url = EMP.format(emp.uuid)
    r = api_admin.post(url, {"confirmacion": "otro", "motivo": MOTIVO}, format="json")
    assert r.status_code in (400, 422)
    assert Empleado.objects.filter(pk=emp.pk).exists()
    datos = {"confirmacion": emp.numero_documento, "motivo": MOTIVO}
    r = api_admin.post(url, datos, format="json")
    assert r.status_code == 200, r.content
    assert not Empleado.objects.filter(pk=emp.pk).exists()
    assert not Contrato.objects.filter(empleado_id=emp.pk).exists()
    assert AsientoContable.objects.count() == 0
    modelos = [o["model"] for o in _copia(settings, r.json()["copia"])["objetos"]]
    assert modelos.count("contabilidad.movimientocontable") == 2
    assert "contabilidad.asientocontable" in modelos and "empleados.empleado" in modelos


@pytest.mark.django_db
def test_lo_aceptado_por_la_dian_no_se_borra(api_admin, empresa):
    devengo, asiento = _con_asiento()
    res = ResolucionDIAN.objects.create(
        numero_resolucion="R1",
        prefijo="N",
        rango_desde=1,
        rango_hasta=9,
        fecha_resolucion="2026-01-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2026-12-31",
    )
    TransmisionNominaDIAN.objects.create(
        devengo=devengo, resolucion=res, numero_documento="N-1", estado_dian="ACEPTADO"
    )
    r = api_admin.post(
        EMP.format(devengo.empleado.uuid),
        {"confirmacion": devengo.empleado.numero_documento, "motivo": MOTIVO},
        format="json",
    )
    assert r.status_code in (400, 422)
    assert Devengo.objects.filter(pk=devengo.pk).exists()
    assert AsientoContable.objects.filter(pk=asiento.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("cliente", ["api_operador", "api_visor"])
def test_solo_admin(request, empresa, cliente):
    devengo, _ = _con_asiento()
    api = request.getfixturevalue(cliente)
    assert api.post(NOM.format(devengo.uuid), {"motivo": MOTIVO}).status_code == 403
    assert api.post(EMP.format(devengo.empleado.uuid), {"motivo": MOTIVO}).status_code == 403
    assert Devengo.objects.filter(pk=devengo.pk).exists()


@pytest.mark.django_db
def test_periodo_cerrado_queda_anotado(api_admin, empresa):
    devengo, asiento = _con_asiento()
    periodo = PeriodoContable.objects.create(
        periodo="2026-01", fecha_inicio="2026-01-01", fecha_fin="2026-01-31", estado="CERRADO"
    )
    r = api_admin.post(NOM.format(devengo.uuid), {"motivo": MOTIVO}, format="json")
    assert r.status_code == 200, r.content
    periodo.refresh_from_db()
    assert periodo.estado == "CERRADO" and asiento.numero in periodo.observaciones
