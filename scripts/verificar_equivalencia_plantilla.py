"""Verifica equivalencia (SOLO LECTURA, sin persistir) entre los DOS caminos del Contabilizador para
cada FACTURA de venta/compra 2026: el camino clasico (`_movimientos_desde_lineas`, extractor+resolver) y
el camino de PlantillaContable (gate Fase 3 acotada). Ambos sobre el MISMO DTO actual, de modo que la
comparacion aisla el cambio de motor (no el estado del asiento almacenado, que puede estar desfasado).

Imprime un resumen y, si hay divergencias, el detalle por factura (cuentas, debe, haber).

Uso (dentro del contenedor web, BD real del stack):
    docker compose exec -T web python scripts/djrun.py scripts/verificar_equivalencia_plantilla.py
"""

from collections import defaultdict
from decimal import Decimal

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.integracion.plantilla_builder import (
    construir_movimientos_desde_plantilla,
    plantilla_motor_para_factura,
)
from apps.contabilidad.services.selectors import PlantillaContableSelector
from apps.facturas.models import Factura


def _firma(movimientos):
    """{cuenta_codigo: (debe, haber)} sumando por cuenta (orden-insensible)."""
    agg = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    for m in movimientos:
        agg[m.cuenta_codigo][0] += Decimal(str(m.debe or 0))
        agg[m.cuenta_codigo][1] += Decimal(str(m.haber or 0))
    return {
        cc: (d.quantize(Decimal("0.01")), h.quantize(Decimal("0.01"))) for cc, (d, h) in agg.items()
    }


def _cuadra(movs):
    d = sum((Decimal(str(m.debe or 0)) for m in movs), Decimal("0"))
    h = sum((Decimal(str(m.haber or 0)) for m in movs), Decimal("0"))
    return d.quantize(Decimal("0.01")) == h.quantize(Decimal("0.01"))


def main():
    ext = ExtractorFacturas()
    cont = Contabilizador()

    # Mismas exclusiones que ExtractorFacturas.extraer_pendientes: las facturas en $0 (y las
    # DIAN_LISTADO sin subtotal) no se contabilizan por ningun camino, no son comparables.
    facturas = (
        Factura.objects.filter(
            fecha_emision__year=2026,
            naturaleza__in=["VENTA", "COMPRA"],
        )
        .exclude(total=0, subtotal=0)
        .exclude(source_system="DIAN_LISTADO", subtotal=0)
        .order_by("fecha_emision", "id")
    )

    total = 0
    gated = 0
    sin_gate = 0
    equivalentes = 0
    descuadra_plantilla = 0
    divergentes = []

    for f in facturas:
        total += 1
        try:
            dto = ext._mapear_factura_a_dto(f, {}, {})
        except Exception as e:
            print(f"[SKIP] {f.naturaleza} {f.numero}: no se pudo mapear DTO: {e}")
            continue

        motor = plantilla_motor_para_factura(dto)
        if not motor:
            sin_gate += 1
            continue
        plantilla = PlantillaContableSelector.obtener_motor_plantilla(motor)
        if plantilla is None or not list(plantilla.lineas.all()):
            sin_gate += 1
            continue
        gated += 1

        movs_ext, _, _ = cont._movimientos_desde_lineas(dto)
        movs_pl, debe_p, haber_p = construir_movimientos_desde_plantilla(
            dto, plantilla, cont.resolver
        )

        if debe_p.quantize(Decimal("0.01")) != haber_p.quantize(Decimal("0.01")):
            descuadra_plantilla += 1

        firma_ext = _firma(movs_ext)
        firma_pl = _firma(movs_pl)
        if firma_ext == firma_pl and _cuadra(movs_pl):
            equivalentes += 1
        else:
            divergentes.append((f.numero, f.naturaleza, firma_ext, firma_pl))

    print("=" * 72)
    print("EQUIVALENCIA plantilla-path vs extractor-path (mismo DTO) — Facturas VENTA/COMPRA 2026")
    print("=" * 72)
    print(f"Facturas VENTA/COMPRA 2026:          {total}")
    print(f"  entran al gate de plantilla:       {gated}")
    print(f"  no entran al gate:                 {sin_gate}")
    print(f"  EQUIVALENTES:                      {equivalentes}")
    print(f"  plantilla DESCUADRA:               {descuadra_plantilla}")
    print(f"  DIVERGENTES:                       {len(divergentes)}")
    print("=" * 72)

    for numero, nat, ext_f, pl_f in divergentes[:40]:
        print(f"\n[DIVERGENTE] {nat} {numero}")
        for cc in sorted(set(ext_f) | set(pl_f)):
            e = ext_f.get(cc)
            p = pl_f.get(cc)
            marca = "" if e == p else "  <<< DIFF"
            print(f"   {cc}: extractor={e}  plantilla={p}{marca}")
    if len(divergentes) > 40:
        print(f"\n... y {len(divergentes) - 40} divergentes mas.")

    print(
        "\nRESULTADO:",
        "0 DIVERGENCIAS — OK" if not divergentes else f"{len(divergentes)} DIVERGENCIAS",
    )


main()
