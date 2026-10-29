"""
Plantillas de gobernanza de factura: seleccion de la regla aplicable segun la naturaleza (venta /
compra), versionado, copia historica en cada factura y validacion de su gestion (pago, anulacion).

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError

from apps.facturas.choices.ambito_plantilla import AMBITO_GENERAL, ambito_de
from apps.facturas.models import PlantillaFactura
from apps.facturas.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasFactura,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaFacturaSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaFactura.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaFactura.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaFactura.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(tipo: str | None = None, plantilla_uuid=None):
    """(plantilla | None, ReglasFactura) que aplican a una factura.

    Orden: la plantilla pedida explicitamente > la vigente de la naturaleza > la vigente
    general > los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaFacturaSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasFactura(plantilla.parametros)
    propia = tipo and PlantillaFacturaSelector.activa(tipo)
    if propia:
        return propia, ReglasFactura(propia.parametros)
    general = PlantillaFacturaSelector.activa()
    return general, ReglasFactura(general.parametros if general else None)


def identificar(tipo: str | None, naturaleza: str | None):
    """Identifica el documento cargado (venta, compra, nota credito, nota debito o sin identificar)
    y devuelve (ambito, plantilla | None, ReglasFactura) con las que se procesa.

    Se compara el documento con las plantillas: el tipo UBL (NC / ND) y el rol de la empresa
    (emisor = venta, receptor = compra) deciden el ambito; la plantilla vigente de ese ambito manda y,
    si no hay, la general o los valores por defecto."""
    ambito = ambito_de(tipo, naturaleza)
    plantilla, reglas = resolver(ambito)
    return ambito, plantilla, reglas


def snapshot(plantilla, reglas: ReglasFactura, identificado_como: str | None = None) -> dict:
    """Copia inmutable de la regla usada (se guarda con la factura). `identificado_como` es el
    ambito con el que se reconocio el documento al cargarlo."""
    return {
        "identificado_como": identificado_como
        or (plantilla.ambito if plantilla else AMBITO_GENERAL),
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasFactura | None:
    if not copia:
        return None
    return ReglasFactura(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


def _fecha(valor):
    """Fecha de un dato que puede llegar como texto AAAA-MM-DD (None si no es una fecha)."""
    if isinstance(valor, datetime.date):
        return valor
    try:
        return parse_date(str(valor)) if valor else None
    except ValueError:
        return None


class GobernanzaFactura:
    """Aplica las reglas de una plantilla a la gestion de una factura: pago, anulacion y notas credito."""

    ESTADOS_PAGO_REGISTRADO = ("PAGADA", "PAGO_PARCIAL")

    @staticmethod
    def reglas_de(factura) -> ReglasFactura:
        """Reglas con las que se gestiona la factura: su copia, o las de siempre si es anterior a las
        plantillas (los valores por defecto son el comportamiento previo)."""
        return reglas_de_snapshot(factura.plantilla_snapshot) or ReglasFactura()

    @staticmethod
    def validar_pago(reglas: ReglasFactura, factura, cambios: dict, enviados=None) -> None:
        """Rechaza el pago que no cumple la plantilla. `cambios` trae los valores nuevos; el resto se
        toma de la factura. `enviados` (claves de la peticion) limita a ellas las reglas nuevas, para
        que editar otro dato de una factura ya pagada no choque con lo que nunca se le exigio."""
        estado_pago = cambios.get("estado_pago", factura.estado_pago)
        fecha_pago = _fecha(cambios.get("fecha_pago", factura.fecha_pago))
        errores = {}

        if estado_pago == "PAGADA" and not fecha_pago and reglas.flag("pago", "exige_fecha_pago"):
            errores["fecha_pago"] = 'El estado de pago "Pagada" requiere una fecha_pago.'

        emision = factura.fecha_emision.date() if factura.fecha_emision else None
        if fecha_pago:
            if (
                emision
                and fecha_pago < emision
                and not reglas.flag("pago", "admite_antes_de_emision")
            ):
                errores["fecha_pago"] = (
                    "La fecha de pago no puede ser anterior a la fecha de emision de la factura."
                )
            elif fecha_pago > timezone.localdate() and not reglas.flag(
                "pago", "admite_fecha_futura"
            ):
                errores["fecha_pago"] = "La fecha de pago no puede ser una fecha futura."
            else:
                plazo = int(reglas.dec("pago", "plazo_maximo_dias"))
                if plazo > 0 and emision and (fecha_pago - emision).days > plazo:
                    errores["fecha_pago"] = (
                        f"El pago ({(fecha_pago - emision).days} días tras la emisión) supera "
                        f"el plazo máximo de este tipo de factura ({plazo})."
                    )

        def aplica(*claves) -> bool:
            return enviados is None or any(c in enviados for c in claves)

        if estado_pago in GobernanzaFactura.ESTADOS_PAGO_REGISTRADO:
            sede = cambios["sede"] if "sede" in cambios else factura.sede_id
            if reglas.flag("pago", "exige_sede") and aplica("estado_pago", "sede") and not sede:
                errores["sede"] = "Este tipo de factura exige la sede para registrar el pago."
            categoria = cambios.get("categoria", factura.categoria)
            if (
                reglas.flag("pago", "exige_categoria_definida")
                and aplica("estado_pago", "categoria")
                and categoria == "MIXTO"
            ):
                errores["categoria"] = (
                    "Este tipo de factura exige clasificarla como productos o servicios "
                    "antes de registrar el pago."
                )
            forma = cambios.get("forma_pago", factura.forma_pago)
            if (
                reglas.flag("pago", "exige_forma_pago")
                and aplica("estado_pago", "forma_pago")
                and _vacio(forma)
            ):
                errores["forma_pago"] = (
                    "Este tipo de factura exige la forma de pago para registrar el pago."
                )
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def validar_carga(reglas: ReglasFactura, *, tipo: str, cufe, original_encontrada: bool) -> None:
        """Lo que la plantilla del tipo de documento exige para recibirlo. Se aplica solo a la carga
        (importacion de XML / correo): la nota credito siempre exige su factura original."""
        errores = {}
        if reglas.flag("identificacion", "exige_cufe") and not cufe:
            errores["cufe"] = "Este tipo de documento exige el CUFE / CUDE."
        if tipo == "ND" and reglas.flag("identificacion", "exige_factura_original"):
            if not original_encontrada:
                errores["factura_original"] = (
                    "Esta nota débito exige su factura original y no está en el sistema."
                )
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def validar_anulacion(reglas: ReglasFactura, factura) -> None:
        """Lo que la plantilla exige para anular la factura a mano."""
        if reglas.flag("anulacion", "no_anular_si_pagada") and factura.estado_pago == "PAGADA":
            raise ValidationError(
                {
                    "detail": "La plantilla de este tipo de factura no permite anularla estando "
                    "pagada: revierta primero el pago.",
                    "error": "plantilla_no_permite_anular",
                }
            )

    @staticmethod
    def nota_total_anula(factura) -> bool:
        return GobernanzaFactura.reglas_de(factura).flag("anulacion", "nota_total_anula")


class PlantillaFacturaService:
    @staticmethod
    def crear(
        *, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None
    ) -> PlantillaFactura:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaFactura.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaFactura.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaFactura, datos: dict) -> PlantillaFactura:
        """Edita nombre, descripcion, ambito o parametros. Las facturas ya cargadas conservan su
        copia, asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaFactura.objects.filter(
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
    def duplicar(plantilla: PlantillaFactura, nombre: str | None = None) -> PlantillaFactura:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaFactura.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaFactura.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaFactura) -> PlantillaFactura:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaFactura.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaFactura) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
