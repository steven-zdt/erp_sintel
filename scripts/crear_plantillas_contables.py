"""Fase 2: crea (auto-inferencia) y activa las PlantillaContable (Motor Fase 3) para los
tipos principales. La inferencia requiere el documento PENDIENTE (sin asiento), asi que
se des-contabiliza temporalmente un documento representativo del periodo ABIERTO
(2026-11), se infiere+activa su plantilla y se re-contabiliza+aprueba (sin reabrir
periodos cerrados). Idempotente. Correr dentro del contenedor web; dry-run con
djrun --revertir.
"""

from __future__ import annotations

from apps.contabilidad.models import AsientoContable, PlantillaContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.usuarios.models import User

# Representantes en 2026-11 (periodo abierto)
REPRESENTANTES = [
    ("facturas", "Factura", 915, "VENTA"),  # FST399
    ("facturas", "Factura", 584, "COMPRA"),  # ELP4272942
]

svc = ContabilidadBusinessService()
admin = User.objects.filter(rol="ADMIN").order_by("-is_superuser", "id").first()
perfil = PerfilCRUDService.perfil_de(admin)


def activar(plantilla: PlantillaContable) -> None:
    PlantillaContable.objects.filter(
        tipo_transaccion=plantilla.tipo_transaccion, clase=plantilla.clase, activo=True
    ).exclude(id=plantilla.id).update(activo=False)
    plantilla.activo = True
    plantilla.save(update_fields=["activo", "updated_at"])


for app, modelo, did, tipo in REPRESENTANTES:
    # 1. des-contabilizar (borra el asiento -> el documento queda pendiente)
    borrados = AsientoContable.objects.filter(
        documento_origen_app=app, documento_origen_modelo=modelo, documento_origen_id=did
    ).delete()[0]
    # 2. inferir
    try:
        p = svc.inferir_y_crear_plantilla_desde_documento(app, modelo, did)
        activar(p)
        print(
            f"{tipo}: plantilla id={p.id} lineas={p.lineas.count()} ACTIVA (asientos borrados={borrados})"
        )
    except Exception as exc:  # noqa: BLE001
        print(f"{tipo}: FALLO inferencia -> {str(exc)[:110]} (asientos borrados={borrados})")

# 3. re-contabilizar lo que quedo pendiente (los representantes des-contabilizados)
res = svc.ejecutar_integracion_completa()
# 4. aprobar los BORRADOR de 2026-11
r = svc.aprobar_asientos_del_mes("2026-11", aprobado_por=perfil, confirmar=True)
print(f"Re-contabilizados y aprobados: aprobados={r['aprobados']} fallidos={len(r['fallidos'])}")

print("\nPlantillas activas (Motor Fase 3):")
for p in PlantillaContable.objects.filter(activo=True, tipo_transaccion__isnull=False).order_by(
    "tipo_transaccion"
):
    lineas = list(p.lineas.values_list("origen_valor", "naturaleza", "cuenta_contable__codigo"))
    print(f"  {p.tipo_transaccion} [{p.clase}] id={p.id}: {lineas}")
print(
    "Asientos:",
    AsientoContable.objects.filter(estado="APROBADO").count(),
    "APROBADO,",
    AsientoContable.objects.filter(estado="BORRADOR").count(),
    "BORRADOR",
)
