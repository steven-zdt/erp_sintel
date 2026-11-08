"""
D11 (seguimiento): la liquidacion definitiva 23 del colaborador 67 (PROYECTADO) se calculo con corte
al 2026-07-01. Tras corregir su retiro al 2026-10-15 se recalcula con el mismo motor
(`calcular_liquidacion_prestaciones` + `LiquidacionFormalService`) y se actualiza ESA fila (mismo id,
sigue PROYECTADO; no crea ni borra liquidaciones).

    python scripts/djrun.py --revertir scripts/recalcular_liquidacion_colaborador_67.py        # simulacion
    RECALCULAR_APLICAR=1 python scripts/djrun.py scripts/recalcular_liquidacion_colaborador_67.py
"""

import os
from decimal import Decimal

from apps.empleados.models import LiquidacionPrestacion
from apps.empleados.services.business_service import NominaCalculationService
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService

APLICAR = os.environ.get("RECALCULAR_APLICAR") == "1"

liq = LiquidacionPrestacion.objects.select_related("empleado", "contrato").get(id=23)
assert liq.empleado_id == 67 and liq.estado == "PROYECTADO", (liq.empleado_id, liq.estado)
corte = liq.empleado.fecha_retiro
assert LiquidacionPrestacion.objects.filter(contrato=liq.contrato).count() == 1, (
    "hay otras liquidaciones del contrato"
)
print(f"Liquidacion {liq.id}: corte {liq.fecha_corte} -> {corte}; total {liq.valor_total}")

res = NominaCalculationService.calcular_liquidacion_prestaciones(
    contrato=liq.contrato,
    tipo_liquidacion="LIQUIDACION_DEFINITIVA",
    fecha_corte=corte,
    dias_salario_pendiente=0,
    indemnizacion=Decimal("0.00"),
    # Sin cortes previos: la unica liquidacion del contrato es esta misma (se verifica arriba) y
    # el motor la contaria como "ya liquidada hasta 2026-07-01".
    opciones={"cortes_previos": {}},
)
formal = res.pop("formal", None)
desglose = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in res.items()}
print(f"  nuevo total {res['total_neto']} (cesantias {res['dias_cesantias']} dias)")

if APLICAR:
    liq.fecha_corte = corte
    liq.dias_base_calculo = res["dias_cesantias"]
    liq.valor_total = res["total_neto"]
    liq.desglose_conceptos = desglose
    liq.observaciones = (
        f"Retiro el {corte:%d-%m-%Y} (fecha corregida, D11); recalculada. "
        "Sin dias de salario pendientes ni vacaciones tomadas (por confirmar)."
    )
    if formal:
        for campo, valor in LiquidacionFormalService.campos_modelo(
            formal, causa=liq.causa_liquidacion, cargo=liq.cargo
        ).items():
            setattr(liq, campo, valor)
    liq.save()
    print("APLICADO.")
else:
    print("SIMULACION -- nada escrito (RECALCULAR_APLICAR=1 para escribir).")
