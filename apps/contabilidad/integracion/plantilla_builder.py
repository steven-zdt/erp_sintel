"""Motor de estructura por PlantillaContable para facturas de VENTA/COMPRA (Fase 3 completa, acotada).

El Contabilizador del Modelo Pull arma los asientos desde las `lineas` del DTO que emiten los
extractores. Para las FACTURAS de venta y compra (solo esas) este modulo permite que la estructura
del asiento (que lineas, con que cuenta y naturaleza) la defina una `PlantillaContable` activa,
editable en la UI, en vez de estar fija en el extractor.

Alcance deliberado (decision del usuario 2026-11-18): SOLO `facturas.Factura` con tipo
VENTA_FACTURA/COMPRA_GASTO. Gastos (DocumentoSoporte, tambien COMPRA_GASTO), notas credito, pagos,
cobros, nomina e inventario NO pasan por aqui: el modelo LineaPlantilla (origen_valor acotado) no
expresa su estructura, y seguirian por el camino de `lineas` del extractor.

Los montos salen de las MISMAS `lineas` del extractor (via _CONCEPTO_A_ORIGEN), no de
subtotal/total del DTO (el extractor de facturas no los puebla). Asi la plantilla produce los
mismos importes que el extractor; lo que la plantilla aporta es la cuenta y la naturaleza por
origen_valor. La cuenta de la plantilla ya coincide con la que hoy resuelve el resolver
(Fase 3-safe), de modo que una plantilla completa reproduce el asiento actual (verificado por
scripts/verificar_equivalencia_plantilla.py antes de activar).
"""

from collections import defaultdict
from decimal import Decimal

from ..models import MovimientoContable
from .excepciones import ConfiguracionContableIncompleteError

# Mapa origen_valor (= tipo de la linea de plantilla) -> columna estructurada de MovimientoContable.
# Identico al de contabilizador.py; se centraliza aqui para que ambos caminos pueblen igual.
_IMPUESTO_A_COLUMNA = {
    "IVA_GENERADO": "iva_generado",
    "IVA_DESCONTABLE": "iva_descontable",
    "RETEFUENTE": "retefuente",
    "RETEICA": "reteica",
}

# Solo facturas de venta/compra. (COMPRA_GASTO lo emiten TANTO facturas de compra COMO gastos: por eso
# el gate exige ademas app_label=facturas/modelo=Factura — ver plantilla_motor_para_factura.)
_FACTURA_TIPO_A_MOTOR = {
    "VENTA_FACTURA": "VENTA",
    "COMPRA_GASTO": "COMPRA",
}

# Lineas del extractor que NO son estructura de plantilla sino ajuste al peso (_ajustar_redondeo):
# se emiten tal cual (con la cuenta que resuelve el resolver), igual que el camino clasico, para que
# el asiento de plantilla cuadre exactamente como el del extractor.
_CONCEPTOS_PASSTHROUGH = frozenset({"AJUSTE_REDONDEO_GASTO", "AJUSTE_REDONDEO_INGRESO"})

# Concepto de LineaTransaccion (extractor de facturas) -> origen_valor de LineaPlantilla.
_CONCEPTO_A_ORIGEN = {
    "INGRESO_PRINCIPAL": "SALDO_BASE",
    "GASTO_GENERAL": "SALDO_BASE",
    "IVA_GENERADO": "IVA_GENERADO",
    "IVA_DESCONTABLE": "IVA_DESCONTABLE",
    "RETEFUENTE": "RETEFUENTE",
    "RETEICA": "RETEICA",
    "RETEIVA": "RETEIVA",
    "CXC_CLIENTES": "TOTAL_DOCUMENTO",
    "PASIVO_COMPRA_GASTO": "TOTAL_DOCUMENTO",
}


def campos_estructurados(origen_valor: str, valor) -> dict:
    """Columnas estructuradas del movimiento segun el origen_valor (valores tributarios reales)."""
    columna = _IMPUESTO_A_COLUMNA.get(origen_valor)
    if not columna:
        return {}
    return {columna: valor}


def plantilla_motor_para_factura(transaccion) -> str | None:
    """Devuelve VENTA/COMPRA si la transaccion es una FACTURA de venta/compra; si no, None.

    Exige app_label=facturas y modelo=Factura para no capturar gastos (que tambien usan
    COMPRA_GASTO), notas, pagos ni cobros.
    """
    origen = transaccion.documento_origen
    if (
        getattr(origen, "app_label", None) != "facturas"
        or getattr(origen, "modelo", None) != "Factura"
    ):
        return None
    tipo = transaccion.tipo.value if hasattr(transaccion.tipo, "value") else str(transaccion.tipo)
    return _FACTURA_TIPO_A_MOTOR.get(tipo)


def bases_iva_por_origen(transaccion) -> dict:
    """Base gravable del IVA por origen_valor, si el extractor la trae (linea.subtotal: factura AIU)."""
    bases: dict = defaultdict(lambda: Decimal("0"))
    for linea in transaccion.lineas:
        origen = _CONCEPTO_A_ORIGEN.get(linea.concepto)
        base = getattr(linea, "subtotal", None)
        if origen in ("IVA_GENERADO", "IVA_DESCONTABLE") and base:
            bases[origen] += Decimal(str(base))
    return bases


