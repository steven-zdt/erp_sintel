"""DEV: procesa las notas credito de COMPRA del listado DIAN que CANCELAN una factura
completa (su monto cubre el total de la factura). Flujo correcto:
  1. Empareja la NC con la factura del mismo proveedor de total MAS CERCANO (la que cancela).
  2. Crea la NC (guardar_desde_dto) -> la factura queda ANULADA.
  3. Reversa el asiento de esa factura (Contabilizador.reversar_asiento) -> su IVA sale de
     los libros; aprueba la reversion.
Asi la reduccion del IVA descontable SI llega a la contabilidad. Correr dentro del
contenedor web; dry-run con djrun --revertir.
"""

from __future__ import annotations

from decimal import Decimal

from django.db.models import Sum

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.facturas.models import Factura, NotaCredito
from apps.facturas.services.business_service import FacturaBusinessService
from apps.facturas.services.import_batch_business_service import _map_estado
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.usuarios.models import User
from services.document_parser.facturas.list_parser import parse_invoice_list

EMPRESA_NIT = "901123299"
CERO = Decimal("0")
RUTA = "/app/facturas_dian_list/facturas_2026.xlsx"

admin = User.objects.filter(rol="ADMIN").order_by("-is_superuser", "id").first()
perfil = PerfilCRUDService.perfil_de(admin)
contab = Contabilizador()
svc = ContabilidadBusinessService()


def iva_desc_neto() -> Decimal:
    agg = MovimientoContable.objects.filter(
        cuenta_codigo="240802", asiento__estado="APROBADO", asiento__fecha__year=2026
    ).aggregate(d=Sum("debe"), h=Sum("haber"))
    return (agg["d"] or CERO) - (agg["h"] or CERO)


with open(RUTA, "rb") as f:
    rows = parse_invoice_list(f.read())["rows"]

cudes = {
    c.lower() for c in NotaCredito.objects.exclude(cude="").values_list("cude", flat=True) if c
}
nc_rows = [
    r
    for r in rows
    if (r.get("receiver_nit") or "") == EMPRESA_NIT
    and not (r.get("document_type") or "").startswith("Application")
    and r.get("cude")
    and (r.get("cude") or "").lower() not in cudes
]

print("NC de compra aun faltantes:", len(nc_rows))
print("IVA descontable neto 2026 (antes):", f"{iva_desc_neto():,.0f}")

for r in nc_rows:
    total = r.get("total") or CERO
    iva = r.get("iva") or CERO
    emisor = r.get("emitter_nit") or ""
    # factura del proveedor de total MAS CERCANO a la NC (la que cancela), SIN NC previa
    # (si ya tiene una NC, reversarla seria doble conteo -> se deja al contador).
    con_nc = set(NotaCredito.objects.values_list("factura_id", flat=True))
    cand = list(
        Factura.objects.filter(naturaleza="COMPRA", estado="ACEPTADA", tipo="FE", emisor_nit=emisor)
        .exclude(cufe="")
        .exclude(id__in=con_nc)
    )
    if not cand:
        print(
            f"  {r.get('emitter_name', '')[:20]}: sin factura limpia del proveedor "
            "(todas ya tienen NC) -> al contador"
        )
        continue
    ref = min(cand, key=lambda f: abs((f.total or CERO) - total))
    asiento = AsientoContable.objects.filter(
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id=ref.id,
        estado="APROBADO",
        documento_origen_reversado=False,
    ).first()
    dto = {
        "document_type": "creditnote.list.dian",
        "type": "creditnote",
        "numero": r.get("document_number"),
        "prefijo": r.get("prefix") or "",
        "cude": r.get("cude") or "",
        "identificadores": {"cude": r.get("cude") or ""},
        "referencia": {"cufe": ref.cufe, "numero": ref.numero},
        "fecha_emision": f"{r['issue_date']}T00:00:00-05:00" if r.get("issue_date") else None,
        "estado": _map_estado(r.get("status")),
        "emisor": {"nit": emisor, "razon_social": r.get("emitter_name") or ""},
        "receptor": {
            "nit": r.get("receiver_nit") or "",
            "razon_social": r.get("receiver_name") or "",
        },
        "totales": {"subtotal": str(total - iva), "impuestos": str(iva), "total": str(total)},
        "source_system": Factura.SourceSystem.DIAN_LISTADO,
    }
    try:
        FacturaBusinessService.guardar_desde_dto(dto)
    except Exception as exc:  # noqa: BLE001
        print(f"  {r.get('emitter_name', '')[:20]}: FALLO crear NC -> {str(exc)[:70]}")
        continue
    # Solo reversar si la NC realmente ANULO la factura (si no, no se toca el asiento).
    ref.refresh_from_db()
    if ref.estado != "ANULADA":
        print(f"  {r.get('emitter_name', '')[:20]}: NC no anulo {ref.numero} -> al contador")
        continue
    # reversar el asiento de la factura anulada
    if asiento:
        rev = contab.reversar_asiento(asiento)
        svc.aprobar_asiento(rev.id, aprobado_por=perfil)
        print(
            f"  {r.get('emitter_name', '')[:20]}: NC -> anula {ref.numero} (${ref.total:,.0f}, IVA ${ref.impuestos:,.0f}); asiento reversado y aprobado"
        )
    else:
        print(
            f"  {r.get('emitter_name', '')[:20]}: NC -> anula {ref.numero} pero SIN asiento previo (nada que reversar)"
        )

print("IVA descontable neto 2026 (despues):", f"{iva_desc_neto():,.0f}")
print(
    "Asientos:",
    AsientoContable.objects.filter(estado="APROBADO").count(),
    "APROBADO,",
    AsientoContable.objects.filter(estado="BORRADOR").count(),
    "BORRADOR",
)
