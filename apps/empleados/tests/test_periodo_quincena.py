"""G5-03: la 2a quincena termina el ultimo dia del mes y el nombre distingue la quincena."""

from datetime import date

from django.test import SimpleTestCase

from apps.empleados.api.serializers import PeriodoNominaSerializer
from apps.empleados.models import PeriodoNomina


def _datos(inicio, fin, mes):
    return {
        "periodo_mes": mes,
        "fecha_inicio": inicio,
        "fecha_fin": fin,
        "fecha_pago": fin,
    }


class PeriodoQuincenaTests(SimpleTestCase):
    def test_nombre_distingue_la_quincena(self):
        casos = [
            (date(2026, 9, 1), date(2026, 9, 15), "2026-09 · 1ª quincena"),
            (date(2026, 9, 16), date(2026, 9, 30), "2026-09 · 2ª quincena"),
            (date(2026, 3, 1), date(2026, 3, 31), "2026-03 · mes completo"),
        ]
        for ini, fin, esperado in casos:
            p = PeriodoNomina(periodo_mes=f"{ini:%Y-%m}", fecha_inicio=ini, fecha_fin=fin)
            assert p.nombre == esperado

    def test_segunda_quincena_debe_cerrar_el_ultimo_dia(self):
        s = PeriodoNominaSerializer(data=_datos(date(2026, 3, 16), date(2026, 3, 30), "2026-03"))
        s.is_valid()
        assert "fecha_fin" in s.errors

    def test_segunda_quincena_hasta_el_31_es_valida_en_fechas(self):
        s = PeriodoNominaSerializer(data=_datos(date(2026, 3, 16), date(2026, 3, 31), "2026-03"))
        s.is_valid()
        assert "fecha_fin" not in s.errors
