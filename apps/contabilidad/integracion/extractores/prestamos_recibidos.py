# apps/contabilidad/integracion/extractores/prestamos_recibidos.py
"""
Prestamos de socios a la empresa (Modelo Pull; decision del usuario 2026-11-12).

Lee las aplicaciones bancarias PRESTAMO_RECIBIDO (el dinero que entro por el extracto, registrado con
`bancos.PrestamoRecibidoService`) y emite

    DEBE  BANCOS_PRESTAMO_RECIBIDO   (111005, el banco del extracto)
    HABER DEUDA_SOCIOS               (235510 Deudas con socios)

Documento origen: `bancos.MovimientoBancarioAplicacion` (idempotente por aplicacion). La fecha es la del
movimiento si su periodo sigue abierto; si ya se cerro, la de hoy (no se reabre un periodo cerrado). Lo que
la empresa le devuelve al socio lo contabiliza el extractor de pagos a proveedores contra la misma 235510.
"""

import logging
from datetime import date
from decimal import Decimal

from apps.bancos.models import MovimientoBancarioAplicacion
from apps.contabilidad.models import AsientoContable

from ..dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from .base import AbstractExtractor, DocumentoEnriquecido, ParaRevision
from .retenciones_cliente import _fecha_contable

logger = logging.getLogger(__name__)

APP = "bancos"
MODELO = "MovimientoBancarioAplicacion"


class ExtractorPrestamosRecibidos(AbstractExtractor):
    def _pendientes(self):
        hechos = set(
            AsientoContable.objects.filter(
                documento_origen_app=APP,
                documento_origen_modelo=MODELO,
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )
        return list(
            MovimientoBancarioAplicacion.objects.filter(tipo_referencia="PRESTAMO_RECIBIDO")
            .exclude(id__in=hechos)
            .select_related("transaccion")
            .order_by("transaccion__fecha", "id")
        )

    def _con_deuda(self):
        """(aplicacion, deuda en CxP o None) de los prestamos sin asiento."""
        from apps.proveedores.models import CuentasPagar

        apls = self._pendientes()
        deudas = {
            c.uuid: c
            for c in CuentasPagar.objects.filter(
                uuid__in=[a.referencia_uuid for a in apls]
            ).select_related("proveedor")
        }
        return [(a, deudas.get(a.referencia_uuid)) for a in apls]

    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        dtos = []
        for a, cxp in self._con_deuda():
            if cxp is None:
                logger.warning("prestamo sin deuda en CxP: aplicacion %s", a.id)
                continue
            dtos.append(self._mapear_a_dto(a, cxp))
        return dtos

    def revision_manual(self) -> list[ParaRevision]:
        return [
            ParaRevision(
                f"Prestamo recibido {a.monto_aplicado:,.2f}",
                a.transaccion.fecha,
                "no tiene su deuda en cuentas por pagar",
            )
            for a, cxp in self._con_deuda()
            if cxp is None
        ]

    def _mapear_a_dto(self, a, cxp) -> TransaccionEconomica:
        socio = cxp.proveedor
        monto = a.monto_aplicado.quantize(Decimal("0.01"))
        return TransaccionEconomica(
            tipo=TipoTransaccion.PRESTAMO_RECIBIDO,
            fecha=_fecha_contable(a.transaccion.fecha, self.fecha_previa),
            descripcion=(
                f"Prestamo de {socio.razon_social} a la empresa "
                f"(extracto {a.transaccion.fecha:%d/%m/%Y}, {cxp.numero_factura})"
            ),
            tercero=TerceroSnapshot(
                tipo=TipoTercero.PROVEEDOR,
                id_origen=socio.id,
                nit=socio.numero_documento,
                razon_social=socio.razon_social,
            ),
            lineas=[
                LineaTransaccion(concepto="BANCOS_PRESTAMO_RECIBIDO", monto=monto, lado="DEBE"),
                LineaTransaccion(concepto="DEUDA_SOCIOS", monto=monto, lado="HABER"),
            ],
            documento_origen=DocumentoOrigen(
                app_label=APP, modelo=MODELO, id=a.id, numero=cxp.numero_factura
            ),
            observaciones=a.notas or "",
        )

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        # Se ven en el Libro Diario por su asiento; no hay un documento propio que listar.
        return []
