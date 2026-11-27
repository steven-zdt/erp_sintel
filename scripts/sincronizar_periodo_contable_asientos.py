"""Sincroniza con la app de contabilidad los asientos creados a mano: les asigna su periodo contable.

Los asientos que crea el ERP por sus servicios quedan ligados a su `PeriodoContable`. Los que se crearon
directamente por el ORM (los ajustes del plan de correccion, los pagos cargados del extracto, los activos fijos)
quedaron con `periodo_contable` en NULL, asi que no aparecen ligados al periodo aunque su fecha caiga dentro de el.
Eso descuadra todo lo que filtra por periodo: cierre, reapertura y los reportes por periodo.

Este script asigna a cada asiento sin periodo el que corresponde a su fecha, y al final invalida la cache del
Dashboard, que guarda las metricas 15 minutos por ejercicio y seguiria mostrando las cifras anteriores.

No crea ni borra asientos, no toca importes y no cambia estados: solo rellena la referencia que falta. Idempotente.

Uso (contenedor web, BD real; dry-run primero, --revertir ANTES del archivo):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/sincronizar_periodo_contable_asientos.py
    docker compose exec -T web python scripts/djrun.py scripts/sincronizar_periodo_contable_asientos.py
"""

from collections import Counter

from django.db import transaction

from apps.contabilidad.models import AsientoContable, PeriodoContable

periodos = list(PeriodoContable.objects.all().order_by("fecha_inicio"))
if not periodos:
    raise SystemExit("No hay periodos contables: corra seed_periodos_contables.")

sin_periodo = list(
    AsientoContable.objects.filter(periodo_contable__isnull=True).order_by("fecha", "numero")
)
print(f"Asientos sin periodo contable: {len(sin_periodo)}")
if not sin_periodo:
    raise SystemExit("[OK] Todos los asientos ya tienen su periodo: no hay nada que sincronizar.")

por_periodo: Counter[str] = Counter()
huerfanos = []
a_guardar = []
for asiento in sin_periodo:
    periodo = next(
        (p for p in periodos if p.fecha_inicio <= asiento.fecha <= p.fecha_fin),
        None,
    )
    if periodo is None:
        huerfanos.append(asiento)
        continue
    asiento.periodo_contable = periodo
    a_guardar.append(asiento)
    por_periodo[periodo.periodo] += 1

print("\nPor periodo:")
for periodo, n in sorted(por_periodo.items()):
    print(f"  {periodo}  {n:>4} asientos")
if huerfanos:
    print(f"\n[OJO] {len(huerfanos)} asientos cuya fecha no cae en ningun periodo (no se tocan):")
    for a in huerfanos[:10]:
        print(f"  {a.numero}  {a.fecha}")

with transaction.atomic():
    AsientoContable.objects.bulk_update(a_guardar, ["periodo_contable"], batch_size=200)
print(f"\n[SINCRONIZADOS] {len(a_guardar)} asientos")

try:
    from apps.dashboard.services.business_service import DashboardBusinessService

    DashboardBusinessService.invalidar_cache()
    print("[CACHE] metricas del Dashboard invalidadas")
except Exception as exc:  # noqa: BLE001 - la cache es un extra, no debe tumbar la sincronizacion
    print(f"[CACHE] no se pudo invalidar: {exc}")

restan = AsientoContable.objects.filter(periodo_contable__isnull=True).count()
print(f"[VERIFICACION] asientos que siguen sin periodo: {restan}")
