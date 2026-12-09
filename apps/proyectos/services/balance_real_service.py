"""
Balance real del proyecto (plan de sinergia, bloque 2): Vendido / Planeado / Comprometido /
Ejecutado, utilidad bruta real y estado de cartera. Solo lectura (read model), sin asientos
(Modelo Pull): lo contable lo siguen leyendo los extractores de Contabilidad.

Reglas:
- Las facturas de COMPRA del proyecto se leen SOLO con `FacturaInterAppAPI.contrato_fiscal`
  (subtotal neto, IVA y retenciones separados). El costo es el subtotal; el IVA y las retenciones
  van aparte para no distorsionar la utilidad (el IVA de compras es descontable).
- Sin certeza no se asume: una factura que no esta aceptada, o cuyo IVA no se puede discriminar,
  no se mezcla en silencio; queda en `excluidas` / `sin_iva_discriminado` con su motivo.
- Una factura se cuenta una sola vez aunque llegue por la orden y por la solicitud de compra.
- Imports de Compras/Facturas/Clientes dentro de funciones (architecture_audit: sin ciclos).
"""

from decimal import Decimal

from django.db.models import Q, Sum

_TWO = Decimal("0.01")

# Estados de una factura de compra que NO cuentan como costo real (con su motivo visible).
_ESTADOS_EXCLUIDOS = {
    "BORRADOR": "borrador",
    "RECHAZADA": "rechazada por la DIAN",
    "ERROR_TRANSMISION": "error de transmision",
    "ANULADA": "anulada",
}


def _q(valor) -> Decimal:
    return Decimal(valor or 0).quantize(_TWO)


def _cop(valor) -> str:
    """Monto en pesos para mensajes: '$ 704.721,50' (miles con punto, decimales con coma)."""
    texto = f"{_q(valor):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"$ {texto}"


def _pct(parte: Decimal, base: Decimal):
    if not base:
        return None
    return _q(parte / base * Decimal("100"))


