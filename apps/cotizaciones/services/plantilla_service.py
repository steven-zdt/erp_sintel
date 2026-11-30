"""
Plantillas de gobernanza de cotizacion: seleccion de la regla aplicable a un tipo de cotizacion,
versionado, copia historica en cada cotizacion y validacion de lo que debe traer.

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from rest_framework.exceptions import ValidationError

from apps.core.aiu import IVA_AIU_PCT
from apps.cotizaciones.choices.ambito_plantilla import AMBITO_AIU, AMBITO_GENERAL
from apps.cotizaciones.models import PlantillaCotizacion
from apps.cotizaciones.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasCotizacion,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaCotizacionSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaCotizacion.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaCotizacion.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaCotizacion.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(tipo: str | None = None, plantilla_uuid=None, aplica_aiu: bool = False):
    """(plantilla | None, ReglasCotizacion) que aplican a una cotizacion.

    Orden: la plantilla pedida explicitamente > con AIU, la vigente «Cotizacion con AIU» > la
    vigente del tipo de cotizacion > la vigente general > los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaCotizacionSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasCotizacion(plantilla.parametros)
    aiu = aplica_aiu and PlantillaCotizacionSelector.activa(AMBITO_AIU)
    if aiu:
        return aiu, ReglasCotizacion(aiu.parametros)
    propia = tipo and PlantillaCotizacionSelector.activa(tipo)
    if propia:
        return propia, ReglasCotizacion(propia.parametros)
    general = PlantillaCotizacionSelector.activa()
    return general, ReglasCotizacion(general.parametros if general else None)


