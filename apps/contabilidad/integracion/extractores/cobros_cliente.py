# apps/contabilidad/integracion/extractores/cobros_cliente.py
import logging
from datetime import date
from decimal import Decimal

from apps.clientes.models import PagoCliente
from apps.contabilidad.models import AsientoContable

from ..dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from .base import AbstractExtractor, DocumentoEnriquecido, MovimientoResumen

logger = logging.getLogger(__name__)

APP = "clientes"
MODELO = "PagoCliente"


class ExtractorCobrosCliente(AbstractExtractor):
    """
    Cobros a clientes (Recibo de Caja): cancela la cuenta por cobrar contra el banco (G6-02).

    Lee `clientes.PagoCliente` con `contabilizar=True` que aun no tienen asiento. Un cobro con
    monto negativo (reverso) invierte los lados del asiento. Si la factura de venta tiene
    retenciones, la cuenta por cobrar registrada fue el NETO (total menos retenciones), asi que el
    cobro se lleva a esa misma proporcion: la parte retenida ya quedo como anticipo de impuestos.
    """

    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        hechos = set(
            AsientoContable.objects.filter(
                documento_origen_app=APP,
                documento_origen_modelo=MODELO,
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )
        cobros = (
            PagoCliente.objects.filter(contabilizar=True)
            .exclude(id__in=hechos)
            .exclude(monto=0)
            .select_related("cartera", "cartera__cliente")
            .order_by("fecha", "id")
        )
        factor = self._factores_neto(cobros)
        return [self._mapear_a_dto(c, factor.get(c.cartera_id, Decimal("1"))) for c in cobros]

    @staticmethod
    def _factores_neto(cobros) -> dict[int, Decimal]:
        """neto/total de cada factura con retenciones (1 si no tiene factura o no retiene)."""
        from apps.facturas.models import Factura

        uuids = {c.cartera.factura_uuid for c in cobros if c.cartera.factura_uuid}
        facturas = {f.uuid: f for f in Factura.objects.filter(uuid__in=uuids)}
        factores = {}
        for c in cobros:
            f = facturas.get(c.cartera.factura_uuid)
            if not f or not f.total:
                continue
            retenido = f.total_retencion_fuente + f.total_reteica + f.total_reteiva
            if retenido > 0:
                factores[c.cartera_id] = (f.total - retenido) / f.total
        return factores

    def _mapear_a_dto(self, cobro: PagoCliente, factor: Decimal) -> TransaccionEconomica:
        cartera = cobro.cartera
        cliente = cartera.cliente
        valor = (abs(cobro.monto) * factor).quantize(Decimal("0.01"))
        reverso = cobro.monto < 0
        lado_cxc, lado_banco = ("DEBE", "HABER") if reverso else ("HABER", "DEBE")
        return TransaccionEconomica(
            tipo=TipoTransaccion.RECAUDO_CLIENTE,
            fecha=cobro.fecha,
            descripcion=f"{'Reverso de cobro' if reverso else 'Cobro'} factura {cartera.numero_factura}",
            tercero=TerceroSnapshot(
                tipo=TipoTercero.CLIENTE,
                id_origen=cliente.id,
                nit=cliente.numero_documento,
                razon_social=cliente.razon_social,
            ),
            lineas=[
                LineaTransaccion(concepto="BANCOS_RECAUDO_CLIENTE", monto=valor, lado=lado_banco),
                LineaTransaccion(concepto="CXC_CLIENTES", monto=valor, lado=lado_cxc),
            ],
            documento_origen=DocumentoOrigen(
                app_label=APP,
                modelo=MODELO,
                id=cobro.id,
                numero=f"COBRO-{cartera.numero_factura}-{cobro.id}",
            ),
            observaciones=cobro.observaciones,
        )

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        cobros = list(
            PagoCliente.objects.filter(contabilizar=True, fecha__range=(fecha_inicio, fecha_fin))
            .exclude(monto=0)
            .select_related("cartera", "cartera__cliente")
            .order_by("fecha", "id")
        )
        asientos = {
            a.documento_origen_id: a
            for a in AsientoContable.objects.filter(
                documento_origen_app=APP,
                documento_origen_modelo=MODELO,
                documento_origen_id__in=[c.id for c in cobros],
            ).prefetch_related("movimientos", "movimientos__cuenta")
        }
        res = []
        for c in cobros:
            dto = DocumentoEnriquecido(
                app_label=APP,
                app_display="Clientes",
                modelo=MODELO,
                documento_id=c.id,
                numero=f"COBRO-{c.cartera.numero_factura}-{c.id}",
                fecha=c.fecha,
                tipo_comprobante="RC",
                tipo_comprobante_display="Recibo de Caja",
                tercero_nit=c.cartera.cliente.numero_documento,
                tercero_nombre=c.cartera.cliente.razon_social,
                subtotal=c.monto,
                impuestos=Decimal("0"),
                total=c.monto,
            )
            asiento = asientos.get(c.id)
            if asiento:
                dto.estado_contable = "CONTABILIZADO"
                dto.asiento_uuid = str(asiento.uuid)
                dto.asiento_numero = asiento.numero
                dto.movimientos = [
                    MovimientoResumen(
                        cuenta_codigo=m.cuenta_codigo
                        or (m.cuenta.codigo if m.cuenta else "SIN_CUENTA"),
                        cuenta_nombre=(
                            m.cuenta.nombre if m.cuenta else (m.descripcion or "Sin Cuenta")
                        ),
                        debe=m.debe,
                        haber=m.haber,
                    )
                    for m in asiento.movimientos.all()
                ]
                dto.cuadra = asiento.total_debe == asiento.total_haber
            res.append(dto)
        return res