class BalanceRealProyectoService:
    @staticmethod
    def _ordenes_del_proyecto(proyecto):
        """Ordenes activas del proyecto: las asociadas directo y las que atienden sus solicitudes de compra."""
        from apps.compras.models import OrdenCompra
        from apps.compras.services.budget_control_service import ESTADOS_ORDEN_ACTIVA

        return OrdenCompra.objects.filter(
            Q(proyecto=proyecto) | Q(requisiciones_vinculadas__requisicion__proyecto=proyecto),
            estado__in=ESTADOS_ORDEN_ACTIVA,
        ).distinct()

    @staticmethod
    def _facturas_de_compra(proyecto, ordenes) -> list:
        """Facturas de compra del proyecto, una sola vez cada una (por la orden o la solicitud de compra)."""
        from apps.compras.requisiciones.models import RequisicionFactura
        from apps.facturas.models import Factura

        ids = set(
            ordenes.exclude(factura_asociada__isnull=True).values_list(
                "factura_asociada_id", flat=True
            )
        )
        ids |= set(
            RequisicionFactura.objects.filter(requisicion__proyecto=proyecto).values_list(
                "factura_id", flat=True
            )
        )
        return list(
            Factura.objects.filter(id__in=ids, naturaleza=Factura.Naturaleza.COMPRA).order_by("id")
        )

    @staticmethod
    def _costo_facturas_compra(facturas) -> dict:
        from apps.facturas.models import Factura
        from apps.facturas.services.business_service import FacturaInterAppAPI

        subtotal = iva = retenciones = Decimal("0.00")
        incluidas, excluidas, sin_iva = [], [], []
        for f in facturas:
            if f.estado in _ESTADOS_EXCLUIDOS:
                excluidas.append(
                    {
                        "uuid": str(f.uuid),
                        "numero": f.numero,
                        "motivo": _ESTADOS_EXCLUIDOS[f.estado],
                    }
                )
                continue
            contrato = FacturaInterAppAPI.contrato_fiscal(f)
            totales = contrato["totales"]
            signo = Decimal("-1") if f.tipo == Factura.TipoFactura.NC else Decimal("1")
            sub = _q(totales["subtotal"])
            iva_f = (
                totales["iva_normal"] if totales["iva_normal"] is not None else totales["iva_aiu"]
            )
            if iva_f is None:
                # Sin IVA discriminado en el contrato: no se infiere de total - subtotal.
                sin_iva.append({"uuid": str(f.uuid), "numero": f.numero})
                iva_f = Decimal("0.00")
            ret = totales["retenciones"]
            ret_f = sum((_q(v) for v in ret.values() if v), Decimal("0.00"))
            subtotal += signo * sub
            iva += signo * _q(iva_f)
            retenciones += signo * ret_f
            incluidas.append(
                {
                    "uuid": str(f.uuid),
                    "numero": f.numero,
                    "clasificacion_fiscal": contrato["clasificacion_fiscal"],
                    "subtotal": str(sub),
                    "iva": str(_q(iva_f)),
                    "retenciones": str(ret_f),
                    "revisar_modalidad_iva": f.modalidad_iva == Factura.ModalidadIva.REVISAR,
                }
            )
        return {
            "subtotal": _q(subtotal),
            "iva": _q(iva),
            "retenciones": _q(retenciones),
            "facturas": incluidas,
            "excluidas": excluidas,
            "sin_iva_discriminado": sin_iva,
        }

    @staticmethod
    def _cartera(proyecto) -> dict:
        """Facturado al cliente vs recaudado (Cartera es la autoridad del cobro; Bancos lo alimenta)."""
        from apps.clientes.models import Cartera
        from apps.core.ejercicios import fecha_referencia
        from apps.facturas.models import Factura
        from apps.proyectos.models import ProyectoFacturaVenta

        uuids = list(
            ProyectoFacturaVenta.objects.filter(proyecto=proyecto).values_list(
                "factura_uuid", flat=True
            )
        )
        if not uuids:
            return {
                "facturas": 0,
                "facturado": "0.00",
                "recaudado": "0.00",
                "saldo": "0.00",
                "vencido": "0.00",
                "sin_cartera": [],
            }
        facturas = {
            f.uuid: f for f in Factura.objects.filter(uuid__in=uuids).only("uuid", "numero", "tipo")
        }
        carteras = {c.factura_uuid: c for c in Cartera.objects.filter(factura_uuid__in=uuids)}
        hoy = fecha_referencia()
        facturado = recaudado = saldo = vencido = Decimal("0.00")
        sin_cartera = []
        for u in uuids:
            f = facturas.get(u)
            if f is None:
                continue
            if f.tipo == Factura.TipoFactura.NC:
                continue  # la NC ya reduce el valor de la Cartera de su factura
            c = carteras.get(u)
            if c is None:
                sin_cartera.append({"uuid": str(u), "numero": f.numero})
                continue
            facturado += c.valor_total
            recaudado += c.valor_pagado
            saldo += c.saldo
            if c.saldo > 0 and c.fecha_vencimiento and c.fecha_vencimiento < hoy:
                vencido += c.saldo
        return {
            "facturas": len(uuids),
            "facturado": str(_q(facturado)),
            "recaudado": str(_q(recaudado)),
            "saldo": str(_q(saldo)),
            "vencido": str(_q(vencido)),
            "sin_cartera": sin_cartera,
        }

    @staticmethod
    def calcular(proyecto) -> dict:
        from apps.gastos.services.selectors import DocumentoSelector

        from .business_service import calcular_costo_mano_obra, calcular_costo_materiales
        from .inicio_service import ProyectoFacturaVentaService

        # 1. Vendido: lo cotizado (snapshot del presupuesto) y lo ya facturado al cliente.
        cotizado = _q(proyecto.items_presupuesto.aggregate(t=Sum("subtotal"))["t"])
        facturas_venta = ProyectoFacturaVentaService.get_resumen(proyecto)
        facturado = _q(Decimal(facturas_venta["valor_vendido_subtotal"]))
        base_ingreso = facturado if facturado > 0 else cotizado
        base_ingreso_fuente = "FACTURADO" if facturado > 0 else "COTIZADO"

        # 2. Planeado (presupuesto ajustado de la Fase 2).
        planeado = _q(proyecto.costo_planeado_total)

        # 3. Comprometido: ordenes activas (neto) + gastos aprobados.
        ordenes = BalanceRealProyectoService._ordenes_del_proyecto(proyecto)
        ordenes_neto = _q(
            sum(((o.subtotal or 0) - (o.descuento or 0) for o in ordenes), Decimal("0.00"))
        )
        gastos_qs = DocumentoSelector.get_by_proyecto(proyecto_uuid=proyecto.uuid)
        gastos = list(gastos_qs)
        gastos_subtotal = _q(sum((g.subtotal or 0 for g in gastos), Decimal("0.00")))
        gastos_iva = _q(sum((g.iva or 0 for g in gastos), Decimal("0.00")))
        gastos_ret = _q(sum((g.total_retenciones or 0 for g in gastos), Decimal("0.00")))
        comprometido = _q(ordenes_neto + gastos_subtotal)

        # 4. Ejecutado / causado real: facturas de compra (contrato fiscal) + gastos + nomina.
        facturas = BalanceRealProyectoService._facturas_de_compra(proyecto, ordenes)
        compras = BalanceRealProyectoService._costo_facturas_compra(facturas)
        nomina = _q(calcular_costo_mano_obra(proyecto))
        pedidos = _q(calcular_costo_materiales(proyecto))
        ejecutado = _q(compras["subtotal"] + gastos_subtotal + nomina + pedidos)

        # Utilidad bruta real y desviacion frente a lo cotizado/planeado.
        utilidad_real = _q(base_ingreso - ejecutado)
        utilidad_planeada = _q(base_ingreso - planeado) if planeado else None
        desviacion = (
            _q(utilidad_real - utilidad_planeada) if utilidad_planeada is not None else None
        )

        cartera = BalanceRealProyectoService._cartera(proyecto)
        advertencias = []
        if cotizado and facturado < cotizado:
            advertencias.append(
                f"Falta facturar {_cop(cotizado - facturado)} de lo cotizado (facturado {_cop(facturado)})."
            )
        if Decimal(cartera["saldo"]) > 0:
            advertencias.append(f"Saldo por cobrar al cliente: {_cop(cartera['saldo'])}.")
        if Decimal(cartera["vencido"]) > 0:
            advertencias.append(f"Saldo vencido: {_cop(cartera['vencido'])}.")
        if cartera["sin_cartera"]:
            advertencias.append(
                "Hay facturas de venta vinculadas sin registro de cartera: el recaudo no es verificable."
            )
        sin_municipio = [
            f["numero"]
            for f in facturas_venta["facturas"]
            if f.get("tipo") not in (None, "NC") and not f.get("municipio_prestacion")
        ]
        if sin_municipio:
            advertencias.append(
                "Facturas de venta sin municipio de prestacion (ICA del F-2593): "
                + ", ".join(sin_municipio)
                + ". Confirmelo desde la factura; el municipio sale de Empresa > Sedes."
            )
        if compras["excluidas"]:
            advertencias.append(
                f"{len(compras['excluidas'])} factura(s) de compra no se cuentan (estado no valido)."
            )
        if compras["sin_iva_discriminado"]:
            advertencias.append(
                f"{len(compras['sin_iva_discriminado'])} factura(s) de compra sin IVA discriminado: revisar."
            )
        if any(f["revisar_modalidad_iva"] for f in compras["facturas"]):
            advertencias.append(
                "Hay facturas de compra con modalidad de IVA por revisar (posible AIU)."
            )
        if ordenes_neto > 0 and not compras["facturas"]:
            advertencias.append("Hay ordenes de compra sin factura de compra vinculada.")

        return {
            "columnas": {
                "vendido": {
                    "cotizado": str(cotizado),
                    "facturado": str(facturado),
                    "base_utilidad": base_ingreso_fuente,
                },
                "planeado": str(planeado),
                "comprometido": {
                    "ordenes_neto": str(ordenes_neto),
                    "gastos": str(gastos_subtotal),
                    "total": str(comprometido),
                },
                "ejecutado": {
                    "compras_neto": str(compras["subtotal"]),
                    "gastos": str(gastos_subtotal),
                    "nomina": str(nomina),
                    "pedidos": str(pedidos),
                    "total": str(ejecutado),
                },
            },
            "impuestos": {
                "iva_compras": str(_q(compras["iva"] + gastos_iva)),
                "retenciones_practicadas": str(_q(compras["retenciones"] + gastos_ret)),
                "nota": "El costo es el subtotal antes de IVA; IVA y retenciones se informan aparte.",
            },
            "utilidad": {
                "bruta_real": str(utilidad_real),
                "bruta_real_pct": str(_pct(utilidad_real, base_ingreso))
                if _pct(utilidad_real, base_ingreso) is not None
                else None,
                "planeada": str(utilidad_planeada) if utilidad_planeada is not None else None,
                "desviacion_vs_planeada": str(desviacion) if desviacion is not None else None,
            },
            "cartera": cartera,
            "compras": {
                "facturas": compras["facturas"],
                "excluidas": compras["excluidas"],
                "sin_iva_discriminado": compras["sin_iva_discriminado"],
            },
            "advertencias": advertencias,
        }
