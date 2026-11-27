# apps/contabilidad/integracion/extractores/retenciones_cliente.py
"""
Retenciones que el cliente practico sobre una factura de venta YA causada (Modelo Pull).

Cuando la retencion existe antes de contabilizar la factura, el extractor de facturas la incluye en
el asiento de la venta (CxC por el neto) y el Contabilizador la enlaza (`Retencion.asiento_contable`).
Si se registra despues (el cliente la informa al pagar o en su estado de cuenta), la venta ya quedo
con la CxC por el total: este extractor emite el ajuste

    DEBE  anticipo del impuesto retenido (RETEFUENTE / RETEICA / RETEIVA)
    HABER CXC_CLIENTES

con las mismas reglas contables de la venta (`VENTA_FACTURA`). Documento origen:
`contabilidad.Retencion` (idempotente por retencion). La fecha es la de la factura si su periodo
sigue abierto; si ya se cerro, la de hoy (no se reabre un periodo cerrado).
"""

import logging
from datetime import date
from decimal import Decimal

from django.utils import timezone

from apps.contabilidad.models import AsientoContable, PeriodoContable, Retencion

from ..dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from .base import AbstractExtractor, DocumentoEnriquecido

logger = logging.getLogger(__name__)

APP = "contabilidad"
MODELO = "Retencion"
TIPOS = ("RETEFUENTE", "RETEICA", "RETEIVA")


def _fecha_contable(fecha: date, fecha_previa: date | None = None) -> date:
    """La del documento si su periodo sigue abierto; si no, la que ya tenia el asiento o, si es nuevo, hoy."""
    abierto = PeriodoContable.objects.filter(
        fecha_inicio__lte=fecha, fecha_fin__gte=fecha, estado="ABIERTO"
    ).exists()
    return fecha if abierto else fecha_previa or timezone.localdate()


class ExtractorRetencionesCliente(AbstractExtractor):
    def _pendientes(self):
        from apps.facturas.models import Factura

        hechos = set(
            AsientoContable.objects.filter(
                documento_origen_app=APP,
                documento_origen_modelo=MODELO,
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )
        candidatas = list(
            Retencion.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                tipo__in=TIPOS,
                reversada=False,
                asiento_contable__isnull=True,
                monto__gt=0,
            )
            .exclude(id__in=hechos)
            .order_by("id")
        )
        if not candidatas:
            return []
        ids = {r.documento_origen_id for r in candidatas}
        facturas = {
            f.id: f for f in Factura.objects.filter(id__in=ids, naturaleza=Factura.Naturaleza.VENTA)
        }
        # Solo facturas ya causadas: si la venta aun no tiene asiento, su extractor incluye la retencion.
        causadas = set(
            AsientoContable.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id__in=list(facturas),
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )
        return [
            (r, facturas[r.documento_origen_id])
            for r in candidatas
            if r.documento_origen_id in facturas and r.documento_origen_id in causadas
        ]

    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        return [self._mapear_a_dto(r, f) for r, f in self._pendientes()]

    def _mapear_a_dto(self, r: Retencion, factura) -> TransaccionEconomica:
        fecha = _fecha_contable(timezone.localtime(factura.fecha_emision).date(), self.fecha_previa)
        monto = r.monto.quantize(Decimal("0.01"))
        return TransaccionEconomica(
            tipo=TipoTransaccion.VENTA_FACTURA,
            fecha=fecha,
            descripcion=f"{r.tipo} practicada por el cliente sobre la factura {factura.numero}",
            tercero=TerceroSnapshot(
                tipo=TipoTercero.CLIENTE,
                id_origen=0,
                nit=factura.receptor_nit,
                razon_social=factura.receptor_razon_social,
            ),
            lineas=[
                LineaTransaccion(concepto=r.tipo, monto=monto, lado="DEBE"),
                LineaTransaccion(concepto="CXC_CLIENTES", monto=monto, lado="HABER"),
            ],
            documento_origen=DocumentoOrigen(
                app_label=APP,
                modelo=MODELO,
                id=r.id,
                numero=f"RET-{factura.numero}-{r.tipo}",
            ),
            observaciones=r.notas or "",
        )

    def contabilizar_pendientes(self) -> dict:
        resultados = super().contabilizar_pendientes()
        # La retencion queda enlazada a su asiento de ajuste (lo lee el F-350 y evita que un asiento
        # posterior de la misma factura la vuelva a tomar).
        for asiento in AsientoContable.objects.filter(
            documento_origen_app=APP,
            documento_origen_modelo=MODELO,
            documento_origen_reversado=False,
        ).only("id", "documento_origen_id"):
            Retencion.objects.filter(
                id=asiento.documento_origen_id, asiento_contable__isnull=True
            ).update(asiento_contable=asiento)
        return resultados

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        # Los ajustes se ven en el Libro Diario por su asiento; no hay un documento propio que listar.
        return []
