"""DEV (autorizado por el usuario 2026-11-17, "aun estamos en desarrollo"): deja la
contabilidad 2026 al dia incluyendo las compras cuyos periodos estaban cerrados.

Flujo (idempotente, reversible con djrun --revertir):
  1. Reabre 2026-01..10 (ORM directo; el servicio lo prohibe por cumplimiento, pero
     en dev se permite -- se re-cierran al final, conservando su metadata de cierre).
  2. Contabiliza los pendientes (`ejecutar_integracion_completa`): las compras antes
     bloqueadas por periodo cerrado ya generan su asiento, en su propio mes.
  3. Aprueba todos los BORRADOR de 2026 (cuadre + periodo abierto).
  4. Vuelve a cerrar 2026-01..10 (los asientos aprobados quedan en su periodo cerrado).

Correr DENTRO del contenedor web (BD real del stack).
"""

from __future__ import annotations

from decimal import Decimal

from django.db.models import Sum

from apps.contabilidad.models import AsientoContable, MovimientoContable, PeriodoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.usuarios.models import User

MESES_CERRADOS = [f"2026-{m:02d}" for m in range(1, 11)]  # 2026-01 .. 2026-10
TODOS_2026 = [f"2026-{m:02d}" for m in range(1, 13)]

admin = User.objects.filter(rol="ADMIN").order_by("-is_superuser", "id").first()
if admin is None:
    raise SystemExit("No hay ADMIN.")
perfil = PerfilCRUDService.perfil_de(admin)
svc = ContabilidadBusinessService()


def iva_descontable_aprobado() -> Decimal:
    return MovimientoContable.objects.filter(
        cuenta_codigo="240802",
        asiento__estado="APROBADO",
        asiento__fecha__year=2026,
    ).aggregate(d=Sum("debe"))["d"] or Decimal("0")


print("IVA descontable 240802 APROBADO 2026 (antes):", f"{iva_descontable_aprobado():,.0f}")

# 1. Reabrir
reab = PeriodoContable.objects.filter(periodo__in=MESES_CERRADOS, estado="CERRADO")
ids = list(reab.values_list("id", flat=True))
reab.update(estado="ABIERTO")
print(f"1) Reabiertos {len(ids)} periodos ({MESES_CERRADOS[0]}..{MESES_CERRADOS[-1]}).")

# 2. Contabilizar pendientes
antes = AsientoContable.objects.count()
svc.ejecutar_integracion_completa()
despues = AsientoContable.objects.count()
print(f"2) Contabilizacion: asientos {antes} -> {despues} (delta {despues - antes}).")

# 3. Aprobar BORRADOR de 2026
aprob = 0
fallidos: list = []
for mes in TODOS_2026:
    r = svc.aprobar_asientos_del_mes(mes, aprobado_por=perfil, confirmar=True)
    aprob += r["aprobados"]
    fallidos += r["fallidos"]
print(f"3) Aprobados {aprob} asientos | fallidos: {len(fallidos)}.")
for f in fallidos[:15]:
    print("   FALLA", f)

# 4. Volver a cerrar
PeriodoContable.objects.filter(id__in=ids).update(estado="CERRADO")
print(f"4) Re-cerrados {len(ids)} periodos.")

print("IVA descontable 240802 APROBADO 2026 (despues):", f"{iva_descontable_aprobado():,.0f}")
print("BORRADOR restantes:", AsientoContable.objects.filter(estado="BORRADOR").count())
print(
    "Estados periodos 2026:",
    list(
        PeriodoContable.objects.filter(periodo__startswith="2026")
        .order_by("periodo")
        .values_list("periodo", "estado")
    ),
)
