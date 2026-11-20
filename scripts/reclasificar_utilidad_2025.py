"""Reclasifica la utilidad del ejercicio 2025 dentro del patrimonio de la apertura, como el ESF FIRMADO a 31-dic-2025.

La apertura (asiento "Saldos iniciales al 31/12/2025", APROBADO) llevo toda la ganancia a 370505 Utilidades acumuladas
(99.172.048 = acumuladas + utilidad 2025) porque el generador trataba cualquier saldo de la clase 36 como del ejercicio
en curso. Desde 2026-11-18 el generador presenta la clase 36 de anos anteriores como ACUMULADA, asi que la utilidad
2025 puede ir a 360505 sin afectar 2026. Este script NO edita la apertura (un asiento aprobado no se toca): crea un
asiento de reclasificacion al 31-dic-2025:
    debito  370505 Utilidades acumuladas  50.165.308,74
    credito 360505 Utilidad del ejercicio 50.165.308,74   (nota 11 y ESF 2025 firmados)
Con eso el ESF a 31-dic-2025 da acumuladas 49.006.739,26 (el PDF dice 49.006.739,05: los $ 0,21 son la diferencia del
propio documento entre activos y pasivos + patrimonio) y utilidad del ejercicio 50.165.308,74 (igual al PDF).
Idempotente. Requiere la cuenta 360505 (`manage.py seed_cuentas_puc_pymes`).

Uso (contenedor web, BD real; dry-run primero, --revertir ANTES del archivo):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/reclasificar_utilidad_2025.py
    docker compose exec -T web python scripts/djrun.py scripts/reclasificar_utilidad_2025.py
"""

from datetime import date
from decimal import Decimal

from django.db import transaction

from apps.contabilidad.models import AsientoContable, CuentaContable, MovimientoContable

UTILIDAD_2025 = Decimal("50165308.74")
DESCRIPCION = (
    "Reclasificacion: utilidad del ejercicio 2025 (50.165.308,74) de utilidades acumuladas a utilidad del ejercicio, "
    "segun el ESF firmado a 31-dic-2025 (nota 11)"
)
FECHA = date(2025, 12, 31)

apertura = AsientoContable.objects.filter(
    fecha=FECHA, descripcion__startswith="Saldos iniciales al 31/12/2025", estado="APROBADO"
).first()
if apertura is None:
    raise SystemExit("No se encontro la apertura 'Saldos iniciales al 31/12/2025' aprobada.")
if AsientoContable.objects.filter(fecha=FECHA, descripcion=DESCRIPCION).exists():
    raise SystemExit("[OK] La reclasificacion ya existe: no se hace nada (idempotente).")

acumuladas = CuentaContable.objects.get(codigo="370505")
ejercicio = CuentaContable.objects.filter(codigo="360505", nivel=6).first()
if ejercicio is None:
    raise SystemExit("Falta la cuenta 360505: corra `manage.py seed_cuentas_puc_pymes` primero.")

saldo_370505 = sum(
    (
        m.haber - m.debe
        for m in MovimientoContable.objects.filter(asiento=apertura, cuenta_codigo="370505")
    ),
    Decimal("0"),
)
if saldo_370505 < UTILIDAD_2025:
    raise SystemExit(
        f"370505 de la apertura ({saldo_370505}) es menor que la utilidad a reclasificar."
    )

with transaction.atomic():
    asiento = AsientoContable.objects.create(
        numero="ASI-20251231-RECLUT25",
        fecha=FECHA,
        descripcion=DESCRIPCION,
        estado="APROBADO",
        tipo_comprobante_ref_id=apertura.tipo_comprobante_ref_id,
        aprobado_por_id=apertura.aprobado_por_id,
        debe_total=UTILIDAD_2025,
        haber_total=UTILIDAD_2025,
    )
    MovimientoContable.objects.bulk_create(
        [
            MovimientoContable(
                asiento=asiento,
                cuenta=acumuladas,
                cuenta_codigo="370505",
                orden=1,
                debe=UTILIDAD_2025,
                haber=Decimal("0"),
                descripcion="Utilidad 2025 sale de acumuladas",
            ),
            MovimientoContable(
                asiento=asiento,
                cuenta=ejercicio,
                cuenta_codigo="360505",
                orden=2,
                debe=Decimal("0"),
                haber=UTILIDAD_2025,
                descripcion="Utilidad del ejercicio 2025 (nota 11)",
            ),
        ]
    )
print(
    f"[CREADO] {asiento.numero} id={asiento.id}: 370505 D {UTILIDAD_2025} / 360505 C {UTILIDAD_2025}"
)
