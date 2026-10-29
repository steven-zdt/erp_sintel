"""
Plantillas de gobernanza de venta: seleccion de la regla aplicable a un tipo de persona del cliente,
versionado, copia historica en cada venta y validacion de lo que debe traer.

`resolver()` devuelve las reglas que aplican; sin plantilla se usan los valores por defecto, que son
el comportamiento de siempre.
"""

import datetime
import uuid as uuid_mod
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError

from apps.ventas.choices.ambito_plantilla import AMBITO_GENERAL
from apps.ventas.models import PlantillaVenta
from apps.ventas.services.plantilla_parametros import (
    CODIGOS_AMBITO,
    ReglasVenta,
    validar_parametros,
)

SIN_PLANTILLA = "Valores por defecto del sistema"


class PlantillaVentaSelector:
    @staticmethod
    def activa(ambito: str = AMBITO_GENERAL):
        return PlantillaVenta.objects.filter(activa=True, ambito=ambito).first()

    @staticmethod
    def por_uuid(plantilla_uuid):
        try:
            # El formato se valida antes: un UUID mal formado reventaria el filtro (500).
            return PlantillaVenta.objects.get(uuid=uuid_mod.UUID(str(plantilla_uuid)))
        except PlantillaVenta.DoesNotExist, ValueError:
            raise ValidationError({"plantilla_uuid": "La plantilla no existe."}) from None


def resolver(tipo: str | None = None, plantilla_uuid=None):
    """(plantilla | None, ReglasVenta) que aplican a una venta.

    Orden: la plantilla pedida explicitamente > la vigente del tipo de persona del cliente > la vigente
    general > los valores por defecto del sistema."""
    if plantilla_uuid:
        plantilla = PlantillaVentaSelector.por_uuid(plantilla_uuid)
        return plantilla, ReglasVenta(plantilla.parametros)
    propia = tipo and PlantillaVentaSelector.activa(tipo)
    if propia:
        return propia, ReglasVenta(propia.parametros)
    general = PlantillaVentaSelector.activa()
    return general, ReglasVenta(general.parametros if general else None)


def snapshot(plantilla, reglas: ReglasVenta) -> dict:
    """Copia inmutable de la regla usada (se guarda con la venta)."""
    return {
        "uuid": str(plantilla.uuid) if plantilla else None,
        "nombre": plantilla.nombre if plantilla else SIN_PLANTILLA,
        "version": plantilla.version if plantilla else None,
        "ambito": plantilla.ambito if plantilla else AMBITO_GENERAL,
        "parametros": reglas.datos,
    }


def reglas_de_snapshot(copia: dict | None) -> ReglasVenta | None:
    if not copia:
        return None
    return ReglasVenta(copia.get("parametros"))


def _vacio(valor) -> bool:
    return valor in (None, "", [], {}) or (isinstance(valor, str) and not valor.strip())


def _dec(valor) -> Decimal:
    return Decimal(str(valor or 0))


def _fecha(valor):
    """Fecha de un dato que puede llegar como texto AAAA-MM-DD (None si no es una fecha)."""
    if isinstance(valor, datetime.date):
        return valor
    try:
        return parse_date(str(valor)) if valor else None
    except ValueError:
        return None


