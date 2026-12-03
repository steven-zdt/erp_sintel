# apps/contabilidad/integracion/extractores/facturas.py
import logging
from datetime import date
from decimal import Decimal

from apps.contabilidad.models import AsientoContable
from apps.core.corte_saldos import fecha_corte_saldos_iniciales, fecha_local
from apps.facturas.models import Factura, NotaCredito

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

# Descuadre maximo (en pesos) que se absorbe como ajuste al peso: las facturas
# electronicas traen subtotal + impuestos que no suman exactamente el total
# (redondeos del emisor). Un descuadre mayor sigue fallando en el Contabilizador.
TOLERANCIA_REDONDEO = Decimal("50")

# Modalidad del IVA (facturas.Factura.modalidad_iva). Una factura en REVISAR (nota AIU sin la base
# reducida, o al reves) NO se contabiliza sola (regla "sin certeza = revision manual"): un ADMIN la
# confirma con soporte en Facturas (confirmar-modalidad-iva/) y entonces el Pull la toma.
MODALIDAD_REVISAR = "REVISAR"
MODALIDAD_AIU = "AIU"


def motivo_bloqueo_modalidad_iva(factura) -> str | None:
    """Texto del bloqueo si la modalidad del IVA de la factura esta sin confirmar; si no, None."""
    if getattr(factura, "modalidad_iva", None) == MODALIDAD_REVISAR:
        return (
            f"{factura.numero}: la modalidad del IVA (AIU o normal) esta por confirmar; "
            "confirmela en Facturas (filtro «Revisar AIU») antes de contabilizar."
        )
    return None


def motivo_bloqueo_iva_venta(factura) -> str | None:
    """Bloqueo de una VENTA cuya cabecera mezcla otros impuestos (INC, bolsas) con el IVA; si no, None.

    El IVA generado es solo el del XML (esquema 01, `iva_xml`). Si la cabecera trae mas que ese IVA, no hay certeza de
    como se separa el excedente (no existe un concepto contable para el), asi que no se contabiliza sola (2026-12-03).
    """
    if getattr(factura, "naturaleza", None) != "VENTA" or factura.iva_xml is None:
        return None
    if abs((factura.impuestos or Decimal("0")) - factura.iva_xml) >= 1:
        return (
            f"{factura.numero}: la cabecera suma {factura.impuestos} de impuestos pero el IVA del XML es "
            f"{factura.iva_xml}; el excedente (INC u otro impuesto) debe revisarlo el contador antes de contabilizar."
        )
    return None


def base_gravable_iva(factura) -> Decimal | None:
    """Base gravable del IVA cuando se conoce con certeza: la utilidad en una factura AIU.

    En una factura NORMAL no se infiere (el subtotal puede traer items excluidos): None.
    """
    if getattr(factura, "modalidad_iva", None) == MODALIDAD_AIU and factura.aiu_base_gravable:
        return Decimal(str(factura.aiu_base_gravable))
    return None


def facturas_contabilizables():
    """Facturas que el Pull contable puede contabilizar (sin excluir las que ya tienen asiento).

    Misma regla para el extractor y para la lista "Por contabilizar", para que no se desalineen:
    ACEPTADA, tipo FE, no anulada por nota credito total, con valor, con base (no listado DIAN)
    y emitida despues del corte de saldos iniciales. Una factura sin naturaleza (cargada desde la bandeja del
    correo sin ser de la empresa) NO se contabiliza: primero el usuario decide si es venta o compra.
    """
    return (
        Factura.objects.filter(
            estado="ACEPTADA",
            tipo="FE",
            fecha_emision__date__gt=fecha_corte_saldos_iniciales(),
            naturaleza__in=["VENTA", "COMPRA"],
        )
        .exclude(id__in=ExtractorFacturas._facturas_anuladas_por_notas())
        .exclude(total=0, subtotal=0)
        .exclude(source_system="DIAN_LISTADO", subtotal=0)
    )


