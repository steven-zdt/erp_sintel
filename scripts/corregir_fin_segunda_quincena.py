"""
G5-03: las segundas quincenas (inicio el dia 16) deben terminar el ultimo dia del mes.
Enero y marzo 2026 se crearon hasta el 30 y dejaban el 31 sin cubrir. Solo cambia `fecha_fin`.

    python scripts/djrun.py --revertir scripts/corregir_fin_segunda_quincena.py        # simulacion
    CORREGIR_QUINCENA_APLICAR=1 python scripts/djrun.py scripts/corregir_fin_segunda_quincena.py
"""

import calendar
import os

from apps.empleados.models import PeriodoNomina

APLICAR = os.environ.get("CORREGIR_QUINCENA_APLICAR") == "1"
n = 0
for p in PeriodoNomina.objects.filter(fecha_inicio__day=16).order_by("fecha_inicio"):
    ultimo = calendar.monthrange(p.fecha_inicio.year, p.fecha_inicio.month)[1]
    esperado = p.fecha_inicio.replace(day=ultimo)
    if p.fecha_fin != esperado:
        print(f"  {p.id} {p.periodo_mes} {p.estado}: fecha_fin {p.fecha_fin} -> {esperado}")
        n += 1
        if APLICAR:
            PeriodoNomina.objects.filter(pk=p.pk).update(fecha_fin=esperado)
print(f"{n} periodos {'corregidos' if APLICAR else 'a corregir (SIMULACION)'}.")
