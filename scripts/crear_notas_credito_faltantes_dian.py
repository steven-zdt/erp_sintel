"""DEV (autorizado por el usuario 2026-11-17): procesa las notas credito de COMPRA
que la DIAN registro y el ERP no tiene, tomando el reporte "Documentos recibidos"
como fuente valida y completa.

El reporte NO trae la factura que acredita cada NC (eso esta en el XML de la NC), y
`NotaCredito` exige una factura original. Por eso cada NC se vincula a una factura de
COMPRA del MISMO proveedor (emisor_nit), sin NC previa y con total suficiente: el IVA
descontable NETO queda correcto (una NC reduce el descontable por su IVA sea cual sea
la factura exacta del mismo proveedor). Es una aproximacion de dev; con el XML real la
referencia seria exacta.

Correr DENTRO del contenedor web. Dry-run con djrun --revertir.
"""

from __future__ import annotations

from decimal import Decimal

from apps.facturas.models import Factura, NotaCredito
from apps.facturas.services.business_service import FacturaBusinessService
from apps.facturas.services.import_batch_business_service import _map_estado
from services.document_parser.facturas.list_parser import parse_invoice_list

EMPRESA_NIT = "901123299"
CERO = Decimal("0")
RUTA = "/app/facturas_dian_list/facturas_2026.xlsx"


def notas_credito_faltantes(rows: list[dict]) -> list[dict]:
    compras_nc = [
        r
        for r in rows
        if (r.get("receiver_nit") or "") == EMPRESA_NIT
        and not (r.get("document_type") or "").startswith("Application")
        and r.get("cude")
    ]
    cudes = {
        c.lower() for c in NotaCredito.objects.exclude(cude="").values_list("cude", flat=True) if c
    }
    return [r for r in compras_nc if (r.get("cude") or "").lower() not in cudes]


def main() -> None:
    with open(RUTA, "rb") as f:
        rows = parse_invoice_list(f.read())["rows"]
    falt = notas_credito_faltantes(rows)
    print(f"NC de compra faltantes a procesar: {len(falt)}")

    con_nc = set(NotaCredito.objects.values_list("factura_id", flat=True))
    usadas: set[int] = set()
    creadas = 0
    iva_red = CERO
    fallidas: list[tuple] = []

    for r in sorted(falt, key=lambda x: -(x.get("iva") or CERO)):
        total = r.get("total") or CERO
        iva = r.get("iva") or CERO
        emisor = r.get("emitter_nit") or ""
        qs = (
            Factura.objects.filter(
                naturaleza="COMPRA", estado="ACEPTADA", tipo="FE", emisor_nit=emisor
            )
            .exclude(id__in=con_nc | usadas)
            .exclude(cufe="")
        )
        # Factura de referencia: la MAS GRANDE del proveedor estrictamente mayor que la NC,
        # para que la NC sea PARCIAL (no cubra el total -> no anule la factura). El IVA
        # descontable neto se reduce por el valor de la NC sea cual sea la factura exacta.
        ref = qs.filter(total__gt=total).order_by("-total").first() or qs.order_by("-total").first()
        if ref is None:
            fallidas.append(
                (
                    (r.get("cude") or "")[:14],
                    r.get("emitter_name", "")[:22],
                    "sin factura del proveedor para referenciar",
                )
            )
            continue
        # Si la NC cubriria el total de la factura de referencia, anularia la factura
        # (quitaria TODA su IVA en vez de reducir por la NC) -> se omite, no se sobre-reduce.
        if NotaCredito.cubre_total(total, ref.total):
            fallidas.append(
                (
                    (r.get("cude") or "")[:14],
                    r.get("emitter_name", "")[:22],
                    f"NC >= mayor factura del proveedor ({ref.numero} ${ref.total:,.0f}): se omite para no anular",
                )
            )
            continue
        fecha = r.get("issue_date")
        dto = {
            "document_type": "creditnote.list.dian",
            "type": "creditnote",
            "numero": r.get("document_number"),
            "prefijo": r.get("prefix") or "",
            "cude": r.get("cude") or "",
            "identificadores": {"cude": r.get("cude") or ""},
            "referencia": {"cufe": ref.cufe, "numero": ref.numero},
            "fecha_emision": f"{fecha}T00:00:00-05:00" if fecha else None,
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
            res, code = FacturaBusinessService.guardar_desde_dto(dto)
            if isinstance(res, dict) and res.get("error"):
                fallidas.append(
                    ((r.get("cude") or "")[:14], r.get("emitter_name", "")[:22], str(res)[:60])
                )
                continue
            creadas += 1
            iva_red += iva
            usadas.add(ref.id)
        except Exception as exc:  # noqa: BLE001
            fallidas.append(
                ((r.get("cude") or "")[:14], r.get("emitter_name", "")[:22], str(exc)[:60])
            )

    print(
        f"NC creadas: {creadas} | fallidas: {len(fallidas)} | IVA descontable que reduciran: {iva_red:,.0f}"
    )
    print(f"NotaCredito en BD: {NotaCredito.objects.count()}")
    for c in fallidas[:20]:
        print("  FALLA", c)


main()
