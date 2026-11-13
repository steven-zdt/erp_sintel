"""Invariante de ejercicio: un asiento no se aprueba cruzado con un periodo (o ano) que no contiene su fecha."""

import datetime as dt

import pytest
from rest_framework.exceptions import ValidationError

from apps.contabilidad.models import AsientoContable, MovimientoContable, PeriodoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService


@pytest.mark.django_db
def test_asiento_de_2025_no_se_aprueba_en_un_periodo_de_2026():
    from apps.contabilidad.models import CuentaContable

    c1 = CuentaContable.objects.create(
        codigo="990001", nombre="A", tipo="ACTIVO", nivel=4, activa=True
    )
    c2 = CuentaContable.objects.create(
        codigo="990002", nombre="B", tipo="PASIVO", nivel=4, activa=True
    )
    p25 = PeriodoContable.objects.create(
        periodo="2096-12",
        fecha_inicio=dt.date(2096, 12, 1),
        fecha_fin=dt.date(2096, 12, 31),
        estado="ABIERTO",
    )
    p26 = PeriodoContable.objects.create(
        periodo="2097-01",
        fecha_inicio=dt.date(2097, 1, 1),
        fecha_fin=dt.date(2097, 1, 31),
        estado="ABIERTO",
    )
    a = AsientoContable.objects.create(
        numero="EJ-1",
        fecha=dt.date(2096, 12, 31),
        descripcion="x",
        estado="BORRADOR",
        periodo_contable=p26,
    )
    for cuenta, debe, haber in ((c1, 100, 0), (c2, 0, 100)):
        MovimientoContable.objects.create(asiento=a, cuenta=cuenta, debe=debe, haber=haber)
    svc = ContabilidadBusinessService()
    with pytest.raises(ValidationError):
        svc.aprobar_asiento(a.id)
    a.refresh_from_db()
    assert a.estado == "BORRADOR"
    AsientoContable.objects.filter(pk=a.pk).update(periodo_contable=p25)
    assert svc.aprobar_asiento(a.id)["estado"] == "APROBADO"
