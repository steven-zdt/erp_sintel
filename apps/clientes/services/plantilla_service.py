"""
Plantillas de gobernanza de cliente: seleccion de la regla aplicable a un tipo de persona,
versionado, copia historica en cada cliente y validacion de lo que el cliente debe traer.

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod

from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import ValidationError

from apps.clientes.choices.ambito_plantilla import AMBITO_GENERAL
from apps.clientes.models import Cliente, ContactoCliente, PlantillaCliente
from apps.clientes.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasCliente,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaClienteSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaCliente.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaCliente.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaCliente.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(tipo_persona: str | None = None, plantilla_uuid=None):
    """(plantilla | None, ReglasCliente) que aplican a un cliente.

    Orden: la plantilla pedida explicitamente > la vigente del tipo de persona > la vigente general >
    los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaClienteSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasCliente(plantilla.parametros, plantilla.ambito)
    propia = tipo_persona and PlantillaClienteSelector.activa(tipo_persona)
    if propia:
        return propia, ReglasCliente(propia.parametros, propia.ambito)
    general = PlantillaClienteSelector.activa()
    return general, ReglasCliente(general.parametros if general else None, tipo_persona)


def snapshot(plantilla, reglas: ReglasCliente) -> dict:
    """Copia inmutable de la regla usada (se guarda con el cliente)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasCliente | None:
    if not copia:
        return None
    return ReglasCliente(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


_ETIQUETAS_REQUISITO = {
    "nombre_comercial": "nombre comercial",
    "email": "correo electrónico",
    "telefono": "teléfono",
    "direccion": "dirección",
    "ciudad": "ciudad",
    "departamento": "departamento",
}
_REGIMEN_CLAVE = {"SIMPLE": "simple", "ORDINARIO": "ordinario", "NO_RESP": "no_resp"}
_TIPO_PERSONA = {"NATURAL": "persona natural", "JURIDICA": "persona jurídica"}


class GobernanzaCliente:
    """Aplica las reglas de una plantilla a los datos de un cliente."""

    @staticmethod
    def datos_finales(instancia: Cliente | None, cambios: dict) -> dict:
        """Valores del cliente tal como quedarian tras el cambio (los de la instancia mezclados
        con los enviados)."""
        base = {}
        if instancia is not None:
            for campo in (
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
            ):
                base[campo] = getattr(instancia, campo)
        return {**base, **cambios}

    @staticmethod
    def validar_datos(reglas: ReglasCliente, datos: dict, enviados=None) -> None:
        """Rechaza el cliente que no cumple la plantilla. `datos` trae los valores ya completos;
        `enviados` (claves que vinieron en la peticion, o None al crear) limita a ellas las reglas de
        documento, regimen y retenciones, para que editar el telefono de un cliente historico no
        choque con una regla que el cliente nunca cumplio."""

        def aplica(*claves) -> bool:
            return enviados is None or any(c in enviados for c in claves)

        persona = _TIPO_PERSONA.get(datos.get("tipo_persona"), "cliente")
        errores = {}
        for clave in reglas.datos["requisitos"]:
            if clave in _ETIQUETAS_REQUISITO and reglas.flag("requisitos", clave):
                if _vacio(datos.get(clave)):
                    errores[clave] = f"Un {persona} exige: {_ETIQUETAS_REQUISITO[clave]}."

        tipo_doc = datos.get("tipo_documento")
        if (
            tipo_doc
            and aplica("tipo_documento")
            and not reglas.datos["documento"].get(str(tipo_doc).lower(), True)
        ):
            errores["tipo_documento"] = f"Un {persona} no admite el documento {tipo_doc}."
        regimen = _REGIMEN_CLAVE.get(datos.get("regimen_tributario"))
        if regimen and aplica("regimen_tributario") and not reglas.flag("tributario", regimen):
            errores["regimen_tributario"] = f"Un {persona} no admite el régimen {regimen}."

        if datos.get("es_retenedor") and aplica("es_retenedor"):
            if not reglas.flag("retenciones", "retenedor_permitido"):
                errores["es_retenedor"] = f"Un {persona} no puede ser agente retenedor."
        for tipo in ("retefuente", "reteica", "reteiva"):
            if not aplica(f"aplica_{tipo}", f"{tipo}_porcentaje"):
                continue
            if datos.get(f"aplica_{tipo}"):
                tope = reglas.dec("retenciones", f"{tipo}_max_pct")
                tarifa = datos.get(f"{tipo}_porcentaje") or 0
                if tarifa > tope:
                    errores[f"{tipo}_porcentaje"] = (
                        f"La tarifa supera el máximo de un {persona} ({tope:g} %)."
                    )
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def validar_relaciones(
        reglas: ReglasCliente,
        cliente: Cliente,
        *,
        contactos: bool = True,
        cuentas: bool = True,
    ) -> None:
        """Reglas que dependen de los contactos y cuentas ya guardados (se llama dentro de la
        misma transaccion, tras sincronizarlos)."""
        persona = _TIPO_PERSONA.get(cliente.tipo_persona, "cliente")
        errores = {}
        if contactos:
            activos = ContactoCliente.objects.filter(cliente_id=cliente.id, activo=True)
            if (
                reglas.flag("requisitos", "representante_legal")
                and not activos.filter(es_representante_legal=True).exists()
            ):
                errores["representante_legal"] = (
                    f"Un {persona} debe tener al menos un contacto marcado como Representante Legal."
                )
            if (
                reglas.flag("requisitos", "contacto_comercial")
                and not activos.filter(es_contacto_comercial=True).exists()
            ):
                errores["contacto_comercial"] = (
                    f"Un {persona} debe tener un contacto marcado como Contacto comercial."
                )
        if (
            cuentas
            and reglas.flag("requisitos", "cuenta_bancaria")
            and not cliente.cuentas_bancarias.filter(activo=True).exists()
        ):
            errores["cuenta_bancaria"] = f"Un {persona} debe tener al menos una cuenta bancaria."
        if errores:
            raise ValidationError(errores)


class PlantillaClienteService:
    @staticmethod
    def crear(
        *, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None
    ) -> PlantillaCliente:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaCliente.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaCliente.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros, ambito),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaCliente, datos: dict) -> PlantillaCliente:
        """Edita nombre, descripcion, ambito o parametros. Los clientes ya hechos conservan su
        copia, asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaCliente.objects.filter(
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
    def duplicar(plantilla: PlantillaCliente, nombre: str | None = None) -> PlantillaCliente:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaCliente.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaCliente.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros, plantilla.ambito),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaCliente) -> PlantillaCliente:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaCliente.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaCliente) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
