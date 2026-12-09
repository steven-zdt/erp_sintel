"""
Estado de compras de un proyecto (plan de sinergia, bloque 1): une lo planeado en la Fase 2
(`ItemPresupuestoProyecto`) con lo que Compras hizo despues (requisicion -> orden -> recepcion
-> factura). Solo lectura: Proyectos no escribe en Compras ni crea asientos (Modelo Pull).

Regla del proyecto (sin certeza del 100 % no se asume): el reparto de una orden entre varias
solicitudes de compra no se prorratea. Si una orden atiende mas de una solicitud de compra, el valor recibido y
el neto de esa orden NO se atribuyen a una sola requisicion (`oc_compartida`, valor `None`).

Imports de Compras/Facturas siempre dentro de funciones (architecture_audit: sin ciclos).
"""

from collections import defaultdict
from decimal import Decimal

_TWO = Decimal("0.01")

# Estados del semaforo de abastecimiento, en el orden en que avanza una compra.
SIN_SOLICITAR = "SIN_SOLICITAR"
REQUISICION_ENVIADA = "REQUISICION_ENVIADA"
ORDEN_EN_TRAMITE = "ORDEN_EN_TRAMITE"
ORDEN_APROBADA = "ORDEN_APROBADA"
RECIBIDO_PARCIAL = "RECIBIDO_PARCIAL"
RECIBIDO = "RECIBIDO"
FACTURADO = "FACTURADO"

ETIQUETAS = {
    SIN_SOLICITAR: "Sin solicitar",
    REQUISICION_ENVIADA: "Solicitud de Compra enviada",
    ORDEN_EN_TRAMITE: "Orden en trámite",
    ORDEN_APROBADA: "Orden aprobada",
    RECIBIDO_PARCIAL: "Recibido parcial",
    RECIBIDO: "Recibido en sitio",
    FACTURADO: "Facturado",
}

_REQ_SIN_COMPRA = ("RECHAZADA", "CANCELADA")


def _q(valor) -> Decimal:
    return Decimal(valor or 0).quantize(_TWO)


def _estado_de_requisicion(requisicion, ordenes, tiene_factura_requisicion) -> str:
    """Deriva el estado del abastecimiento de una solicitud de compra desde sus ordenes activas."""
    if requisicion is None or requisicion.estado in _REQ_SIN_COMPRA:
        return SIN_SOLICITAR
    if not ordenes:
        return REQUISICION_ENVIADA
    estados = {o.estado for o in ordenes}
    con_factura = tiene_factura_requisicion or all(o.factura_asociada_id for o in ordenes)
    if con_factura:
        return FACTURADO
    if estados == {"RECIBIDA"}:
        return RECIBIDO
    if estados & {"RECIBIDA", "PARCIAL"}:
        return RECIBIDO_PARCIAL
    if estados <= {"BORRADOR", "PENDIENTE"}:
        return ORDEN_EN_TRAMITE
    return ORDEN_APROBADA


