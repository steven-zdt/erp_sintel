"""
Plantillas de gobernanza de gasto: seleccion de la regla aplicable a un tipo de gasto, versionado,
copia historica en cada documento y validacion de lo que el gasto debe traer.

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import ValidationError

from apps.gastos.choices.ambito_plantilla import AMBITO_GENERAL
from apps.gastos.models import PlantillaGasto
from apps.gastos.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasGasto,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaGastoSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaGasto.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaGasto.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaGasto.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(categoria: str | None = None, plantilla_uuid=None):
    """(plantilla | None, ReglasGasto) que aplican a un gasto.

    Orden: la plantilla pedida explicitamente > la vigente del tipo de gasto > la vigente general >
    los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaGastoSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasGasto(plantilla.parametros)
    propia = categoria and PlantillaGastoSelector.activa(categoria)
    if propia:
        return propia, ReglasGasto(propia.parametros)
    general = PlantillaGastoSelector.activa()
    return general, ReglasGasto(general.parametros if general else None)


def snapshot(plantilla, reglas: ReglasGasto) -> dict:
    """Copia inmutable de la regla usada (se guarda con el gasto)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasGasto | None:
    if not copia:
        return None
    return ReglasGasto(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


class GobernanzaGasto:
    """Aplica las reglas de una plantilla a los datos de un gasto."""

    @staticmethod
    def validar(reglas: ReglasGasto, datos: dict) -> None:
        """Rechaza el gasto que no cumple la plantilla. `datos` trae los valores ya completos
        (al editar, los de la instancia mezclados con los del cambio)."""
        errores = {}
        for clave in reglas.datos["requisitos"]:
            if reglas.flag("requisitos", clave) and _vacio(datos.get(clave)):
                etiqueta = _ETIQUETAS_REQUISITO.get(clave, clave)
                errores[_CAMPO_ERROR.get(clave, clave)] = (
                    f"Este tipo de gasto exige: {etiqueta.lower()}."
                )

        subtotal = Decimal(str(datos.get("subtotal") or 0))
        iva = Decimal(str(datos.get("iva") or 0))
        if iva > 0 and not reglas.flag("impuestos", "iva_permitido"):
            errores["iva"] = "Este tipo de gasto no admite IVA."
        else:
            tope_pct = reglas.dec("impuestos", "iva_max_pct")
            if iva > 0 and subtotal > 0 and iva > subtotal * tope_pct / 100:
                errores["iva"] = (
                    f"El IVA supera el {tope_pct:g} % del subtotal que admite este tipo."
                )
        maximo = reglas.dec("limites", "monto_maximo")
        if maximo > 0 and subtotal > maximo:
            errores["subtotal"] = f"El subtotal supera el máximo de este tipo (${maximo:,.0f})."
        if datos.get("facturable") and not reglas.flag("limites", "facturable_permitido"):
            errores["facturable"] = "Este tipo de gasto no puede facturarse al cliente."
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def ajustar_retenciones(reglas: ReglasGasto, config: dict, subtotal: Decimal) -> dict:
        """Copia de la configuracion de retenciones del tercero con lo que la plantilla no permite
        puesto en cero (el tercero define la tarifa; la plantilla, si se practica o no)."""
        config = dict(config)
        for tipo, base_minima in (
            ("retefuente", reglas.dec("impuestos", "retefuente_base_minima")),
            ("reteica", reglas.dec("impuestos", "reteica_base_minima")),
            ("reteiva", Decimal("0")),
        ):
            if not reglas.flag("impuestos", f"{tipo}_aplica") or (
                base_minima > 0 and subtotal < base_minima
            ):
                config[f"{tipo}_porcentaje"] = Decimal("0.00")
        return config

    @staticmethod
    def datos_de_documento(instancia, cambios: dict) -> dict:
        """Valores del gasto tal como quedarian tras un cambio parcial."""
        return {
            "numero_documento_proveedor": cambios.get(
                "numero_documento_proveedor", instancia.numero_documento_proveedor
            ),
            "descripcion": cambios.get("descripcion", instancia.descripcion),
            "proyecto": cambios.get("proyecto_uuid", instancia.proyecto_uuid),
            "movimiento_inventario": cambios.get(
                "movimiento_inventario_uuid", instancia.movimiento_inventario_uuid
            ),
            "subtotal": cambios.get("subtotal", instancia.subtotal),
            "iva": cambios.get("iva", instancia.iva),
            "facturable": cambios.get("facturable", instancia.facturable),
        }

    @staticmethod
    def validar_edicion(instancia, cambios: dict) -> None:
        """Al editar se aplican las reglas con las que el gasto se creo (su copia). Si cambia el
        tipo de gasto se toma la plantilla del tipo nuevo y el gasto guarda esa copia. Los gastos
        anteriores a las plantillas no se validan."""
        categoria = cambios.get("categoria_contable", instancia.categoria_contable)
        cambio_tipo = "categoria_contable" in cambios and categoria != instancia.categoria_contable
        if cambio_tipo:
            plantilla, reglas = resolver(categoria)
            instancia._plantilla_nueva = (plantilla, snapshot(plantilla, reglas))
        else:
            reglas = reglas_de_snapshot(instancia.plantilla_snapshot)
            if reglas is None:
                return
        GobernanzaGasto.validar(reglas, GobernanzaGasto.datos_de_documento(instancia, cambios))


_ETIQUETAS_REQUISITO = {
    "numero_documento_proveedor": "número del documento del proveedor",
    "descripcion": "descripción",
    "proyecto": "proyecto",
    "movimiento_inventario": "movimiento de inventario",
}
# Nombre del campo del formulario/serializer al que se asocia cada error.
_CAMPO_ERROR = {"proyecto": "proyecto_uuid", "movimiento_inventario": "movimiento_inventario_uuid"}


class PlantillaGastoService:
    @staticmethod
    def crear(*, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None) -> PlantillaGasto:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaGasto.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaGasto.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaGasto, datos: dict) -> PlantillaGasto:
        """Edita nombre, descripcion, ambito o parametros. Los gastos ya hechos conservan su copia,
        asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaGasto.objects.filter(nombre=nuevo, version=plantilla.version).exists()
            ):
                raise ValidationError({"nombre": "Ya existe esa versión con ese nombre."})
            plantilla.nombre = nuevo
        if "descripcion" in datos:
            plantilla.descripcion = datos["descripcion"] or ""
        if "ambito" in datos and datos["ambito"] != plantilla.ambito:
            if plantilla.activa:
                raise ValidationError(
                    {
                        "ambito": "Una plantilla activa no cambia de ámbito: desactívela o duplíquela."
                    }
                )
            if datos["ambito"] not in CODIGOS_AMBITO:
                raise ValidationError({"ambito": "Ámbito no válido."})
            plantilla.ambito = datos["ambito"]
        if "parametros" in datos:
            plantilla.parametros = validar_parametros(datos["parametros"])
        plantilla.save()
        return plantilla

    @staticmethod
    @transaction.atomic
    def duplicar(plantilla: PlantillaGasto, nombre: str | None = None) -> PlantillaGasto:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaGasto.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaGasto.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaGasto) -> PlantillaGasto:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaGasto.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaGasto) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
