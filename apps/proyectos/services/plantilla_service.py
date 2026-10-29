"""
Plantillas de gobernanza de proyecto: seleccion de la regla aplicable a un tipo de proyecto,
versionado, copia historica en cada proyecto y validacion de lo que debe traer.

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import ValidationError

from apps.proyectos.choices.ambito_plantilla import AMBITO_GENERAL
from apps.proyectos.models import PlantillaProyecto
from apps.proyectos.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasProyecto,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaProyectoSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaProyecto.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaProyecto.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaProyecto.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(tipo: str | None = None, plantilla_uuid=None):
    """(plantilla | None, ReglasProyecto) que aplican a un proyecto.

    Orden: la plantilla pedida explicitamente > la vigente del tipo de proyecto > la vigente
    general > los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaProyectoSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasProyecto(plantilla.parametros)
    propia = tipo and PlantillaProyectoSelector.activa(tipo)
    if propia:
        return propia, ReglasProyecto(propia.parametros)
    general = PlantillaProyectoSelector.activa()
    return general, ReglasProyecto(general.parametros if general else None)


def snapshot(plantilla, reglas: ReglasProyecto) -> dict:
    """Copia inmutable de la regla usada (se guarda con el proyecto)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasProyecto | None:
    if not copia:
        return None
    return ReglasProyecto(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


_ETIQUETAS_REQUISITO = {
    "cliente": "cliente",
    "descripcion": "descripción",
    "valor_contrato": "valor del contrato",
    "fecha_inicio": "fecha de inicio",
    "fecha_fin_estimada": "fecha de fin estimada",
    "sede": "sede",
}
# Campo del proyecto que cubre cada requisito (el cliente llega como id o como nombre).
_CAMPOS_REQUISITO = {
    "cliente": ("cliente_id", "cliente_nombre"),
    "descripcion": ("descripcion",),
    "valor_contrato": ("valor_contrato_proyectado",),
    "fecha_inicio": ("fecha_inicio",),
    "fecha_fin_estimada": ("fecha_fin_estimada",),
    "sede": ("sede", "sede_id"),
}
_CAMPOS_DATOS = (
    "cliente_id",
    "cliente_nombre",
    "descripcion",
    "valor_contrato_proyectado",
    "fecha_inicio",
    "fecha_fin_estimada",
    "sede_id",
)


class GobernanzaProyecto:
    """Aplica las reglas de una plantilla a los datos y a las fases de un proyecto."""

    @staticmethod
    def datos_finales(instancia, cambios: dict) -> dict:
        """Valores del proyecto tal como quedarian tras el cambio (los de la instancia mezclados
        con los enviados)."""
        base = {}
        if instancia is not None:
            for campo in _CAMPOS_DATOS:
                base[campo] = getattr(instancia, campo)
            base["sede"] = instancia.sede_id
        return {**base, **cambios}

    @staticmethod
    def validar_datos(reglas: ReglasProyecto, datos: dict, enviados=None) -> None:
        """Rechaza el proyecto que no cumple la plantilla. `datos` trae los valores ya completos;
        `enviados` (claves de la peticion, o None al crear) limita a ellas las reglas, para que
        editar el nombre de un proyecto no choque con una regla que nunca cumplio."""

        def aplica(*claves) -> bool:
            return enviados is None or any(c in enviados for c in claves)

        errores = {}
        for clave, etiqueta in _ETIQUETAS_REQUISITO.items():
            campos = _CAMPOS_REQUISITO[clave]
            if not reglas.flag("requisitos", clave) or not aplica(*campos):
                continue
            if clave == "valor_contrato":
                vacio = Decimal(str(datos.get("valor_contrato_proyectado") or 0)) <= 0
            else:
                vacio = all(_vacio(datos.get(c)) for c in campos)
            if vacio:
                errores[campos[0]] = f"Este tipo de proyecto exige: {etiqueta}."

        if aplica("valor_contrato_proyectado"):
            valor = Decimal(str(datos.get("valor_contrato_proyectado") or 0))
            minimo = reglas.dec("contrato", "valor_minimo")
            maximo = reglas.dec("contrato", "valor_maximo")
            if minimo > 0 and valor < minimo:
                errores["valor_contrato_proyectado"] = (
                    f"El valor del contrato no llega al mínimo de este tipo (${minimo:,.0f})."
                )
            if maximo > 0 and valor > maximo:
                errores["valor_contrato_proyectado"] = (
                    f"El valor del contrato supera el máximo de este tipo (${maximo:,.0f})."
                )

        maxima = int(reglas.dec("contrato", "duracion_maxima_dias"))
        inicio, fin = datos.get("fecha_inicio"), datos.get("fecha_fin_estimada")
        if (
            maxima > 0
            and inicio
            and fin
            and aplica("fecha_inicio", "fecha_fin_estimada")
            and (fin - inicio).days > maxima
        ):
            errores["fecha_fin_estimada"] = (
                f"La duración ({(fin - inicio).days} días) supera el máximo de este tipo ({maxima})."
            )
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def validar_avance_de_fase(reglas: ReglasProyecto, proyecto, desde: str, hacia: str) -> None:
        """Lo que la plantilla exige para pasar de `desde` a `hacia` (se suma a los gates previos)."""
        faltan = []
        if desde == "INICIO" and hacia == "PLANEACION":
            if reglas.flag("fases", "planeacion_exige_supervisor") and not proyecto.supervisor_id:
                faltan.append("un supervisor")
            if reglas.flag("fases", "planeacion_exige_proveedor") and not proyecto.proveedor_id:
                faltan.append("un contratista / proveedor")
            if reglas.flag("fases", "planeacion_exige_cotizacion") and not proyecto.cotizacion_id:
                faltan.append("una cotización vinculada")
        if desde == "PLANEACION" and hacia == "EJECUCION":
            minimo = reglas.dec("fases", "ejecucion_margen_minimo_pct")
            if minimo > 0 and Decimal(str(proyecto.margen_planeado or 0)) < minimo:
                faltan.append(f"un margen planeado de al menos {minimo:g} %")
        if desde == "EJECUCION" and hacia == "CIERRE":
            minimo = reglas.dec("fases", "cierre_avance_minimo_pct")
            if minimo > 0 and Decimal(str(proyecto.porcentaje_avance or 0)) < minimo:
                faltan.append(f"un avance de al menos {minimo:g} %")
        if faltan:
            raise ValidationError(
                {
                    "detail": "La plantilla de este tipo de proyecto exige para pasar a "
                    f"{hacia.capitalize()}: {', '.join(faltan)}.",
                    "error": "plantilla_exige_requisitos",
                }
            )


class PlantillaProyectoService:
    @staticmethod
    def crear(
        *, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None
    ) -> PlantillaProyecto:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaProyecto.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaProyecto.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaProyecto, datos: dict) -> PlantillaProyecto:
        """Edita nombre, descripcion, ambito o parametros. Los proyectos ya creados conservan su
        copia, asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaProyecto.objects.filter(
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
    def duplicar(plantilla: PlantillaProyecto, nombre: str | None = None) -> PlantillaProyecto:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaProyecto.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaProyecto.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaProyecto) -> PlantillaProyecto:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaProyecto.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaProyecto) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