def montos_por_origen(transaccion) -> dict:
    """Suma el monto de las lineas del DTO por origen_valor (SALDO_BASE, IVA_*, RETE*, TOTAL_DOCUMENTO)."""
    montos: dict = defaultdict(lambda: Decimal("0"))
    for linea in transaccion.lineas:
        origen = _CONCEPTO_A_ORIGEN.get(linea.concepto)
        if origen:
            montos[origen] += Decimal(str(linea.monto))
    return montos


def _verificar_cobertura(transaccion, plantilla) -> None:
    """Sin certeza no se contabiliza: si la plantilla no cubre un importe del documento, falla.

    Una plantilla activa incompleta (p. ej. editada en la UI sin la linea de RETEFUENTE) haria
    perder ese importe. En vez de dejarlo a la validacion de cuadre (mensaje generico), se rechaza
    con un mensaje claro; el extractor lo registra como error y el documento queda pendiente,
    igual que cuando falta una ReglaContable.
    """
    origenes_plantilla = {lp.origen_valor for lp in plantilla.lineas.all()}
    numero = getattr(transaccion.documento_origen, "numero", "")
    for linea in transaccion.lineas:
        if Decimal(str(linea.monto)) <= Decimal("0") or linea.concepto in _CONCEPTOS_PASSTHROUGH:
            continue
        origen = _CONCEPTO_A_ORIGEN.get(linea.concepto)
        if origen is None:
            raise ConfiguracionContableIncompleteError(
                f"{numero}: el concepto {linea.concepto} no tiene equivalente en la PlantillaContable "
                f"(origen_valor); no se contabiliza por plantilla."
            )
        if origen not in origenes_plantilla:
            raise ConfiguracionContableIncompleteError(
                f"{numero}: la PlantillaContable '{plantilla.nombre}' ({plantilla.tipo_transaccion}) "
                f"no tiene linea para {origen} (monto {linea.monto}); complete la plantilla."
            )


def construir_movimientos_desde_plantilla(transaccion, plantilla, resolver):
    """Construye los MovimientoContable (sin persistir) de una factura VENTA/COMPRA desde la plantilla.

    Un movimiento por LineaPlantilla cuyo origen_valor tenga monto > 0 (las de valor 0 se omiten,
    igual que el extractor no emite lineas de retencion/IVA inexistentes). Puebla las columnas
    estructuradas por origen_valor. La linea de ajuste al peso (si el extractor la agrego) se pasa
    tal cual, con la cuenta del `resolver`, para que el asiento cuadre identico al del extractor.

    Returns: (movimientos, debe_total, haber_total).
    """
    _verificar_cobertura(transaccion, plantilla)
    montos = montos_por_origen(transaccion)
    bases_iva = bases_iva_por_origen(transaccion)
    tercero = getattr(transaccion, "tercero", None)
    nit = tercero.nit if tercero else None
    razon = tercero.razon_social if tercero else None
    tipo_value = (
        transaccion.tipo.value if hasattr(transaccion.tipo, "value") else str(transaccion.tipo)
    )
    movimientos = []
    debe_total = Decimal("0")
    haber_total = Decimal("0")

    for linea in sorted(plantilla.lineas.all(), key=lambda lp: lp.orden):
        bruto = montos.get(linea.origen_valor, Decimal("0"))
        if bruto <= Decimal("0"):
            continue
        valor = (bruto * (linea.porcentaje_aplicar or Decimal("100")) / Decimal("100")).quantize(
            Decimal("0.01")
        )
        if valor <= Decimal("0"):
            continue

        debe = valor if linea.naturaleza == "DEBE" else Decimal("0")
        haber = valor if linea.naturaleza == "HABER" else Decimal("0")

        movimientos.append(
            MovimientoContable(
                cuenta_codigo=linea.cuenta_contable.codigo,
                descripcion=linea.descripcion or linea.origen_valor,
                debe=debe,
                haber=haber,
                tercero_nit=nit,
                tercero_razon_social=razon,
                **campos_estructurados(linea.origen_valor, valor),
                **(
                    {"base_iva": bases_iva[linea.origen_valor]}
                    if bases_iva.get(linea.origen_valor)
                    else {}
                ),
            )
        )
        debe_total += debe
        haber_total += haber

    # Ajuste al peso (si lo hay): tal cual lo emitio el extractor, con cuenta del resolver.
    for linea in transaccion.lineas:
        if linea.concepto not in _CONCEPTOS_PASSTHROUGH or Decimal(str(linea.monto)) <= Decimal(
            "0"
        ):
            continue
        cuenta_codigo = resolver.resolver_cuenta(linea.concepto, tipo_value, lado=linea.lado)
        debe = Decimal(str(linea.monto)) if linea.lado == "DEBE" else Decimal("0")
        haber = Decimal(str(linea.monto)) if linea.lado == "HABER" else Decimal("0")
        movimientos.append(
            MovimientoContable(
                cuenta_codigo=cuenta_codigo,
                descripcion=linea.concepto,
                debe=debe,
                haber=haber,
                tercero_nit=nit,
                tercero_razon_social=razon,
            )
        )
        debe_total += debe
        haber_total += haber

    return movimientos, debe_total, haber_total
