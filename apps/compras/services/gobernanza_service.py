"""
Gobernanza de compras: la plantilla de la Solicitud de Compra / Orden de Compra define como se calculan sus
totales (IVA por defecto, descuento, retenciones) y que reglas debe cumplir.

El documento guarda una copia de las reglas con las que se creo (`plantilla_snapshot`): editar la
plantilla despues no cambia documentos ya hechos. Un documento sin copia (historico) usa las reglas
de su plantilla actual o, sin plantilla, las de siempre.
"""

from decimal import ROUND_HALF_UP, Decimal

from rest_framework.exceptions import ValidationError

from apps.compras.services.plantilla_parametros import ReglasCompra

_TWO = Decimal("0.01")
SIN_PLANTILLA = "Valores por defecto del sistema"


def _redondear(valor: Decimal) -> Decimal:
    return valor.quantize(_TWO, rounding=ROUND_HALF_UP)


def snapshot(plantilla, reglas: ReglasCompra | None = None) -> dict:
    """Copia inmutable de la regla usada (se guarda con el documento)."""
    reglas = reglas or ReglasCompra(plantilla.parametros if plantilla else None)
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "tipo_documento": plantilla.tipo_documento if plantilla else None,
        "parametros": reglas.datos,
    }


def reglas_del_documento(documento) -> ReglasCompra:
    """Reglas con las que se calcula un documento ya creado: su copia, o la de su plantilla."""
    copia = getattr(documento, "plantilla_snapshot", None)
    if copia:
        return ReglasCompra(copia.get("parametros"))
    plantilla = getattr(documento, "plantilla", None)
    return ReglasCompra(plantilla.parametros if plantilla else None)


class GobernanzaCompra:
    """Aplica las reglas de una plantilla a las lineas y a los totales de un documento."""

    @staticmethod
    def aplicar_iva_defecto(
        reglas: ReglasCompra, items: list[dict], clave: str = "porcentaje_iva"
    ) -> list[dict]:
        """Copia de las lineas con el IVA por defecto en las que no traen el suyo. Rechaza el IVA
        si la plantilla no lo admite."""
        defecto = reglas.dec("calculo", "iva_defecto_pct")
        resultado = []
        for item in items:
            item = dict(item)
            if item.get(clave) in (None, ""):
                item[clave] = defecto
            resultado.append(item)
        if not reglas.flag("calculo", "iva_permitido") and any(
            Decimal(str(i.get(clave) or 0)) > 0 for i in resultado
        ):
            raise ValidationError({"items": "Esta plantilla no admite IVA en las líneas."})
        return resultado

    @staticmethod
    def calcular(reglas: ReglasCompra, subtotal: Decimal, iva: Decimal, descuento=None) -> dict:
        """Totales del documento bajo las reglas. `subtotal` e `iva` son la suma de las lineas;
        `descuento` es un valor (None = el descuento por defecto de la plantilla). El descuento
        reduce la base del IVA y de las retenciones.

        Devuelve descuento, impuestos, retefuente, reteica, reteiva, total (base + IVA) y
        total_a_pagar (total - retenciones)."""
        subtotal = Decimal(str(subtotal))
        iva = Decimal(str(iva))
        if descuento is None:
            descuento = subtotal * reglas.dec("calculo", "descuento_defecto_pct") / 100
        descuento = _redondear(Decimal(str(descuento)))
        errores = {}
        if descuento < 0:
            errores["descuento"] = "El descuento no puede ser negativo."
        elif descuento > 0 and not reglas.flag("calculo", "descuento_permitido"):
            errores["descuento"] = "Esta plantilla no admite descuento."
        elif descuento > subtotal:
            errores["descuento"] = "El descuento no puede superar el subtotal."
        else:
            tope = reglas.dec("calculo", "descuento_max_pct")
            if descuento > _redondear(subtotal * tope / 100):
                errores["descuento"] = f"El descuento supera el {tope:g} % que admite la plantilla."
        if errores:
            raise ValidationError(errores)

        base = subtotal - descuento
        impuestos = _redondear(iva * base / subtotal) if subtotal > 0 else Decimal("0.00")
        retefuente = Decimal("0.00")
        if base >= reglas.dec("retenciones", "retefuente_base_minima"):
            retefuente = _redondear(base * reglas.dec("retenciones", "retefuente_pct") / 100)
        reteica = _redondear(base * reglas.dec("retenciones", "reteica_pct") / 100)
        reteiva = _redondear(impuestos * reglas.dec("retenciones", "reteiva_pct") / 100)
        total = _redondear(base + impuestos)
        return {
            "descuento": descuento,
            "impuestos": impuestos,
            "retefuente": retefuente,
            "reteica": reteica,
            "reteiva": reteiva,
            "total": total,
            "total_a_pagar": _redondear(total - retefuente - reteica - reteiva),
        }

    @staticmethod
    def validar_reglas(
        reglas: ReglasCompra,
        *,
        total: Decimal,
        proyecto=None,
        justificacion=None,
        requisicion=False,
    ) -> None:
        """Rechaza el documento que no cumple las reglas de la plantilla."""
        errores = {}
        maximo = reglas.dec("reglas", "monto_maximo")
        if maximo > 0 and total > maximo:
            errores["total"] = f"El total supera el máximo de la plantilla (${maximo:,.0f})."
        if reglas.flag("reglas", "proyecto_obligatorio") and not proyecto:
            errores["proyecto"] = "La plantilla exige un proyecto."
        if (
            requisicion
            and reglas.flag("reglas", "justificacion_obligatoria")
            and not (justificacion or "").strip()
        ):
            errores["justificacion"] = "La plantilla exige una justificación."
        if errores:
            raise ValidationError(errores)