class GobernanzaVenta:
    """Aplica las reglas de una plantilla a los datos, los items y la facturacion de una venta."""

    @staticmethod
    def datos_finales(instancia, cambios: dict) -> dict:
        """Valores de la venta tal como quedarian tras el cambio (los de la instancia mezclados
        con los enviados)."""
        base = {}
        if instancia is not None:
            base = {
                "fecha_emision": instancia.fecha_emision,
                "fecha_vencimiento": instancia.fecha_vencimiento,
                "proyecto": instancia.proyecto_id,
                "observaciones": instancia.observaciones,
                "total_neto": instancia.total_neto,
            }
        return {**base, **cambios}

    @staticmethod
    def total_de_items(items) -> Decimal:
        """Subtotal + IVA de los items enviados (misma cuenta que VentaCRUDService)."""
        total = Decimal("0")
        for item in items:
            linea = _dec(item.get("cantidad", "1")) * _dec(item.get("precio_unitario"))
            total += linea + linea * _dec(item.get("porcentaje_iva")) / Decimal("100")
        return total

    @staticmethod
    def validar_datos(reglas: ReglasVenta, datos: dict, items=None, enviados=None) -> None:
        """Rechaza la venta que no cumple la plantilla. `datos` trae los valores ya completos;
        `items` (los enviados, o None si no cambian) se evaluan aparte; `enviados` (claves de la
        peticion, o None al crear) limita a ellas las reglas, para que editar una nota no choque
        con una regla que la venta nunca cumplio."""

        def aplica(*claves) -> bool:
            return enviados is None or any(c in enviados for c in claves)

        errores = {}
        for clave in ("fecha_vencimiento", "proyecto", "observaciones"):
            if reglas.flag("requisitos", clave) and aplica(clave) and _vacio(datos.get(clave)):
                errores[clave] = f"Este tipo de venta exige: {clave.replace('_', ' ')}."

        maximo = reglas.dec("limites", "valor_maximo")
        total = (
            GobernanzaVenta.total_de_items(items)
            if items is not None
            else _dec(datos.get("total_neto"))
        )
        if maximo > 0 and (items is not None or enviados is None) and total > maximo:
            errores["items"] = (
                f"El total de la venta (${total:,.0f}) supera el máximo de este tipo (${maximo:,.0f})."
            )

        plazo = int(reglas.dec("limites", "plazo_maximo_dias"))
        emision, vencimiento = (
            _fecha(datos.get("fecha_emision")),
            _fecha(datos.get("fecha_vencimiento")),
        )
        if (
            plazo > 0
            and emision
            and vencimiento
            and aplica("fecha_emision", "fecha_vencimiento")
            and (vencimiento - emision).days > plazo
        ):
            errores["fecha_vencimiento"] = (
                f"El plazo ({(vencimiento - emision).days} días) supera el máximo de este tipo ({plazo})."
            )

        if items is not None:
            tope = int(reglas.dec("limites", "items_maximos"))
            if tope > 0 and len(items) > tope:
                errores["items"] = (
                    f"La venta tiene {len(items)} ítems; el máximo de este tipo es {tope}."
                )
            iva_max = reglas.dec("limites", "iva_maximo_pct")
            if iva_max > 0 and any(_dec(i.get("porcentaje_iva")) > iva_max for i in items):
                errores["items"] = f"Un ítem supera el IVA máximo de este tipo ({iva_max:g} %)."
        if errores:
            raise ValidationError(errores)

    @staticmethod
    def validar_facturacion(reglas: ReglasVenta, venta) -> None:
        """Lo que la plantilla exige para vincular la factura a la venta."""
        faltan = []
        if reglas.flag("facturacion", "exige_proyecto") and not venta.proyecto_id:
            faltan.append("proyecto")
        if reglas.flag("facturacion", "exige_fecha_vencimiento") and not venta.fecha_vencimiento:
            faltan.append("fecha de vencimiento")
        if faltan:
            raise ValidationError(
                {
                    "detail": "La plantilla de este tipo de venta exige para vincular la factura: "
                    f"{', '.join(faltan)}.",
                    "error": "plantilla_exige_requisitos",
                }
            )


class PlantillaVentaService:
    @staticmethod
    def crear(*, nombre, descripcion="", ambito=AMBITO_GENERAL, parametros=None) -> PlantillaVenta:
        nombre = (nombre or "").strip()
        if not nombre:
            raise ValidationError({"nombre": "El nombre es obligatorio."})
        if ambito not in CODIGOS_AMBITO:
            raise ValidationError({"ambito": "Ámbito no válido."})
        version = (
            PlantillaVenta.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaVenta.objects.create(
            nombre=nombre,
            version=version,
            descripcion=descripcion or "",
            ambito=ambito,
            parametros=validar_parametros(parametros),
        )

    @staticmethod
    def actualizar(plantilla: PlantillaVenta, datos: dict) -> PlantillaVenta:
        """Edita nombre, descripcion, ambito o parametros. Los ventas ya creados conservan su
        copia, asi editar una plantilla en uso no altera el historico."""
        if "nombre" in datos:
            nuevo = (datos["nombre"] or "").strip()
            if not nuevo:
                raise ValidationError({"nombre": "El nombre es obligatorio."})
            if (
                nuevo != plantilla.nombre
                and PlantillaVenta.objects.filter(nombre=nuevo, version=plantilla.version).exists()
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
    def duplicar(plantilla: PlantillaVenta, nombre: str | None = None) -> PlantillaVenta:
        """Version nueva (inactiva) con los mismos parametros: se edita y luego se activa."""
        nombre = (nombre or plantilla.nombre).strip()
        version = (
            PlantillaVenta.objects.filter(nombre=nombre).aggregate(m=Max("version"))["m"] or 0
        ) + 1
        return PlantillaVenta.objects.create(
            nombre=nombre,
            version=version,
            descripcion=plantilla.descripcion,
            ambito=plantilla.ambito,
            parametros=validar_parametros(plantilla.parametros),
        )

    @staticmethod
    @transaction.atomic
    def activar(plantilla: PlantillaVenta) -> PlantillaVenta:
        """La deja vigente para su ambito y desactiva la anterior (queda como historica)."""
        PlantillaVenta.objects.filter(activa=True, ambito=plantilla.ambito).exclude(
            pk=plantilla.pk
        ).update(activa=False)
        plantilla.activa = True
        plantilla.vigente_desde = datetime.date.today()
        plantilla.save(update_fields=["activa", "vigente_desde", "updated_at"])
        return plantilla

    @staticmethod
    def eliminar(plantilla: PlantillaVenta) -> None:
        if plantilla.activa:
            raise ValidationError(
                {"detail": "No se elimina la plantilla vigente: active otra primero."}
            )
        plantilla.delete()
