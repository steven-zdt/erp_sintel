"""
Consumo de Solicitudes de Compra por Ordenes de Compra (relacion N:N).

Una Orden de Compra puede consolidar varias Solicitudes de Compra y una Solicitud de Compra puede
repartirse en varias Ordenes. El consumo se DERIVA de los items de las ordenes que
no estan anuladas (`ItemOrdenCompra.requisicion_item_uuid`), nunca se acumula a
mano: asi crear, editar, anular o eliminar una orden deja siempre el mismo resultado.

- `cantidad_ordenada` de cada item de la requisicion = suma de las cantidades de sus
  lineas en ordenes activas.
- `monto_asignado` de cada vinculo orden-requisicion = total de las lineas de esa
  orden que vienen de la solicitud de compra; lo que la orden agrega sin solicitud de compra de
  origen se reparte proporcional al total estimado de las solicitudes de compra vinculadas.
- El estado de la solicitud de compra se recalcula: APROBADA sin ordenes, PARCIALMENTE_ATENDIDA
  con ordenes que no cubren todo y ATENDIDA cuando cubren todo lo aprobado.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from apps.compras.models import ItemOrdenCompra, OrdenCompra, OrdenCompraRequisicion
from apps.compras.requisiciones.models import RequisicionCompra, RequisicionCompraItem
from apps.compras.requisiciones.services.crud_service import RequisicionCompraCRUDService
from apps.compras.services.budget_control_service import (
    ESTADOS_ORDEN_ACTIVA,
    ProcurementBudgetControlService,
)
from apps.core.formatting import formatear_cop

logger = logging.getLogger(__name__)

_CERO = Decimal("0.00")
_ESTADOS_CON_CONSUMO = (
    RequisicionCompra.Estado.APROBADA,
    RequisicionCompra.Estado.EN_PROCESO_COMPRA,
    RequisicionCompra.Estado.PARCIALMENTE_ATENDIDA,
    RequisicionCompra.Estado.ATENDIDA,
)


class RequisicionConsumoService:
    @staticmethod
    def validar_cantidades(requisiciones: list, items_data: list, orden: OrdenCompra | None = None):
        """Las lineas con `requisicion_item_uuid` deben pertenecer a una de las solicitudes de compra
        vinculadas y no pueden pedir mas que lo pendiente por ordenar (descontando lo que
        ya consumen las demas ordenes activas). Debe llamarse con las solicitudes de compra bloqueadas."""
        por_item: dict[str, Decimal] = defaultdict(lambda: _CERO)
        for linea in items_data:
            uuid_item = linea.get("requisicion_item_uuid")
            if uuid_item:
                por_item[str(uuid_item)] += Decimal(str(linea.get("cantidad") or 0))
        if not por_item:
            return

        items = {
            str(i.uuid): i
            for i in RequisicionCompraItem.objects.filter(
                requisicion__in=requisiciones, uuid__in=list(por_item)
            )
        }
        for uuid_item, cantidad in por_item.items():
            item = items.get(uuid_item)
            if item is None:
                raise ValidationError(
                    {
                        "items": f"La linea de solicitud de compra {uuid_item} no pertenece a ninguna de las solicitudes de compra de la orden."
                    }
                )
            en_otras = ItemOrdenCompra.objects.filter(
                requisicion_item_uuid=item.uuid, orden_compra__estado__in=ESTADOS_ORDEN_ACTIVA
            )
            if orden is not None:
                en_otras = en_otras.exclude(orden_compra=orden)
            ya_ordenado = en_otras.aggregate(t=Sum("cantidad"))["t"] or _CERO
            pendiente = item.cantidad_aprobada - item.cantidad_cancelada - ya_ordenado
            if cantidad > pendiente:
                raise ValidationError(
                    {
                        "items": (
                            f"'{item.descripcion}' de la solicitud de compra {item.requisicion.numero_documento} "
                            f"solo tiene {pendiente} pendiente por ordenar (se piden {cantidad})."
                        )
                    }
                )

    @staticmethod
    def calcular_montos(orden: OrdenCompra, requisiciones: list) -> dict:
        """{requisicion: monto} segun las lineas guardadas de la orden."""
        por_requisicion: dict[int, Decimal] = defaultdict(lambda: _CERO)
        item_a_req = dict(
            RequisicionCompraItem.objects.filter(requisicion__in=requisiciones).values_list(
                "uuid", "requisicion_id"
            )
        )
        sin_origen = _CERO
        for item in ItemOrdenCompra.objects.filter(orden_compra=orden):
            req_id = item_a_req.get(item.requisicion_item_uuid)
            if req_id is None:
                sin_origen += item.total
            else:
                por_requisicion[req_id] += item.total

        montos = {r: por_requisicion[r.id] for r in requisiciones}
        if sin_origen > _CERO:
            extra = ProcurementBudgetControlService.repartir_monto_proporcional(
                requisiciones, sin_origen
            )
            montos = {r: montos[r] + extra[r] for r in requisiciones}
        return montos

    @staticmethod
    def validar_montos(montos: dict, orden: OrdenCompra | None = None) -> None:
        """Ningun monto puede exceder el saldo de su requisicion (sin contar lo que la propia
        orden ya tenia asignado, para poder reeditarla)."""
        for requisicion, monto in montos.items():
            if monto < _CERO:
                raise ValidationError(
                    {
                        "presupuesto": f"El monto asignado a la solicitud de compra {requisicion.numero_documento} no puede ser negativo."
                    }
                )
            saldo = ProcurementBudgetControlService.obtener_saldo_requisicion(requisicion)
            if orden is not None and orden.estado in ESTADOS_ORDEN_ACTIVA:
                propio = (
                    OrdenCompraRequisicion.objects.filter(
                        orden_compra=orden, requisicion=requisicion
                    )
                    .values_list("monto_asignado", flat=True)
                    .first()
                )
                saldo += propio or _CERO
            if monto > saldo:
                raise ValidationError(
                    {
                        "presupuesto": (
                            f"La solicitud de compra {requisicion.numero_documento} tiene un saldo disponible de "
                            f"{formatear_cop(saldo)}, pero se le esta asignando {formatear_cop(monto)}."
                        )
                    }
                )

    @staticmethod
    def reasignar_montos(orden: OrdenCompra) -> None:
        """Tras editar los items de una orden: recalcula `monto_asignado` de sus vinculos."""
        vinculos = list(orden.requisiciones_vinculadas.select_related("requisicion"))
        if not vinculos:
            return
        requisiciones = [v.requisicion for v in vinculos]
        montos = RequisicionConsumoService.calcular_montos(orden, requisiciones)
        RequisicionConsumoService.validar_montos(montos, orden)
        for vinculo in vinculos:
            nuevo = montos[vinculo.requisicion]
            if vinculo.monto_asignado != nuevo:
                vinculo.monto_asignado = nuevo
                vinculo.save(update_fields=["monto_asignado", "updated_at"])

    @staticmethod
    def reconciliar(requisiciones, comentario: str = "Recalculo por ordenes de compra.") -> None:
        """Recalcula `cantidad_ordenada` de los items y el estado de cada solicitud de compra."""
        for requisicion in requisiciones:
            requisicion = RequisicionCompra.objects.select_for_update().get(pk=requisicion.pk)
            if requisicion.estado not in _ESTADOS_CON_CONSUMO:
                continue
            items = list(requisicion.items.select_for_update())
            consumo = dict(
                ItemOrdenCompra.objects.filter(
                    requisicion_item_uuid__in=[i.uuid for i in items],
                    orden_compra__estado__in=ESTADOS_ORDEN_ACTIVA,
                )
                .values_list("requisicion_item_uuid")
                .annotate(t=Sum("cantidad"))
                .values_list("requisicion_item_uuid", "t")
            )
            for item in items:
                ordenada = consumo.get(item.uuid, _CERO)
                if item.cantidad_ordenada != ordenada:
                    item.cantidad_ordenada = ordenada
                    item.save(update_fields=["cantidad_ordenada", "updated_at"])

            if not items:
                continue
            atendida = all(
                i.cantidad_ordenada + i.cantidad_cancelada >= i.cantidad_aprobada for i in items
            )
            if atendida:
                nuevo = RequisicionCompra.Estado.ATENDIDA
            elif any(i.cantidad_ordenada > _CERO for i in items):
                nuevo = RequisicionCompra.Estado.PARCIALMENTE_ATENDIDA
            else:
                nuevo = RequisicionCompra.Estado.APROBADA
            if nuevo != requisicion.estado:
                RequisicionCompraCRUDService.cambiar_estado(
                    requisicion, nuevo, comentario=comentario
                )
