"""Anulacion de una nomina aprobada/pagada por el ADMIN: motivo, reverso y rastro (2026-11-23)."""

from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)
from apps.empleados.tests.test_lote5_anular_pagada import _devengo

URL = "/api/v1/empleados/devengos/{}/anular-contabilizada/"
MOTIVO = "Se registro por error, no recibio pago"


def _periodo(dia):
    return PeriodoContable.objects.get_or_create(
        periodo=f"{dia:%Y-%m}",
        defaults={
            "fecha_inicio": dia.replace(day=1),
            "fecha_fin": dia.replace(day=28),
            "estado": "ABIERTO",
        },
    )[0]


def _con_asiento():
    devengo = _devengo("PAGADO")
    hoy = timezone.localdate()
    _periodo(hoy)
    asiento = AsientoContable.objects.create(
        numero="ASI-TEST-ANULA",
        fecha=date(2026, 1, 20),
        descripcion="nomina",
        estado="APROBADO",
        documento_origen_app="empleados",
        documento_origen_modelo="Devengo",
        documento_origen_id=devengo.pk,
    )
    for codigo, debe, haber in (("510506", "2000000", "0"), ("238030", "0", "2000000")):
        cuenta, _ = CuentaContable.objects.get_or_create(
            codigo=codigo, defaults={"nombre": codigo, "tipo": "GASTO", "nivel": 6}
        )
        MovimientoContable.objects.create(
            asiento=asiento,
            cuenta=cuenta,
            cuenta_codigo=codigo,
            debe=Decimal(debe),
            haber=Decimal(haber),
            orden=1,
        )
    return devengo, asiento


@pytest.mark.django_db
def test_admin_anula_pagada_con_reverso(api_admin, empresa):
    devengo, asiento = _con_asiento()
    r = api_admin.post(URL.format(devengo.uuid), {"motivo": MOTIVO}, format="json")
    assert r.status_code == 200, r.content
    devengo.refresh_from_db()
    assert devengo.anulado is True
    assert MOTIVO in devengo.observaciones
    asiento.refresh_from_db()
    assert asiento.estado == "APROBADO"
    assert asiento.documento_origen_reversado is True
    reverso = AsientoContable.objects.get(asiento_reversado_id=asiento.id)
    assert reverso.estado == "BORRADOR"
    assert reverso.movimientos.get(cuenta_codigo="510506").haber == Decimal("2000000")
    r = api_admin.post(URL.format(devengo.uuid), {"motivo": MOTIVO}, format="json")
    assert r.status_code in (400, 422)
    assert AsientoContable.objects.filter(asiento_reversado_id=asiento.id).count() == 1


@pytest.mark.django_db
def test_exige_motivo(api_admin, empresa):
    devengo, _ = _con_asiento()
    r = api_admin.post(URL.format(devengo.uuid), {"motivo": "error"}, format="json")
    assert r.status_code in (400, 422)
    devengo.refresh_from_db()
    assert devengo.anulado is False


@pytest.mark.django_db
@pytest.mark.parametrize("cliente", ["api_operador", "api_visor"])
def test_solo_admin(request, empresa, cliente):
    devengo, _ = _con_asiento()
    api = request.getfixturevalue(cliente)
    r = api.post(URL.format(devengo.uuid), {"motivo": MOTIVO}, format="json")
    assert r.status_code == 403
    devengo.refresh_from_db()
    assert devengo.anulado is False