class EstadoComprasProyectoService:
    @staticmethod
    def calcular(proyecto) -> dict:
        """Devuelve, por solicitud de compra generada desde la Planeacion, planeado vs ordenado vs
        recibido y su semaforo; mas los items sin solicitar y los totales del proyecto."""
        from django.db.models import Sum

        from apps.compras.models import OrdenCompra, OrdenCompraRequisicion
        from apps.compras.requisiciones.models import RequisicionCompra, RequisicionFactura
        from apps.compras.services.budget_control_service import ESTADOS_ORDEN_ACTIVA
        from apps.compras.services.selectors import _expr_valor_recibido

        items = list(proyecto.items_presupuesto.all().order_by("categoria", "id"))
        por_req = defaultdict(list)
        sin_solicitar = []
        for it in items:
            if it.requisicion_uuid:
                por_req[it.requisicion_uuid].append(it)
            else:
                sin_solicitar.append(it)

        requisiciones = {
            r.uuid: r for r in RequisicionCompra.objects.filter(uuid__in=list(por_req.keys()))
        }
        vinculos = list(
            OrdenCompraRequisicion.objects.filter(
                requisicion__uuid__in=list(por_req.keys()),
                orden_compra__estado__in=ESTADOS_ORDEN_ACTIVA,
            ).select_related("orden_compra", "requisicion")
        )
        ordenes_por_req = defaultdict(list)
        monto_por_req = defaultdict(lambda: Decimal("0.00"))
        for v in vinculos:
            ordenes_por_req[v.requisicion.uuid].append(v.orden_compra)
            monto_por_req[v.requisicion.uuid] += v.monto_asignado
        # Cuantas requisiciones atiende cada orden (para no atribuir de mas).
        n_req_por_orden = defaultdict(int)
        for fila in OrdenCompraRequisicion.objects.filter(
            orden_compra_id__in={v.orden_compra_id for v in vinculos}
        ).values_list("orden_compra_id", flat=True):
            n_req_por_orden[fila] += 1
        recibido_por_orden = dict(
            OrdenCompra.objects.filter(id__in=list(n_req_por_orden.keys()))
            .annotate(rec=Sum(_expr_valor_recibido("items__")))
            .values_list("id", "rec")
        )
        con_factura = set(
            RequisicionFactura.objects.filter(
                requisicion__uuid__in=list(por_req.keys())
            ).values_list("requisicion__uuid", flat=True)
        )

        filas = []
        for req_uuid, grupo in por_req.items():
            req = requisiciones.get(req_uuid)
            ordenes = list({o.id: o for o in ordenes_por_req.get(req_uuid, [])}.values())
            estado = _estado_de_requisicion(req, ordenes, req_uuid in con_factura)
            vendido = sum((_q(i.subtotal) for i in grupo), Decimal("0.00"))
            planeado = sum(
                (
                    _q(
                        (i.costo_planeado_fecha * i.cantidad)
                        if i.costo_planeado_fecha is not None
                        else i.subtotal
                    )
                    for i in grupo
                ),
                Decimal("0.00"),
            )
            compartida = any(n_req_por_orden[o.id] > 1 for o in ordenes)
            ordenado = _q(monto_por_req.get(req_uuid))
            # Neto y recibido solo si ninguna orden se comparte con otra solicitud de compra.
            if compartida or not ordenes:
                ordenado_neto = None
                recibido = None if compartida else Decimal("0.00")
            else:
                ordenado_neto = _q(sum((o.subtotal or 0) - (o.descuento or 0) for o in ordenes))
                recibido = _q(sum((recibido_por_orden.get(o.id) or 0) for o in ordenes))
            sobrecosto = None
            if ordenado_neto is not None:
                tope = max(planeado, vendido)
                sobrecosto = _q(ordenado_neto - tope) if ordenado_neto > tope else Decimal("0.00")
            filas.append(
                {
                    "requisicion_uuid": str(req_uuid),
                    "requisicion_numero": req.numero_documento if req else None,
                    "requisicion_estado": req.estado if req else None,
                    "estado": estado,
                    "estado_display": ETIQUETAS[estado],
                    "items": [str(i.uuid) for i in grupo],
                    "valor_vendido": str(_q(vendido)),
                    "valor_planeado": str(_q(planeado)),
                    "valor_ordenado": str(ordenado),
                    "valor_ordenado_neto": str(ordenado_neto)
                    if ordenado_neto is not None
                    else None,
                    "valor_recibido": str(recibido) if recibido is not None else None,
                    "ordenes": [
                        {
                            "uuid": str(o.uuid),
                            "numero": o.numero_documento or f"OC-{o.consecutivo}",
                            "estado": o.estado,
                            "con_factura": bool(o.factura_asociada_id),
                        }
                        for o in ordenes
                    ],
                    "oc_compartida": compartida,
                    "sobrecosto": str(sobrecosto) if sobrecosto is not None else None,
                    "alerta_sobrecosto": bool(sobrecosto and sobrecosto > 0),
                }
            )

        filas.sort(key=lambda f: f["requisicion_numero"] or "")
        alertas = [
            f"La solicitud de compra {f['requisicion_numero']} supera en {f['sobrecosto']} lo planeado/vendido."
            for f in filas
            if f["alerta_sobrecosto"]
        ]
        # Ordenes del proyecto que no vienen de la planeacion (asociadas a mano): suman al total.
        ordenes_proyecto = _q(
            OrdenCompra.objects.filter(
                proyecto=proyecto, estado__in=ESTADOS_ORDEN_ACTIVA
            ).aggregate(t=Sum("total"))["t"]
        )
        costo_planeado_total = _q(proyecto.costo_planeado_total)
        if costo_planeado_total and ordenes_proyecto > costo_planeado_total:
            alertas.append(
                "Las órdenes de compra del proyecto (con IVA) superan el presupuesto planeado."
            )
        return {
            "requisiciones": filas,
            "items_sin_solicitar": [
                {"uuid": str(i.uuid), "descripcion": i.descripcion, "categoria": i.categoria}
                for i in sin_solicitar
            ],
            "totales": {
                "ordenado_proyecto": str(ordenes_proyecto),
                "costo_planeado_total": str(costo_planeado_total),
                "items_total": len(items),
                "items_sin_solicitar": len(sin_solicitar),
            },
            "alertas": alertas,
            "etiquetas": ETIQUETAS,
        }
