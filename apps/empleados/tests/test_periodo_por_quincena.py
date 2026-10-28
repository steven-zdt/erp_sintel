"""Un mes admite un periodo por quincena; el mismo periodo (mes + inicio) no se repite."""

from datetime import date

import pytest
from rest_framework.exceptions import ValidationError

from apps.empleados.models import PeriodoNomina
from apps.empleados.services.business_service import PeriodoNominaBusinessService

pytestmark = pytest.mark.django_db


def _datos(inicio, fin):
    return {"periodo_mes": "2026-03", "fecha_inicio": inicio, "fecha_fin": fin, "fecha_pago": fin}


def test_dos_quincenas_del_mismo_mes_conviven():
    PeriodoNominaBusinessService.crear_periodo(_datos(date(2026, 3, 1), date(2026, 3, 15)))
    PeriodoNominaBusinessService.crear_periodo(_datos(date(2026, 3, 16), date(2026, 3, 31)))
    assert PeriodoNomina.objects.filter(periodo_mes="2026-03").count() == 2


def test_mismo_mes_e_inicio_se_rechaza():
    PeriodoNominaBusinessService.crear_periodo(_datos(date(2026, 3, 1), date(2026, 3, 15)))
    with pytest.raises(ValidationError):
        PeriodoNominaBusinessService.crear_periodo(_datos(date(2026, 3, 1), date(2026, 3, 31)))