class ExtractorFacturas(AbstractExtractor):
    """
    Extractor para Facturas Electronicas y Notas de Credito.

    Arquitectura Pull: extrae VENTAS (emitidas) y COMPRAS (recibidas).
    Zero Waste: solo extrae registros ACEPTADOS y no contabilizados.
    v3.10.2: cuenta_hint eliminado — cuentas resueltas via ReglaContable (Pure Pull Model).
    2026-11-27: unica excepcion, la cuenta de gasto predeterminada del Proveedor (dato del maestro, no un
    mapeo en codigo): sin ella toda compra cae en la cuenta generica de la plantilla.
    Retenciones: leidas desde Contabilidad.Retencion via @property Pull Model.
    """

    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        facturas_contabilizadas = set(
            AsientoContable.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )
        notas_contabilizadas = set(
            AsientoContable.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="NotaCredito",
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )

        anuladas = self._facturas_anuladas_por_notas()

        facturas = list(
            facturas_contabilizables()
            .exclude(
                id__in=facturas_contabilizadas,
            )
            # Sin certeza de la modalidad del IVA no se contabiliza (sigue en "Por contabilizar").
            .exclude(modalidad_iva=MODALIDAD_REVISAR)
            .only(
                "id",
                "numero",
                "fecha_emision",
                "naturaleza",
                "subtotal",
                "impuestos",
                "total",
                "modalidad_iva",
                "aiu_base_gravable",
                "iva_xml",
                "emisor_nit",
                "emisor_razon_social",
                "receptor_nit",
                "receptor_razon_social",
            )
        )

        # Una venta que mezcla otros impuestos con el IVA no se contabiliza sola (queda en "Por contabilizar").
        facturas = [f for f in facturas if not motivo_bloqueo_iva_venta(f)]

        # Batch-load account UUIDs from Cliente/Proveedor (evita N+1 queries)
        venta_nits = {f.receptor_nit for f in facturas if f.naturaleza == "VENTA"}
        compra_nits = {f.emisor_nit for f in facturas if f.naturaleza != "VENTA"}
        cliente_cuentas = self._cargar_cuentas_terceros("clientes", "Cliente", venta_nits)
        proveedor_cuentas = self._cargar_cuentas_terceros("proveedores", "Proveedor", compra_nits)

        notas = list(
            NotaCredito.objects.filter(
                factura__estado="ACEPTADA",
                fecha_emision__date__gt=fecha_corte_saldos_iniciales(),
            )
            .exclude(
                id__in=notas_contabilizadas,
            )
            .exclude(factura_id__in=anuladas)
            .select_related("factura")
            .only(
                "id",
                "numero",
                "fecha_emision",
                "subtotal",
                "impuestos",
                "total",
                "retefuente",
                "reteica",
                "reteiva",
                "xml_content",
                "factura__naturaleza",
                "factura__numero",
                "factura__emisor_nit",
                "factura__emisor_razon_social",
                "factura__receptor_nit",
                "factura__receptor_razon_social",
            )
        )

        nits_notas = {
            n.factura.emisor_nit
            for n in notas
            if n.factura.naturaleza != "VENTA" and n.factura.emisor_nit
        }
        proveedor_cuentas.update(
            self._cargar_cuentas_terceros(
                "proveedores", "Proveedor", nits_notas - set(proveedor_cuentas)
            )
        )

        dtos = [self._mapear_factura_a_dto(f, cliente_cuentas, proveedor_cuentas) for f in facturas]
        dtos += [self._mapear_nota_a_dto(n, proveedor_cuentas) for n in notas]
        return dtos

    @staticmethod
    def _facturas_anuladas_por_notas() -> set[int]:
        """Ids de facturas cuya nota credito cubre todo su valor (anulacion total).

        Regla del usuario: una factura anulada por nota credito no se contabiliza, y tampoco su
        nota (contabilizar solo la nota dejaria un credito sin su venta/compra). Una nota parcial
        si se contabiliza junto con su factura. La tolerancia es la del ajuste al peso.
        """
        return {
            factura_id
            for factura_id, total_nota, total_factura in NotaCredito.objects.values_list(
                "factura_id", "total", "factura__total"
            )
            if NotaCredito.cubre_total(total_nota, total_factura)
        }

    @staticmethod
    def _ajustar_redondeo(lineas: list[LineaTransaccion]) -> None:
        """
        Cuadra el asiento con una linea de ajuste al peso si el descuadre es chico.

        Si DEBE < HABER el ajuste va al DEBE (gasto) y viceversa (ingreso). Un
        descuadre mayor a TOLERANCIA_REDONDEO no se toca: el Contabilizador lo rechaza.
        """
        debe = sum((ln.monto for ln in lineas if ln.lado == "DEBE"), Decimal("0"))
        haber = sum((ln.monto for ln in lineas if ln.lado == "HABER"), Decimal("0"))
        diferencia = haber - debe
        if diferencia == 0 or abs(diferencia) > TOLERANCIA_REDONDEO:
            return
        if diferencia > 0:
            lineas.append(
                LineaTransaccion(concepto="AJUSTE_REDONDEO_GASTO", monto=diferencia, lado="DEBE")
            )
        else:
            lineas.append(
                LineaTransaccion(
                    concepto="AJUSTE_REDONDEO_INGRESO", monto=-diferencia, lado="HABER"
                )
            )

    def _cargar_cuentas_terceros(self, app: str, modelo: str, nits: set) -> dict[str, str]:
        """
        Cuenta de gasto predeterminada de cada tercero, por NIT (batch, sin N+1).

        Solo los proveedores la tienen: la ReglaContable resuelve por (tipo, concepto) y no tiene dimension de
        tercero, asi que sin esto toda compra cae en la cuenta generica de la plantilla. Los clientes no la
        necesitan (el ingreso es uno solo). Devuelve solo los NITs con cuenta configurada.
        """
        if app != "proveedores" or not nits:
            return {}
        from apps.proveedores.models import Proveedor

        filas = (
            Proveedor.objects.filter(numero_documento__in=nits)
            .exclude(cuenta_gasto_predeterminada="")
            .values_list("numero_documento", "cuenta_gasto_predeterminada")
        )
        return {nit: cuenta for nit, cuenta in filas}

    def _mapear_factura_a_dto(
        self,
        fact: Factura,
        cliente_cuentas: dict[str, str],
        proveedor_cuentas: dict[str, str],
    ) -> TransaccionEconomica:
        es_venta = fact.naturaleza == "VENTA"

        tercero = TerceroSnapshot(
            tipo=TipoTercero.CLIENTE if es_venta else TipoTercero.PROVEEDOR,
            id_origen=0,
            nit=fact.receptor_nit if es_venta else fact.emisor_nit,
            razon_social=fact.receptor_razon_social if es_venta else fact.emisor_razon_social,
        )

        # v3.7.1 Pull Model: retenciones desde Contabilidad.Retencion via @property
        retefuente = fact.total_retencion_fuente
        reteica = fact.total_reteica
        reteiva = fact.total_reteiva

        lineas = []
        # En una factura AIU el IVA va solo sobre la utilidad: la linea de IVA lleva esa base
        # (MovimientoContable.base_iva); los montos no cambian (salen de la cabecera del XML).
        base_iva = base_gravable_iva(fact) or Decimal("0.00")
        es_aiu = base_gravable_iva(fact) is not None

        if es_venta:
            lineas.append(
                LineaTransaccion(
                    concepto="INGRESO_PRINCIPAL",
                    monto=fact.subtotal,
                    lado="HABER",
                )
            )
            # IVA generado = el del XML (esquema 01); sin XML (listado DIAN) la cabecera ya es IVA.
            iva_venta = fact.iva_xml if fact.iva_xml is not None else fact.impuestos
            if iva_venta > 0:
                lineas.append(
                    LineaTransaccion(
                        concepto="IVA_GENERADO",
                        monto=iva_venta,
                        lado="HABER",
                        subtotal=base_iva,
                    )
                )
            if retefuente > 0:
                lineas.append(
                    LineaTransaccion(concepto="RETEFUENTE", monto=retefuente, lado="DEBE")
                )
            if reteica > 0:
                lineas.append(LineaTransaccion(concepto="RETEICA", monto=reteica, lado="DEBE"))
            if reteiva > 0:
                lineas.append(LineaTransaccion(concepto="RETEIVA", monto=reteiva, lado="DEBE"))
            neto = fact.total - retefuente - reteica - reteiva
            lineas.append(LineaTransaccion(concepto="CXC_CLIENTES", monto=neto, lado="DEBE"))
            tipo_tx = TipoTransaccion.VENTA_FACTURA
        else:
            # Solo el IVA del XML (esquema 01) es descontable; los otros impuestos de la cabecera (INC de
            # telefonia movil, impuesto a las bolsas) son mayor valor del gasto (2026-11-20).
            iva_compra = fact.iva_xml if fact.iva_xml is not None else fact.impuestos
            otros_impuestos = max(fact.impuestos - iva_compra, Decimal("0.00"))
            lineas.append(
                LineaTransaccion(
                    concepto="GASTO_GENERAL",
                    monto=fact.subtotal + otros_impuestos,
                    lado="DEBE",
                    # Cuenta de gasto del proveedor (si la tiene configurada): el resolver la respeta por
                    # encima de la plantilla y de la regla, que no distinguen el tercero.
                    cuenta_hint=proveedor_cuentas.get(fact.emisor_nit) or None,
                )
            )
            if iva_compra > 0:
                lineas.append(
                    LineaTransaccion(
                        concepto="IVA_DESCONTABLE",
                        monto=iva_compra,
                        lado="DEBE",
                        subtotal=base_iva,
                    )
                )
            if retefuente > 0:
                lineas.append(
                    LineaTransaccion(concepto="RETEFUENTE", monto=retefuente, lado="HABER")
                )
            if reteica > 0:
                lineas.append(LineaTransaccion(concepto="RETEICA", monto=reteica, lado="HABER"))
            if reteiva > 0:
                lineas.append(LineaTransaccion(concepto="RETEIVA", monto=reteiva, lado="HABER"))
            neto = fact.total - retefuente - reteica - reteiva
            lineas.append(
                LineaTransaccion(concepto="PASIVO_COMPRA_GASTO", monto=neto, lado="HABER")
            )
            tipo_tx = TipoTransaccion.COMPRA_GASTO

        self._ajustar_redondeo(lineas)

        return TransaccionEconomica(
            tipo=tipo_tx,
            fecha=fecha_local(fact.fecha_emision),
            descripcion=(
                f"{'Factura Venta' if es_venta else 'Compra Electronica'} {fact.numero}"
                + (" (IVA AIU)" if es_aiu else "")
            ),
            tercero=tercero,
            lineas=lineas,
            documento_origen=DocumentoOrigen(
                app_label="facturas",
                modelo="Factura",
                id=fact.id,
                numero=fact.numero,
            ),
        )

    def _mapear_nota_a_dto(
        self, nota: NotaCredito, proveedor_cuentas: dict[str, str] | None = None
    ) -> TransaccionEconomica:
        es_venta = nota.factura.naturaleza == "VENTA"

        tercero = TerceroSnapshot(
            tipo=TipoTercero.CLIENTE if es_venta else TipoTercero.PROVEEDOR,
            id_origen=0,
            nit=nota.factura.receptor_nit if es_venta else nota.factura.emisor_nit,
            razon_social=nota.factura.receptor_razon_social
            if es_venta
            else nota.factura.emisor_razon_social,
        )

        retefuente = nota.retefuente or Decimal("0")
        reteica = nota.reteica or Decimal("0")
        reteiva = nota.reteiva or Decimal("0")
        lineas = []

        if es_venta:
            lineas.append(
                LineaTransaccion(concepto="DEVOLUCION_VENTA", monto=nota.subtotal, lado="DEBE")
            )
            if nota.impuestos > 0:
                lineas.append(
                    LineaTransaccion(concepto="IVA_GENERADO", monto=nota.impuestos, lado="DEBE")
                )
            if retefuente > 0:
                lineas.append(
                    LineaTransaccion(concepto="RETEFUENTE", monto=retefuente, lado="HABER")
                )
            if reteica > 0:
                lineas.append(LineaTransaccion(concepto="RETEICA", monto=reteica, lado="HABER"))
            if reteiva > 0:
                lineas.append(LineaTransaccion(concepto="RETEIVA", monto=reteiva, lado="HABER"))
            neto = nota.total - retefuente - reteica - reteiva
            lineas.append(LineaTransaccion(concepto="CXC_CLIENTES", monto=neto, lado="HABER"))
            tipo_tx = TipoTransaccion.VENTA_NOTA_CREDITO
        else:
            iva_compra, otros_impuestos = self._impuestos_de_nota_compra(nota)
            lineas.append(
                LineaTransaccion(
                    concepto="DEVOLUCION_COMPRA",
                    monto=nota.subtotal + otros_impuestos,
                    lado="HABER",
                    # La devolucion acredita la misma cuenta que recibio el gasto de la compra.
                    cuenta_hint=(proveedor_cuentas or {}).get(nota.factura.emisor_nit) or None,
                )
            )
            if iva_compra > 0:
                lineas.append(
                    LineaTransaccion(concepto="IVA_DESCONTABLE", monto=iva_compra, lado="HABER")
                )
            if retefuente > 0:
                lineas.append(
                    LineaTransaccion(concepto="RETEFUENTE", monto=retefuente, lado="DEBE")
                )
            if reteica > 0:
                lineas.append(LineaTransaccion(concepto="RETEICA", monto=reteica, lado="DEBE"))
            if reteiva > 0:
                lineas.append(LineaTransaccion(concepto="RETEIVA", monto=reteiva, lado="DEBE"))
            neto = nota.total - retefuente - reteica - reteiva
            lineas.append(LineaTransaccion(concepto="PASIVO_COMPRA_GASTO", monto=neto, lado="DEBE"))
            tipo_tx = TipoTransaccion.COMPRA_NOTA_CREDITO

        self._ajustar_redondeo(lineas)

        return TransaccionEconomica(
            tipo=tipo_tx,
            fecha=fecha_local(nota.fecha_emision),
            descripcion=f"Nota Credito {nota.numero} (Ref: {nota.factura.numero})",
            tercero=tercero,
            lineas=lineas,
            documento_origen=DocumentoOrigen(
                app_label="facturas",
                modelo="NotaCredito",
                id=nota.id,
                numero=nota.numero,
            ),
        )

    @staticmethod
    def _impuestos_de_nota_compra(nota: NotaCredito) -> tuple[Decimal, Decimal]:
        """(IVA, otros impuestos) de una nota credito de compra, con la regla de la factura.

        Solo el esquema 01 del XML es IVA descontable; el INC o el impuesto a las bolsas son menor valor
        del gasto devuelto. Sin XML legible la cabecera es la unica fuente y se toma como IVA.
        """
        from apps.facturas.services.aiu import ESQUEMA_IVA, impuestos_por_esquema

        por_esquema = impuestos_por_esquema(nota.xml_content)
        if por_esquema is None:
            return nota.impuestos, Decimal("0.00")
        iva = por_esquema.get(ESQUEMA_IVA, Decimal("0.00"))
        return iva, max(nota.impuestos - iva, Decimal("0.00"))

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        # 1. Obtener Facturas y Notas
        facturas = Factura.objects.filter(
            fecha_emision__date__range=(fecha_inicio, fecha_fin)
        ).order_by("fecha_emision", "id")

        notas = (
            NotaCredito.objects.filter(fecha_emision__date__range=(fecha_inicio, fecha_fin))
            .select_related("factura")
            .order_by("fecha_emision", "id")
        )

        # 3. Mapear asientos
        asientos = {
            (a.documento_origen_modelo, a.documento_origen_id): a
            for a in AsientoContable.objects.filter(
                documento_origen_app="facturas",
                documento_origen_id__in=[f.id for f in facturas] + [n.id for n in notas],
            ).prefetch_related("movimientos", "movimientos__cuenta")
        }

        res = []

        # Mapear Facturas
        for f in facturas:
            asiento = asientos.get(("Factura", f.id))
            es_venta = f.naturaleza == "VENTA"
            tercero_nit = f.receptor_nit if es_venta else f.emisor_nit
            cuentas_asignadas = []

            dto = DocumentoEnriquecido(
                app_label="facturas",
                app_display="Ventas/Compras",
                modelo="Factura",
                documento_id=f.id,
                numero=f.numero,
                fecha=fecha_local(f.fecha_emision),
                tipo_comprobante="CI" if es_venta else "CE",
                tipo_comprobante_display="Factura de Venta" if es_venta else "Factura de Compra",
                tercero_nit=tercero_nit,
                tercero_nombre=f.receptor_razon_social if es_venta else f.emisor_razon_social,
                subtotal=f.subtotal,
                impuestos=f.impuestos,
                total=f.total,
                cuentas_asignadas=cuentas_asignadas,
            )
            self._completar_estado_asiento(dto, asiento)
            res.append(dto)

        # Mapear Notas
        for n in notas:
            asiento = asientos.get(("NotaCredito", n.id))
            es_venta = n.factura.naturaleza == "VENTA"

            dto = DocumentoEnriquecido(
                app_label="facturas",
                app_display="Ventas/Compras",
                modelo="NotaCredito",
                documento_id=n.id,
                numero=n.numero,
                fecha=fecha_local(n.fecha_emision),
                tipo_comprobante="NC",
                tipo_comprobante_display="Nota Crédito",
                tercero_nit=n.factura.receptor_nit if es_venta else n.factura.emisor_nit,
                tercero_nombre=n.factura.receptor_razon_social
                if es_venta
                else n.factura.emisor_razon_social,
                subtotal=n.subtotal,
                impuestos=n.impuestos,
                total=n.total,
                cuentas_asignadas=[],
            )
            self._completar_estado_asiento(dto, asiento)
            res.append(dto)

        return res

    def _completar_estado_asiento(self, dto: DocumentoEnriquecido, asiento):
        if asiento:
            dto.estado_contable = "CONTABILIZADO"
            dto.asiento_uuid = str(asiento.uuid)
            dto.asiento_numero = asiento.numero
            dto.movimientos = [
                # WARNING: BUGFIX: Contabilizador._construir_asiento() solo llena
                # cuenta_codigo (string), nunca el FK legacy `cuenta` -- leer solo
                # m.cuenta.codigo mostraba SIN_CUENTA para TODO movimiento real
                # (verificado: Balance de Prueba y Estado de Resultados tambien
                # excluian estas filas por completo). cuenta_codigo tiene prioridad.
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
