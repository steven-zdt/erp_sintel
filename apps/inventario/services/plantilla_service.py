"""
Plantillas de gobernanza de movimiento: seleccion de la regla aplicable a un tipo de movimiento,
versionado, copia historica en cada movimiento y validacion de lo que debe traer.

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import ValidationError

from apps.inventario.choices.ambito_plantilla import AMBITO_GENERAL
from apps.inventario.models import PlantillaMovimiento
from apps.inventario.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasMovimiento,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaMovimientoSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaMovimiento.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaMovimiento.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaMovimiento.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(tipo: str | None = None, plantilla_uuid=None):
    """(plantilla | None, ReglasMovimiento) que aplican a un movimiento.

    Orden: la plantilla pedida explicitamente > la vigente del tipo de movimiento > la vigente
    general > los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaMovimientoSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasMovimiento(plantilla.parametros)
    propia = tipo and PlantillaMovimientoSelector.activa(tipo)
    if propia:
        return propia, ReglasMovimiento(propia.parametros)
    general = PlantillaMovimientoSelector.activa()
    return general, ReglasMovimiento(general.parametros if general else None)


def snapshot(plantilla, reglas: ReglasMovimiento) -> dict:
    """Copia inmutable de la regla usada (se guarda con el movimiento)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasMovimiento | None:
    if not copia:
        return None
    return ReglasMovimiento(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


_ETIQUETAS_REQUISITO = {
    "observaciones": "observaciones",
    "origen_referencia": "referencia de origen",
}


class GobernanzaMovimiento:
    """Aplica las reglas de una plantilla a los datos de un movimiento."""

    @staticmethod
    def validar(reglas: ReglasMovimiento, datos: dict, costo_promedio=None) -> None:
        """Rechaza el movimiento que no cumple la plantilla. `datos` trae los valores ya
        completos (al editar, los del movimiento mezclados con los del cambio); `costo_promedio`
        es el del producto (None en activos fijos)."""
        errores = {}
        for clave, etiqueta in _ETIQUETAS_REQUISITO.items():
            if reglas.flag("requisitos", clave) and _vacio(datos.get(clave)):
                errores[clave] = f"Este tipo de movimiento exige: {etiqueta}."

        cantidad = Decimal(str(datos.get("cantidad") or 0))
        costo = Decimal(str(datos.get("costo_unitario") or 0))
        maxima = reglas.dec("cantidad", "cantidad_maxima")
        if maxima > 0 and cantidad > maxima:
            errores["cantidad"] = f"La cantidad supera el máximo de este tipo ({maxima:g})."

        if reglas.flag("costo", "costo_obligatorio") and costo <= 0:
            errores["costo_unitario"] = "Este tipo de movimiento exige un costo unitario."
        variacion = reglas.dec("costo", "variacion_costo_max_pct")
        promedio = Decimal(str(costo_promedio or 0))
        if variacion > 0 and costo > 0 and promedio > 0:
            desvio = abs(costo - promedio) / promedio * 100
            if desvio > variacion:
                errores["costo_unitario"] = (
                    f"El costo se aleja {desvio:.1f} % del costo promedio (${promedio:,.2f}); "
                    f"el máximo de este tipo es {variacion:g} %."
                )
        valor_maximo = reglas.dec("costo", "valor_maximo")
        valor = cantidad * (costo or promedio)
        if valor_maximo > 0 and valor > valor_maximo:
            errores["cantidad"] = (
                f"El valor del movimiento (${valor:,.0f}) supera el máximo de este tipo "
                f"(${valor_maximo:,.0f})."
            )
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def datos_de_movimiento(movimiento, cambios: dict) -> dict:
        """Valores del movimiento tal como quedarian tras un cambio parcial."""
        return {
            "cantidad": cambios.get("cantidad", movimiento.cantidad),
            "costo_unitario": cambios.get("costo_unitario", movimiento.costo_unitario),
            "observaciones": cambios.get("observaciones", movimiento.observaciones),
            "origen_referencia": cambios.get("origen_referencia", movimiento.origen_referencia),
        }


class PlantillaMovimientoService:
    @staticmethod
    def crear(
        *, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None
    ) -> PlantillaMovimiento:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaMovimiento.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaMovimiento.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaMovimiento, datos: dict) -> PlantillaMovimiento:
        """Edita nombre, descripcion, ambito o parametros. Los movimientos ya hechos conservan su
        copia, asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaMovimiento.objects.filter(
                    nombre=nuevo, version=plantilla.version
                ).exists()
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
    def duplicar(plantilla: PlantillaMovimiento, nombre: str | None = None) -> PlantillaMovimiento:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaMovimiento.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaMovimiento.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaMovimiento) -> PlantillaMovimiento:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaMovimiento.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaMovimiento) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
