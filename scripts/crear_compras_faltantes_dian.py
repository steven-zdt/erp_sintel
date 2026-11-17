"""Crea en el ERP las facturas/NC de COMPRA que la DIAN registro y el ERP no tiene,
tomando el IVA del reporte oficial "Documentos recibidos" (para proveedores que no
enviaron el XML). Ver AUDITORIA_CONTABILIDAD_DIAN_2026.md (H1).

- Usa el SSoT de creacion `FacturaBusinessService.guardar_desde_dto` (mismo que el
  flujo "Importar Listado DIAN"), con `source_system=DIAN_LISTADO`.
- A diferencia del `_build_minimal_dto` generico, SI lleva el IVA del listado:
  totales = {subtotal = total - iva, impuestos = iva, total}. El IVA es dato oficial
  de la DIAN (no inventado). La descontabilidad legal la valida el contador aparte.
- Solo COMPRAS (receptor = empresa), excluye los "Application response" (acuses) y lo
  que ya esta en el ERP (match por CUFE -> Factura.cufe y CUDE -> NotaCredito.cude).
- Notas credito: document_type=creditnote -> Factura tipo NC (la liquidacion las resta).

Correr DENTRO del contenedor web (la BD real es la del stack Docker). Dry-run con djrun:
    docker compose ... exec -T web python scripts/djrun.py --revertir scripts/crear_compras_faltantes_dian.py
Real (sin --revertir), con respaldo previo.
"""

from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal

from apps.empresa.services.liquidacion_dian import liquidacion_periodo
from apps.facturas.models import Factura, NotaCredito
from apps.facturas.services.business_service import FacturaBusinessService
from apps.facturas.services.import_batch_business_service import _map_estado
from services.document_parser.facturas.list_parser import parse_invoice_list

EMPRESA_NIT = "901123299"
CERO = Decimal("0")


def _faltantes(rows: list[dict]) -> list[dict]:
    compras = [
        r
        for r in rows
        if (r.get("receiver_nit") or "") == EMPRESA_NIT
        and not (r.get("document_type") or "").startswith("Application")
    ]
    cufes = {
        c.lower() for c in Factura.objects.exclude(cufe="").values_list("cufe", flat=True) if c
    }
    cudes = {
        c.lower() for c in NotaCredito.objects.exclude(cude="").values_list("cude", flat=True) if c
    }

    def ya_esta(r: dict) -> bool:
        c = (r.get("cufe") or "").lower()
        d = (r.get("cude") or "").lower()
        return (bool(c) and c in cufes) or (bool(d) and d in cudes)

    return compras, [r for r in compras if not ya_esta(r)]


def _dto(r: dict) -> dict:
    total = r.get("total") or CERO
    iva = r.get("iva") or CERO
    subtotal = total - iva
    es_nc = bool(r.get("cude"))
    fecha = r.get("issue_date")
    return {
        "document_type": "creditnote.list.dian" if es_nc else "invoice.list.dian",
        "type": "creditnote" if es_nc else "invoice",
        "numero": r.get("document_number"),
        "prefijo": r.get("prefix") or "",
        "identificadores": {"cufe": r.get("cufe") or "", "cude": r.get("cude") or ""},
        "cufe": r.get("cufe") or "",
        "cude": r.get("cude") or "",
        "fecha_emision": f"{fecha}T00:00:00-05:00" if fecha else None,
        "estado": _map_estado(r.get("status")),
        "emisor": {
            "nit": r.get("emitter_nit") or "",
            "razon_social": r.get("emitter_name") or "",
        },
        "receptor": {
            "nit": r.get("receiver_nit") or "",
            "razon_social": r.get("receiver_name") or "",
        },
        "totales": {"subtotal": str(subtotal), "impuestos": str(iva), "total": str(total)},
        "source_system": Factura.SourceSystem.DIAN_LISTADO,
    }


def main() -> None:
    ruta = sys.argv[1] if len(sys.argv) > 1 else "/app/facturas_dian_list/facturas_2026.xlsx"
    with open(ruta, "rb") as f:
        rows = parse_invoice_list(f.read())["rows"]
    compras, falt = _faltantes(rows)
    fe = [r for r in falt if not r.get("cude")]
    nc = [r for r in falt if r.get("cude")]
    print(f"Archivo: {ruta}")
    print(
        f"Compras DIAN (sin acuses): {len(compras)} | faltantes a crear: {len(falt)} "
        f"(FE/ND {len(fe)}, NC {len(nc)})"
    )

    ini, fin = date(2026, 1, 1), date(2026, 12, 31)
    desc_antes = liquidacion_periodo(ini, fin)["iva"]["descontable_candidato"]

    # Solo se crean FE/ND. Las notas credito (cude) NO se crean desde el listado:
    # el reporte no dice QUE factura acreditan, y guardar_desde_dto sin esa referencia
    # no las registra como NC (el dry-run mostro 0 Factura tipo NC / 0 NotaCredito).
    # Omitirlas sobre-estima el IVA descontable en su monto -> se reportan aparte para
    # que el contador aplique la reduccion. Ver AUDITORIA_CONTABILIDAD_DIAN_2026.md.
    iva_nc_omitido = sum((r.get("iva") or CERO) for r in nc)

    antes = Factura.objects.count()
    creadas = 0
    iva_cap = CERO
    fallidas: list[tuple] = []
    for r in fe:
        try:
            FacturaBusinessService.guardar_desde_dto(_dto(r))
            creadas += 1
            iva_cap += r.get("iva") or CERO
        except Exception as exc:  # noqa: BLE001 -- se reporta por fila, no se traga en silencio
            codigo = (r.get("cufe") or r.get("document_number") or "")[:18]
            fallidas.append((codigo, (r.get("emitter_name") or "")[:24], str(exc)[:90]))
    despues = Factura.objects.count()
    desc_despues = liquidacion_periodo(ini, fin)["iva"]["descontable_candidato"]
    nc_fact = Factura.objects.filter(
        source_system=Factura.SourceSystem.DIAN_LISTADO, tipo=Factura.TipoFactura.NC
    ).count()
    nc_mod = NotaCredito.objects.filter(
        factura__source_system=Factura.SourceSystem.DIAN_LISTADO
    ).count()

    print(f"\nFacturas en BD: {antes} -> {despues} (delta {despues - antes})")
    print(f"FE/ND creadas OK: {creadas} | fallidas: {len(fallidas)}")
    print(f"IVA descontable capturado (FE/ND): {iva_cap:,.0f}")
    print(
        f"IVA descontable de la LIQUIDACION 2026: {desc_antes:,.0f} -> {desc_despues:,.0f} "
        f"(delta {desc_despues - desc_antes:,.0f})"
    )
    print(
        f"NOTAS CREDITO NO creadas (requieren su factura de referencia): {len(nc)} "
        f"| IVA a reducir pendiente para el contador: {iva_nc_omitido:,.0f}"
    )
    print(f"(control) Factura tipo NC DIAN_LISTADO: {nc_fact} | NotaCredito modelo: {nc_mod}")
    for c in fallidas[:30]:
        print("  FALLA", c)


main()
