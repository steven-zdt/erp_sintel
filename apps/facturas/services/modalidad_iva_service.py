"""
Modalidad del IVA de una factura (NORMAL / AIU / REVISAR), decision del usuario 2026-11-18.

`clasificar` la reconoce con la evidencia del XML (`aiu.detectar_modalidad_iva`) al cargar la factura o con el
comando `clasificar_modalidad_iva`; nunca pisa una modalidad confirmada a mano. `confirmar` es la salida de
REVISAR: solo ADMIN, con fuente, referencia y motivo, y deja historial. Ningun monto cambia: la factura se
contabiliza igual (decision del usuario), solo se distingue.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.facturas.models import Factura
from apps.facturas.services.aiu import ESQUEMA_IVA, detectar_modalidad_iva, impuestos_por_esquema

logger = logging.getLogger(__name__)

ORIGEN_AUTOMATICA = "AUTOMATICA"
ORIGEN_MANUAL = "MANUAL"


def _txt(valor) -> str | None:
    return None if valor is None else str(valor)


class ModalidadIvaService:
    @staticmethod
    def clasificar(factura: Factura, *, guardar: bool = True, ubl_xml: str | None = None) -> dict:
        """Clasifica la factura. Devuelve {modalidad, base_gravable, motivo, cambio, omitida}.
        `ubl_xml`: el XML ya en mano (la carga lo pasa: la relacion `anexos` puede no estar aun)."""
        # IVA (esquema 01) separado de los otros impuestos del XML: se registra siempre, aun si la modalidad
        # se confirmo a mano (no es una decision, es lo que dice el documento).
        _registrar_impuestos_xml(factura, ubl_xml, guardar=guardar)
        detalle = factura.modalidad_iva_detalle or {}
        if detalle.get("origen") == ORIGEN_MANUAL:
            return {
                "modalidad": factura.modalidad_iva,
                "base_gravable": factura.aiu_base_gravable,
                "motivo": detalle.get("motivo", ""),
                "cambio": False,
                "omitida": True,
            }
        r = detectar_modalidad_iva(factura, ubl_xml=ubl_xml)
        cambio = (factura.modalidad_iva, factura.aiu_base_gravable) != (
            r["modalidad"],
            r["base_gravable"],
        ) or detalle.get("motivo") != r["motivo"]
        if guardar and cambio:
            factura.modalidad_iva = r["modalidad"]
            factura.aiu_base_gravable = r["base_gravable"]
            factura.modalidad_iva_detalle = {
                "origen": ORIGEN_AUTOMATICA,
                "motivo": r["motivo"],
                "evidencias": r["evidencias"],
                "clasificada_en": timezone.now().isoformat(),
                "historial": detalle.get("historial", []),
            }
            factura.save(
                update_fields=[
                    "modalidad_iva",
                    "aiu_base_gravable",
                    "modalidad_iva_detalle",
                    "updated_at",
                ]
            )
            _sincronizar_venta(factura)
        return {**r, "cambio": cambio, "omitida": False}

    @staticmethod
    def clasificar_sin_bloquear(factura: Factura, ubl_xml: str | None = None) -> None:
        """Para la carga: un fallo al clasificar nunca impide guardar la factura."""
        try:
            ModalidadIvaService.clasificar(factura, ubl_xml=ubl_xml)
        except Exception:
            logger.exception(
                "[facturas] no se pudo clasificar la modalidad IVA de %s", factura.numero
            )

    @staticmethod
    def confirmar(
        factura: Factura,
        *,
        modalidad: str,
        fuente: str,
        referencia: str,
        motivo: str,
        usuario=None,
        base_gravable=None,
    ) -> Factura:
        """Confirmacion soportada de la modalidad (sale de REVISAR o corrige una automatica)."""
        errores = {}
        if modalidad not in (Factura.ModalidadIva.NORMAL, Factura.ModalidadIva.AIU):
            errores["modalidad"] = "Confirme NORMAL o AIU."
        for campo, valor in (("fuente", fuente), ("referencia", referencia), ("motivo", motivo)):
            if not (valor or "").strip():
                errores[campo] = "Obligatorio: la confirmacion debe quedar soportada."
        if errores:
            raise ValidationError(errores)

        detalle = dict(factura.modalidad_iva_detalle or {})
        historial = list(detalle.get("historial", []))
        historial.append(
            {
                "en": timezone.now().isoformat(),
                "por": getattr(usuario, "email", "") or str(usuario or ""),
                "de": factura.modalidad_iva,
                "a": modalidad,
                "fuente": fuente.strip(),
                "referencia": referencia.strip(),
                "motivo": motivo.strip(),
            }
        )
        base = factura.aiu_base_gravable
        if modalidad == Factura.ModalidadIva.AIU and base_gravable not in (None, ""):
            base = Decimal(str(base_gravable))
        elif modalidad == Factura.ModalidadIva.NORMAL:
            base = None
        factura.modalidad_iva = modalidad
        factura.aiu_base_gravable = base
        factura.modalidad_iva_detalle = {
            **detalle,
            "origen": ORIGEN_MANUAL,
            "motivo": motivo.strip(),
            "historial": historial,
        }
        factura.save(
            update_fields=[
                "modalidad_iva",
                "aiu_base_gravable",
                "modalidad_iva_detalle",
                "updated_at",
            ]
        )
        # La venta vinculada toma la modalidad confirmada de su factura (la factura manda).
        _sincronizar_venta(factura)
        return factura


def _xml_de(factura: Factura, ubl_xml: str | None) -> str | None:
    if ubl_xml:
        return ubl_xml
    try:
        anexos = factura.anexos
    except Exception:
        return None
    return getattr(anexos, "ubl_xml", None) if anexos else None


def _registrar_impuestos_xml(factura: Factura, ubl_xml: str | None, *, guardar: bool) -> None:
    """Guarda `iva_xml` (esquema 01) y `otros_impuestos_xml` (los demas esquemas) segun el XML."""
    por_esquema = impuestos_por_esquema(_xml_de(factura, ubl_xml))
    if por_esquema is None:
        return
    iva = por_esquema.get(ESQUEMA_IVA, Decimal("0.00"))
    otros = {k: str(v) for k, v in por_esquema.items() if k != ESQUEMA_IVA and v}
    if (factura.iva_xml, factura.otros_impuestos_xml or {}) == (iva, otros):
        return
    factura.iva_xml = iva
    factura.otros_impuestos_xml = otros
    if guardar and factura.pk:
        Factura.objects.filter(pk=factura.pk).update(iva_xml=iva, otros_impuestos_xml=otros)


def _sincronizar_venta(factura: Factura) -> None:
    """La venta vinculada a la factura toma su modalidad (REVISAR no la cambia)."""
    venta = getattr(factura, "venta_origen", None) if _tiene_venta(factura) else None
    if venta is not None:
        from apps.ventas.services.crud_service import VentaCRUDService

        VentaCRUDService.aplicar_modalidad_de_factura(venta, factura)


def _tiene_venta(factura) -> bool:
    try:
        return factura.venta_origen is not None
    except Exception:
        return False


def resumen_modalidad(factura: Factura) -> dict:
    detalle = factura.modalidad_iva_detalle or {}
    return {
        "modalidad": factura.modalidad_iva,
        "es_aiu": factura.modalidad_iva == Factura.ModalidadIva.AIU,
        "base_gravable": _txt(factura.aiu_base_gravable),
        "motivo": detalle.get("motivo", ""),
        "origen": detalle.get("origen", ""),
        "evidencias": detalle.get("evidencias"),
        "historial": detalle.get("historial", []),
    }
