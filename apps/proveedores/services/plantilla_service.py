"""
Plantillas de gobernanza de proveedor: seleccion de la regla aplicable a un tipo de persona,
versionado, copia historica en cada proveedor y validacion de lo que el proveedor debe traer.

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod

from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import ValidationError

from apps.proveedores.choices.ambito_plantilla import AMBITO_GENERAL
from apps.proveedores.models import PlantillaProveedor, Proveedor
from apps.proveedores.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasProveedor,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaProveedorSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaProveedor.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaProveedor.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaProveedor.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(tipo_persona: str | None = None, plantilla_uuid=None):
    """(plantilla | None, ReglasProveedor) que aplican a un proveedor.

    Orden: la plantilla pedida explicitamente > la vigente del tipo de persona > la vigente general >
    los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaProveedorSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasProveedor(plantilla.parametros, plantilla.ambito)
    propia = tipo_persona and PlantillaProveedorSelector.activa(tipo_persona)
    if propia:
        return propia, ReglasProveedor(propia.parametros, propia.ambito)
    general = PlantillaProveedorSelector.activa()
    return general, ReglasProveedor(general.parametros if general else None, tipo_persona)


def snapshot(plantilla, reglas: ReglasProveedor) -> dict:
    """Copia inmutable de la regla usada (se guarda con el proveedor)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasProveedor | None:
    if not copia:
        return None
    return ReglasProveedor(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


_ETIQUETAS_REQUISITO = {
    "nombre_comercial": "nombre comercial",
    "email_contacto": "correo electrónico",
    "telefono_contacto": "teléfono",
    "direccion": "dirección",
    "ciudad": "ciudad",
    "departamento": "departamento",
    "actividad_economica_ciiu": "actividad económica (CIIU)",
    "tipos_suministro": "tipo de suministro (materiales, equipos, mano de obra u otros)",
}
_REGIMEN_CLAVE = {"SIMPLE": "simple", "ORDINARIO": "ordinario", "NO_RESP": "no_resp"}
_TIPO_PERSONA = {"NATURAL": "persona natural", "JURIDICA": "persona jurídica"}
_CAMPOS_DOCUMENTO = (
    *_ETIQUETAS_REQUISITO,
    "tipo_persona",
    "tipo_documento",
    "regimen_tributario",
    "es_retenedor",
    "aplica_retefuente",
    "retefuente_porcentaje",
    "aplica_reteica",
    "reteica_porcentaje",
    "aplica_reteiva",
    "reteiva_porcentaje",
    "plazo_pago_dias",
    "banco",
    "numero_cuenta",
)


class GobernanzaProveedor:
    """Aplica las reglas de una plantilla a los datos de un proveedor."""

    @staticmethod
    def datos_finales(instancia: Proveedor | None, cambios: dict) -> dict:
        """Valores del proveedor tal como quedarian tras el cambio (los de la instancia mezclados
        con los enviados)."""
        base = {}
        if instancia is not None:
            base = {campo: getattr(instancia, campo) for campo in _CAMPOS_DOCUMENTO}
        return {**base, **cambios}

    @staticmethod
    def validar_datos(reglas: ReglasProveedor, datos: dict, enviados=None) -> None:
        """Rechaza el proveedor que no cumple la plantilla. `datos` trae los valores ya completos;
        `enviados` (claves que vinieron en la peticion, o None al crear) limita a ellas las reglas de
        documento, regimen, retenciones y plazo, para que editar el telefono de un proveedor historico
        no choque con una regla que el proveedor nunca cumplio."""

        def aplica(*claves) -> bool:
            return enviados is None or any(c in enviados for c in claves)

        persona = _TIPO_PERSONA.get(datos.get("tipo_persona"))
        sujeto = f"Una {persona}" if persona else "Un proveedor"
        errores = {}
        for clave, etiqueta in _ETIQUETAS_REQUISITO.items():
            # El tipo de suministro se exige al CREAR o cuando se envia: los proveedores historicos sin
            # clasificar siguen editandose (telefono, banco...) sin chocar con una regla que nunca cumplieron.
            if clave == "tipos_suministro" and not aplica(clave):
                continue
            if reglas.flag("requisitos", clave) and _vacio(datos.get(clave)):
                errores[clave] = f"{sujeto} exige: {etiqueta}."
        if reglas.flag("requisitos", "cuenta_bancaria") and (
            _vacio(datos.get("banco")) or _vacio(datos.get("numero_cuenta"))
        ):
            errores["numero_cuenta"] = f"{sujeto} exige: banco y número de cuenta."

        tipo_doc = datos.get("tipo_documento")
        if (
            tipo_doc
            and aplica("tipo_documento")
            and not reglas.datos["documento"].get(str(tipo_doc).lower(), True)
        ):
            errores["tipo_documento"] = f"{sujeto} no admite el documento {tipo_doc}."
        regimen = _REGIMEN_CLAVE.get(datos.get("regimen_tributario"))
        if regimen and aplica("regimen_tributario") and not reglas.flag("tributario", regimen):
            errores["regimen_tributario"] = f"{sujeto} no admite el régimen {regimen}."

        if datos.get("es_retenedor") and aplica("es_retenedor"):
            if not reglas.flag("retenciones", "retenedor_permitido"):
                errores["es_retenedor"] = f"{sujeto} no puede ser agente retenedor."
        for tipo in ("retefuente", "reteica", "reteiva"):
            if not aplica(f"aplica_{tipo}", f"{tipo}_porcentaje"):
                continue
            if datos.get(f"aplica_{tipo}"):
                tope = reglas.dec("retenciones", f"{tipo}_max_pct")
                tarifa = datos.get(f"{tipo}_porcentaje") or 0
                if tarifa > tope:
                    errores[f"{tipo}_porcentaje"] = (
                        f"La tarifa supera el máximo de {sujeto.lower()} ({tope:g} %)."
                    )

        tope_plazo = reglas.dec("comercial", "plazo_pago_max_dias")
        plazo = datos.get("plazo_pago_dias") or 0
        if tope_plazo > 0 and aplica("plazo_pago_dias") and plazo > tope_plazo:
            errores["plazo_pago_dias"] = (
                f"El plazo de pago supera el máximo de {sujeto.lower()} ({tope_plazo:g} días)."
            )
        if errores:
            raise ValidationError(errores)


class PlantillaProveedorService:
    @staticmethod
    def crear(
        *, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None
    ) -> PlantillaProveedor:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaProveedor.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaProveedor.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros, ambito),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaProveedor, datos: dict) -> PlantillaProveedor:
        """Edita nombre, descripcion, ambito o parametros. Los proveedores ya hechos conservan su
        copia, asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaProveedor.objects.filter(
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
            plantilla.parametros = validar_parametros(datos["parametros"], plantilla.ambito)
        plantilla.save()
        return plantilla

    @staticmethod
    @transaction.atomic
    def duplicar(plantilla: PlantillaProveedor, nombre: str | None = None) -> PlantillaProveedor:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaProveedor.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaProveedor.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros, plantilla.ambito),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaProveedor) -> PlantillaProveedor:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaProveedor.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla
