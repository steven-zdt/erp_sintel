"""
Aplicacion controlada de una propuesta de correccion DIAN aprobada (conector DIAN, Fase 5).

Es el UNICO camino por el que una propuesta toca el ERP, y es deliberadamente estrecho:

- ACEPTAR_DIFERENCIA: deja constancia (APLICADA); no cambia nada.
- CARGAR_XML: no descarga ni crea nada. Solo se da por aplicada cuando el XML ya se cargo por el camino
  habitual (upload-ubl / ingesta por correo) y existe una factura con ese CUFE; se vincula en el resultado.
- CORREGIR_DATOS: unicamente sobre facturas creadas desde un listado DIAN (`DIAN_LISTADO`, sin XML). Una factura
  con XML no se corrige: sus campos son inmutables por regla del modulo (`XML_IMMUTABLE_FIELDS`); lo correcto
  es cargar el XML correcto. Ademas se exige: factura sin cambios desde la propuesta (hash), sin asiento contable
  y fuera de periodos contables cerrados (el actual y el de la nueva fecha).

Solo un ADMIN aplica, con bloqueo de fila y una sola vez; cada aplicacion deja su evento y su `resultado`.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.apps import apps as django_apps
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.facturas.models import Factura, PropuestaCorreccion
from apps.facturas.services.crud_service import FacturaCRUDService
from apps.facturas.services.propuesta_dian_service import _es_admin, _evento, hash_factura

logger = logging.getLogger("facturas.aplicacion_dian")

T = PropuestaCorreccion.Tipo
S = PropuestaCorreccion.Estado


def _error(campo: str, mensaje: str) -> ValidationError:
    return ValidationError({campo: mensaje})


class AplicacionDianService:
    @staticmethod
    def aplicar(propuesta: PropuestaCorreccion, *, perfil, user) -> PropuestaCorreccion:
        if not _es_admin(user):
            raise PermissionDenied("Solo un ADMIN aplica propuestas.")
        with transaction.atomic():
            p = (
                PropuestaCorreccion.objects.select_for_update(of=("self",))
                .select_related("linea__factura")
                .get(pk=propuesta.pk)
            )
            if p.estado == S.APLICADA:
                raise _error("estado", "La propuesta ya fue aplicada.")
            if p.estado != S.APROBADA:
                raise _error(
                    "estado",
                    f"Solo se aplica una propuesta aprobada (esta esta {p.get_estado_display().lower()}).",
                )
            if p.tipo == T.ACEPTAR_DIFERENCIA:
                resultado = AplicacionDianService._aceptar(p)
            elif p.tipo == T.CARGAR_XML:
                resultado = AplicacionDianService._cargar_xml(p)
            else:
                resultado = AplicacionDianService._corregir(p)

            anterior = p.estado
            p.estado = S.APLICADA
            p.resultado = resultado
            p.save(update_fields=["estado", "resultado", "updated_at"])
            _evento(p, perfil, "APLICAR", anterior, resultado.get("resumen", ""))
        logger.info("propuesta_dian_aplicada", extra={"propuesta": str(p.uuid), "tipo": p.tipo})
        return p

    # ------------------------------------------------------------------ por tipo
    @staticmethod
    def _factura_sin_cambios(p: PropuestaCorreccion) -> Factura:
        """La factura de la linea, bloqueada y comprobada contra el hash de cuando se propuso."""
        factura = p.linea.factura
        if factura is None:
            raise _error("factura", "La linea ya no tiene una factura del ERP asociada.")
        factura = Factura.objects.select_for_update().get(pk=factura.pk)
        if hash_factura(factura) != p.hash_documento:
            raise _error(
                "documento",
                "La factura cambio desde que se propuso. Crea otra propuesta con los datos actuales.",
            )
        return factura

    @staticmethod
    def _aceptar(p: PropuestaCorreccion) -> dict:
        AplicacionDianService._factura_sin_cambios(p)
        return {"resumen": "Diferencia aceptada; el ERP no se modifico.", "cambios": []}

    @staticmethod
    def _cargar_xml(p: PropuestaCorreccion) -> dict:
        cufe = (p.valores_propuestos or {}).get("cufe") or ""
        factura = Factura.objects.filter(cufe=cufe).first() if cufe else None
        if factura is None:
            raise _error(
                "xml",
                "Todavia no hay una factura con ese CUFE: carga primero el XML (cargar facturas o "
                "ingesta por correo) y vuelve a aplicar.",
            )
        return {
            "resumen": f"El XML ya esta cargado: factura {factura.numero}.",
            "factura_uuid": str(factura.uuid),
            "cambios": [],
        }

    @staticmethod
    def _corregir(p: PropuestaCorreccion) -> dict:
        factura = AplicacionDianService._factura_sin_cambios(p)
        if factura.source_system != Factura.SourceSystem.DIAN_LISTADO:
            raise _error(
                "factura",
                "La factura viene de un XML y sus datos son inmutables: carga el XML correcto o acepta la "
                "diferencia en lugar de corregirla.",
            )
        AplicacionDianService._exigir_sin_asiento(factura)
        cambios, actualizacion = AplicacionDianService._preparar(
            factura, p.valores_propuestos or {}
        )
        if not cambios:
            raise _error(
                "valores", "La propuesta ya no cambia nada: la factura coincide con la DIAN."
            )
        AplicacionDianService._exigir_periodos_abiertos(factura, actualizacion)
        FacturaCRUDService.actualizar(factura, actualizacion)
        return {
            "resumen": "Factura corregida: " + ", ".join(c["campo"] for c in cambios) + ".",
            "factura_uuid": str(factura.uuid),
            "cambios": cambios,
        }

    # ------------------------------------------------------------------ comprobaciones
    @staticmethod
    def _exigir_sin_asiento(factura: Factura) -> None:
        Asiento = django_apps.get_model("contabilidad", "AsientoContable")
        if Asiento.objects.filter(
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=factura.pk,
            documento_origen_reversado=False,
        ).exists():
            raise _error(
                "contabilidad",
                "La factura ya tiene asiento contable: corregirla lo dejaria desfasado. Reversa el asiento "
                "primero.",
            )

    @staticmethod
    def _exigir_periodos_abiertos(factura: Factura, actualizacion: dict) -> None:
        from apps.contabilidad.services.selectors import verificar_periodo_cerrado

        fechas = [factura.fecha_emision]
        if "fecha_emision" in actualizacion:
            fechas.append(actualizacion["fecha_emision"])
        for f in fechas:
            cerrado, periodo = verificar_periodo_cerrado(f)
            if cerrado:
                raise _error(
                    "periodo",
                    f"La fecha {timezone.localtime(f).date().isoformat()} cae en el periodo contable "
                    f"'{periodo}', que esta CERRADO.",
                )

    @staticmethod
    def _preparar(factura: Factura, propuestos: dict) -> tuple[list[dict], dict]:
        """Convierte lo propuesto en cambios reales; descarta lo que ya coincide."""
        cambios: list[dict] = []
        actualizacion: dict = {}
        for campo, valor in propuestos.items():
            if campo == "total":
                try:
                    nuevo = Decimal(str(valor))
                except InvalidOperation as exc:
                    raise _error("total", "El total propuesto no es un numero valido.") from exc
                if nuevo < 0:
                    raise _error("total", "El total propuesto no puede ser negativo.")
                if nuevo != factura.total:
                    cambios.append(
                        {"campo": "total", "antes": str(factura.total), "despues": str(nuevo)}
                    )
                    actualizacion["total"] = nuevo
            elif campo == "fecha":
                try:
                    dia = date.fromisoformat(str(valor)[:10])
                except ValueError as exc:
                    raise _error("fecha", "La fecha propuesta no es valida.") from exc
                actual = timezone.localtime(factura.fecha_emision)
                if dia != actual.date():
                    nueva = timezone.make_aware(datetime.combine(dia, actual.time()))
                    cambios.append(
                        {
                            "campo": "fecha",
                            "antes": actual.date().isoformat(),
                            "despues": dia.isoformat(),
                        }
                    )
                    actualizacion["fecha_emision"] = nueva
            elif campo in ("emisor_nit", "receptor_nit"):
                nuevo = str(valor or "").strip()
                if not nuevo:
                    raise _error(campo, "El NIT propuesto esta vacio.")
                if nuevo != getattr(factura, campo):
                    cambios.append(
                        {"campo": campo, "antes": getattr(factura, campo), "despues": nuevo}
                    )
                    actualizacion[campo] = nuevo
            else:
                raise _error("valores", f"El campo '{campo}' no se puede aplicar.")
        return cambios, actualizacion
