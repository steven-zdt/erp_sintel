# apps/contabilidad/integracion/extractores/pagos_proveedor.py
import logging
from datetime import date
from decimal import Decimal

from apps.contabilidad.models import AsientoContable
from apps.proveedores.models import PagoProveedor

from ..dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from .base import AbstractExtractor, DocumentoEnriquecido, MovimientoResumen
from .facturas import ExtractorFacturas

logger = logging.getLogger(__name__)

APP = "proveedores"
MODELO = "PagoProveedor"


class ExtractorPagosProveedor(AbstractExtractor):
    """
    Pagos a proveedores (Comprobante de Egreso): cancela la cuenta por pagar contra el banco.

    Lee `proveedores.PagoProveedor` con `contabilizar=True` que aun no tienen asiento. Un pago
    con monto negativo (reverso) invierte los lados del asiento. Si la factura tiene retenciones,
    la deuda registrada fue el NETO (total menos retenciones), asi que el pago se lleva a esa
    misma proporcion: la parte retenida se le gira a la DIAN, no al proveedor.
    """

    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        hechos = set(
            AsientoContable.objects.filter(
                documento_origen_app=APP,
                documento_origen_modelo=MODELO,
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )
        from apps.facturas.models import Factura

        # G4-01/G6-01: un pago a una nota credito no es un pago real: no se contabiliza.
        notas_credito = Factura.objects.filter(tipo=Factura.TipoFactura.NC).values("uuid")
        # G6-04: una factura anulada por una nota credito TOTAL no se contabiliza (regla del
        # usuario, ver ExtractorFacturas): su pago tampoco, o quedaria un debito al pasivo sin su
        # factura y una salida de banco sin respaldo.
        anuladas = Factura.objects.filter(
            id__in=ExtractorFacturas._facturas_anuladas_por_notas()
        ).values("uuid")
        pagos = (
            PagoProveedor.objects.filter(contabilizar=True)
            .exclude(id__in=hechos)
            .exclude(monto=0)
            .exclude(cuenta_pagar__factura_uuid__in=notas_credito)
            .exclude(cuenta_pagar__factura_uuid__in=anuladas)
            .select_related("cuenta_pagar", "cuenta_pagar__proveedor")
            .order_by("fecha", "id")
        )
        factor = self._factores_neto(pagos)
        return [self._mapear_a_dto(p, factor.get(p.cuenta_pagar_id, Decimal("1"))) for p in pagos]

    @staticmethod
    def _factores_neto(pagos) -> dict[int, Decimal]:
        """neto/total de cada factura con retenciones (1 si no tiene factura o no retiene)."""
        from apps.facturas.models import Factura

        uuids = {p.cuenta_pagar.factura_uuid for p in pagos if p.cuenta_pagar.factura_uuid}
        facturas = {f.uuid: f for f in Factura.objects.filter(uuid__in=uuids)}
        factores = {}
        for p in pagos:
            f = facturas.get(p.cuenta_pagar.factura_uuid)
            if not f or not f.total:
                continue
            retenido = f.total_retencion_fuente + f.total_reteica + f.total_reteiva
            if retenido > 0:
                factores[p.cuenta_pagar_id] = (f.total - retenido) / f.total
        return factores

    def _mapear_a_dto(self, pago: PagoProveedor, factor: Decimal) -> TransaccionEconomica:
        cuenta = pago.cuenta_pagar
        prov = cuenta.proveedor
        valor = (abs(pago.monto) * factor).quantize(Decimal("0.01"))
        reverso = pago.monto < 0
        lado_pasivo, lado_banco = ("HABER", "DEBE") if reverso else ("DEBE", "HABER")
        # Lo que se le devuelve a un socio cancela la deuda con socios (235510), no la de proveedores.
        pasivo = (
            "DEUDA_SOCIOS"
            if getattr(cuenta, "tipo_deuda", "COMPRA") == "PRESTAMO_SOCIO"
            else "PASIVO_COMPRA_GASTO"
        )
        return TransaccionEconomica(
            tipo=TipoTransaccion.PAGO_PROVEEDOR,
            fecha=pago.fecha,
            descripcion=f"{'Reverso de pago' if reverso else 'Pago'} factura {cuenta.numero_factura}",
            tercero=TerceroSnapshot(
                tipo=TipoTercero.PROVEEDOR,
                id_origen=prov.id,
                nit=prov.numero_documento,
                razon_social=prov.razon_social,
            ),
            lineas=[
                LineaTransaccion(concepto=pasivo, monto=valor, lado=lado_pasivo),
                LineaTransaccion(concepto="BANCOS_PAGO_PROVEEDOR", monto=valor, lado=lado_banco),
            ],
            documento_origen=DocumentoOrigen(
                app_label=APP,
                modelo=MODELO,
                id=pago.id,
                numero=f"PAGO-{cuenta.numero_factura}-{pago.id}",
            ),
            observaciones=pago.observaciones,
        )

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        pagos = list(
            PagoProveedor.objects.filter(contabilizar=True, fecha__range=(fecha_inicio, fecha_fin))
            .exclude(monto=0)
            .select_related("cuenta_pagar", "cuenta_pagar__proveedor")
            .order_by("fecha", "id")
        )
        asientos = {
            a.documento_origen_id: a
            for a in AsientoContable.objects.filter(
                documento_origen_app=APP,
                documento_origen_modelo=MODELO,
                documento_origen_id__in=[p.id for p in pagos],
            ).prefetch_related("movimientos", "movimientos__cuenta")
        }
        res = []
        for p in pagos:
            dto = DocumentoEnriquecido(
                app_label=APP,
                app_display="Compras",
                modelo=MODELO,
                documento_id=p.id,
                numero=f"PAGO-{p.cuenta_pagar.numero_factura}-{p.id}",
                fecha=p.fecha,
                tipo_comprobante="CE",
                tipo_comprobante_display="Comprobante de Egreso",
                tercero_nit=p.cuenta_pagar.proveedor.numero_documento,
                tercero_nombre=p.cuenta_pagar.proveedor.razon_social,
                subtotal=p.monto,
                impuestos=Decimal("0"),
                total=p.monto,
            )
            asiento = asientos.get(p.id)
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
