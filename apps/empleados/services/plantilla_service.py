"""
Plantillas normativas de liquidacion: seleccion de la regla aplicable, versionado y copia historica.

Los servicios de calculo reciben el resultado de `resolver()` (un `ParametrosNormativos`) en vez de
leer constantes: sin plantilla se usan los valores por defecto, que son los de siempre.
"""

import datetime
import uuid as uuid_mod
from types import SimpleNamespace

from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import ValidationError

from apps.empleados.models import PlantillaLiquidacion
from apps.empleados.services.plantilla_parametros import ParametrosNormativos, validar_parametros


class PlantillaSelector:
    @staticmethod
    def activa(ambito: str = "GENERAL"):
        return PlantillaLiquidacion.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaLiquidacion.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaLiquidacion.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(plantilla_uuid=None, tipo_contrato: str | None = None, contrato=None):
    """(plantilla | None, ParametrosNormativos) con la regla que aplica a un calculo.

    Orden: la plantilla pedida explicitamente > la copia guardada en el contrato (su plantilla al
    crearse) > la activa del tipo de contrato > la activa general > los valores por defecto del
    sistema. Cuando no hay plantilla propia del tipo, se le impone la naturaleza del tipo (un
    contrato de prestacion no hereda prestaciones de la plantilla general)."""
    if plantilla_uuid:
        plantilla = PlantillaSelector.por_uuid(plantilla_uuid)
        return plantilla, ParametrosNormativos(plantilla.parametros)
    if contrato is not None:
        tipo_contrato = tipo_contrato or contrato.tipo
        copia = getattr(contrato, "plantilla_snapshot", None)
        if copia:
            origen = SimpleNamespace(
                uuid=copia.get("uuid"),
                nombre=copia.get("nombre"),
                version=copia.get("version"),
                ambito=copia.get("ambito", "GENERAL"),
                parametros=copia.get("parametros"),
            )
            return origen, ParametrosNormativos(copia.get("parametros"))
    propia = tipo_contrato and PlantillaSelector.activa(tipo_contrato)
    if propia:
        return propia, ParametrosNormativos(propia.parametros)
    general = PlantillaSelector.activa()
    return general, ParametrosNormativos.para_tipo(
        general.parametros if general else None, tipo_contrato
    )


def parametros_activos(tipo_contrato: str | None = None, contrato=None) -> ParametrosNormativos:
    return resolver(None, tipo_contrato, contrato)[1]


def copia_para_contrato(plantilla, reglas: ParametrosNormativos) -> dict:
    """Lo que el contrato guarda de su plantilla: identidad y reglas propias de la plantilla.
    El SMMLV solo se congela si la plantilla lo fija; si no, sigue a la configuracion."""
    datos = {seccion: dict(valores) for seccion, valores in reglas.datos.items()}
    fijado = bool(plantilla and "smlmv" in (plantilla.parametros or {}).get("general", {}))
    if not fijado:
        datos["general"].pop("smlmv", None)
    return {
        "uuid": str(plantilla.uuid) if plantilla and plantilla.uuid else None,
        "nombre": plantilla.nombre if plantilla else "Valores por defecto del sistema",
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else "GENERAL",
        "parametros": datos,
    }


def asignar_plantilla_a_contrato(contrato, plantilla_uuid=None) -> None:
    """Fija en el contrato su plantilla (la pedida o la vigente de su tipo) y guarda una copia de
    las reglas: editar la plantilla despues no cambia contratos ya creados."""
    plantilla, reglas = resolver(plantilla_uuid, contrato.tipo)
    contrato.plantilla = plantilla if isinstance(plantilla, PlantillaLiquidacion) else None
    contrato.plantilla_snapshot = copia_para_contrato(plantilla, reglas)


def snapshot(plantilla, parametros: ParametrosNormativos) -> dict:
    """Copia inmutable de la regla usada (se guarda con la liquidacion)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else "Valores por defecto del sistema",
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else "GENERAL",
        "parametros": parametros.datos,
    }


class PlantillaLiquidacionService:
    @staticmethod
    def crear(*, nombre, descripcion="", ambito="GENERAL", parametros=None) -> PlantillaLiquidacion:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in dict(PlantillaLiquidacion.AMBITOS):
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaLiquidacion.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaLiquidacion.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaLiquidacion, datos: dict) -> PlantillaLiquidacion:
        """Edita nombre, descripcion, ambito o parametros. Las liquidaciones ya hechas conservan su
        copia, asi que editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaLiquidacion.objects.filter(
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
            if datos["ambito"] not in dict(PlantillaLiquidacion.AMBITOS):
                raise ValidationError({"ambito": "Ámbito no válido."})
            plantilla.ambito = datos["ambito"]
        if "parametros" in datos:
            plantilla.parametros = validar_parametros(datos["parametros"])
        plantilla.save()
        return plantilla

    @staticmethod
    @transaction.atomic
    def duplicar(
        plantilla: PlantillaLiquidacion, nombre: str | None = None
    ) -> PlantillaLiquidacion:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaLiquidacion.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaLiquidacion.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaLiquidacion) -> PlantillaLiquidacion:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaLiquidacion.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaLiquidacion) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
