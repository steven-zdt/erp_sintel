"""
D11 (decision del usuario 2026-11-07): el colaborador 67 (Sergio Dominguez, 80051877) figuraba
retirado el 2026-07-01 pero cobro hasta la 1a quincena de octubre. La fecha real de retiro es el
2026-10-15: corrige `Empleado.fecha_retiro` y el `fecha_fin` de su contrato. NO toca devengos ni
asientos. Avisa si tiene liquidaciones calculadas con la fecha vieja.

    python scripts/djrun.py --revertir scripts/corregir_retiro_colaborador_67.py        # simulacion
    CORREGIR_RETIRO_APLICAR=1 python scripts/djrun.py scripts/corregir_retiro_colaborador_67.py
"""

import os
from datetime import date

from apps.empleados.models import Contrato, Devengo, Empleado, LiquidacionPrestacion
from apps.empleados.services.selectors import devengos_posteriores_al_retiro

APLICAR = os.environ.get("CORREGIR_RETIRO_APLICAR") == "1"
NUEVA = date(2026, 10, 15)

e = Empleado.objects.get(id=67, numero_documento="80051877")
print(f"{e} estado={e.estado} fecha_retiro {e.fecha_retiro} -> {NUEVA}")
contratos = list(Contrato.objects.filter(empleado=e, fecha_fin=e.fecha_retiro))
for c in contratos:
    print(f"  contrato {c.id}: fecha_fin {c.fecha_fin} -> {NUEVA}")
liqs = LiquidacionPrestacion.objects.filter(empleado=e)
print(f"  liquidaciones existentes: {liqs.count()}")
if APLICAR:
    Empleado.objects.filter(pk=e.pk).update(fecha_retiro=NUEVA)
    Contrato.objects.filter(pk__in=[c.id for c in contratos]).update(fecha_fin=NUEVA)
e.refresh_from_db()
posteriores = devengos_posteriores_al_retiro(Devengo.objects.filter(empleado=e))
print(f"Devengos con pago posterior al retiro: {len(posteriores)}")
print(
    "APLICADO."
    if APLICAR
    else "SIMULACION -- nada escrito (CORREGIR_RETIRO_APLICAR=1 para escribir)."
)