def snapshot(plantilla, reglas: ReglasCotizacion) -> dict:
    """Copia inmutable de la regla usada (se guarda con la cotizacion)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasCotizacion | None:
    if not copia:
        return None
    return ReglasCotizacion(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


def _dec(valor) -> Decimal:
    return Decimal(str(valor or 0))


_CAMPOS_AIU = ("porcentaje_aiu_admin", "porcentaje_aiu_imprevistos", "porcentaje_aiu_utilidad")


def _errores_aiu(iva, utilidad) -> dict:
    """Norma del AIU (decision del usuario 2026-11-30): IVA 19 % y solo sobre la utilidad. No la cambia
    ninguna plantilla; sin utilidad no hay base para el IVA."""
    errores = {}
    if _dec(iva) != IVA_AIU_PCT:
        errores["iva_porcentaje"] = (
            f"Con AIU el IVA es {IVA_AIU_PCT} % y se liquida solo sobre la utilidad."
        )
    if _dec(utilidad) <= 0:
        errores["porcentaje_aiu_utilidad"] = (
            "Con AIU la utilidad debe ser mayor que 0: el IVA se liquida solo sobre ella."
        )
    return errores


class GobernanzaCotizacion:
    """Aplica las reglas de una plantilla a los datos, los items y el envio de una cotizacion."""

    @staticmethod
    def datos_finales(instancia, cambios: dict) -> dict:
        """Valores de la cotizacion tal como quedarian tras el cambio (los de la instancia
        mezclados con los enviados)."""
        base = {}
        if instancia is not None:
            base = {
                "cliente": instancia.cliente_id,
                "sede": instancia.sede_id,
                "iva_porcentaje": instancia.iva_porcentaje,
                "aplica_aiu": instancia.aplica_aiu,
                **{c: getattr(instancia, c) for c in _CAMPOS_AIU},
            }
        return {**base, **cambios}

    @staticmethod
    def validar_datos(reglas: ReglasCotizacion, datos: dict, enviados=None) -> None:
        """Rechaza la cotizacion que no cumple la plantilla. `datos` trae los valores ya
        completos; `enviados` (claves de la peticion, o None al crear) limita a ellas las reglas,
        para que editar una nota no choque con una regla que la cotizacion nunca cumplio."""

        def aplica(*claves) -> bool:
            return enviados is None or any(c in enviados for c in claves)

        errores = {}
        if (
            reglas.flag("requisitos", "cliente_registrado")
            and aplica("cliente")
            and _vacio(datos.get("cliente"))
        ):
            errores["cliente"] = "Este tipo de cotización exige un cliente registrado."
        if reglas.flag("requisitos", "sede") and aplica("sede") and _vacio(datos.get("sede")):
            errores["sede"] = "Este tipo de cotización exige la sede."

        # Con AIU el IVA lo fija la norma (`validar_aiu`), no la plantilla.
        if (
            not datos.get("aplica_aiu")
            and aplica("iva_porcentaje")
            and not reglas.flag("impuestos", "iva_editable")
        ):
            fijo = reglas.dec("impuestos", "iva_defecto_pct")
            if _dec(datos.get("iva_porcentaje")) != fijo:
                errores["iva_porcentaje"] = (
                    f"El IVA de este tipo de cotización es fijo ({fijo:g} %)."
                )

        maximo = reglas.dec("impuestos", "aiu_maximo_pct")
        if maximo > 0 and datos.get("aplica_aiu", True) and aplica(*_CAMPOS_AIU, "aplica_aiu"):
            total = sum(_dec(datos.get(c)) for c in _CAMPOS_AIU)
            if total > maximo:
                errores["porcentaje_aiu_admin"] = (
                    f"El AIU total ({total:g} %) supera el máximo de este tipo ({maximo:g} %)."
                )
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def validar_aiu(datos: dict, enviados=None) -> None:
        """Rige toda cotizacion con AIU, tenga o no plantilla. `enviados` como en `validar_datos`."""
        claves = ("aplica_aiu", "iva_porcentaje", *_CAMPOS_AIU)
        if not datos.get("aplica_aiu") or (
            enviados is not None and not any(c in enviados for c in claves)
        ):
            return
        errores = _errores_aiu(datos.get("iva_porcentaje"), datos.get("porcentaje_aiu_utilidad"))
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def validar_utilidad_items(reglas: ReglasCotizacion, utilidades) -> None:
        """Cada utilidad (% por item) debe estar dentro del rango de la plantilla."""
        minima = reglas.dec("items", "utilidad_minima_pct")
        maxima = reglas.dec("items", "utilidad_maxima_pct")
        for utilidad in utilidades:
            valor = _dec(utilidad)
            if minima > 0 and valor < minima:
                raise ValidationError(
                    {
                        "porcentaje_utilidad": "La utilidad del ítem no llega al mínimo de este "
                        f"tipo ({minima:g} %)."
                    }
                )
            if maxima > 0 and valor > maxima:
                raise ValidationError(
                    {
                        "porcentaje_utilidad": "La utilidad del ítem supera el máximo de este "
                        f"tipo ({maxima:g} %)."
                    }
                )

    @staticmethod
    def validar_envio(reglas: ReglasCotizacion | None, cotizacion) -> None:
        """La norma del AIU y lo que la plantilla exige para pedir la aprobacion y enviar."""
        if cotizacion.aplica_aiu:
            errores = _errores_aiu(cotizacion.iva_porcentaje, cotizacion.porcentaje_aiu_utilidad)
            if errores:
                raise ValidationError({"plantilla": list(errores.values())})
        if reglas is None:  # cotizaciones anteriores a las plantillas
            return
        faltan = []
        if reglas.flag("envio", "exige_items") and not cotizacion.items.exists():
            faltan.append("al menos un ítem")
        minimo = reglas.dec("envio", "valor_minimo")
        if minimo > 0 and _dec(cotizacion.total_con_impuestos) < minimo:
            faltan.append(f"un valor mínimo de ${minimo:,.0f}")
        if faltan:
            raise ValidationError(
                {
                    "plantilla": [
                        "La plantilla de este tipo de cotización exige para enviarla: "
                        f"{', '.join(faltan)}."
                    ]
                }
            )


class PlantillaCotizacionService:
    @staticmethod
    def crear(
        *, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None
    ) -> PlantillaCotizacion:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaCotizacion.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaCotizacion.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaCotizacion, datos: dict) -> PlantillaCotizacion:
        """Edita nombre, descripcion, ambito o parametros. Los cotizaciones ya creadas conservan su
        copia, asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaCotizacion.objects.filter(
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
    def duplicar(plantilla: PlantillaCotizacion, nombre: str | None = None) -> PlantillaCotizacion:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaCotizacion.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaCotizacion.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaCotizacion) -> PlantillaCotizacion:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaCotizacion.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaCotizacion) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
