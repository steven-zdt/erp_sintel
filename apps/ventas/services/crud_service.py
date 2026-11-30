"""
CRUD Service para Ventas - Persistencia transaccional pura.

Responsabilidad: DML sin logica de negocio.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.ventas.models import ItemVenta, ResolucionFacturacion, Venta
from apps.ventas.services.plantilla_service import resolver, snapshot

logger = logging.getLogger(__name__)


class VentaCRUDService:
    """Operaciones de persistencia para Venta e ItemVenta."""

    CAMPOS_AIU = ("porcentaje_aiu_admin", "porcentaje_aiu_imprevistos", "porcentaje_aiu_utilidad")

    @staticmethod
    def _totales(venta: Venta, subtotal_items, impuestos_items, items) -> tuple:
        """(subtotal, impuestos) de la venta. Normal: suma de los items. AIU: la formula unica
        (apps/core/aiu.py): A/I/U sobre el neto de los items e IVA solo sobre la utilidad; como en la factura
        AIU, el subtotal es todo lo facturado antes de ese IVA."""
        if not venta.aplica_aiu:
            return subtotal_items, impuestos_items
        from apps.core.aiu import calcular_resumen

        tarifas = {Decimal(str(i.porcentaje_iva or 0)) for i in items}
        tarifa = max(tarifas) if tarifas else Decimal("19")
        r = calcular_resumen(
            {"ITEMS": subtotal_items},
            tarifa,
            True,
            venta.porcentaje_aiu_admin,
            venta.porcentaje_aiu_imprevistos,
            venta.porcentaje_aiu_utilidad,
        )
        return r["total"] - r["iva"], r["iva"]

    @staticmethod
    def aplicar_modalidad_de_factura(venta: Venta, factura) -> list[str]:
        """La venta toma la modalidad del IVA de su factura (la factura manda). Una factura en
        REVISAR no la cambia. Devuelve las advertencias (p. ej. cotizacion AIU con factura normal)."""
        advertencias = []
        modalidad = getattr(factura, "modalidad_iva", "NORMAL")
        if modalidad == "REVISAR":
            advertencias.append(
                "La factura esta en revision de IVA AIU: la venta conserva su modalidad hasta que "
                "se confirme."
            )
            return advertencias
        es_aiu = modalidad == "AIU"
        if es_aiu != bool(venta.aplica_aiu):
            advertencias.append(
                "La factura es "
                + ("AIU" if es_aiu else "de IVA normal")
                + " y la venta se habia preparado "
                + ("de IVA normal" if es_aiu else "con AIU")
                + ": la venta toma la modalidad de la factura."
            )
            venta.aplica_aiu = es_aiu
            venta.save(update_fields=["aplica_aiu"])
        return advertencias

    @staticmethod
    @transaction.atomic
    def crear_venta(cliente, data: dict, items_data: list) -> Venta:
        """
        Crea un registro Venta (estado BORRADOR) junto con sus ItemVenta.
        Acepta opcionalmente data['resolucion'] y data['numero_factura'].
        Devuelve la instancia con totales calculados.
        """
        subtotal = Decimal("0.00")
        impuestos = Decimal("0.00")

        venta = Venta(
            cliente=cliente,
            proyecto=data.get("proyecto"),
            resolucion=data.get("resolucion"),
            fecha_emision=data["fecha_emision"],
            fecha_vencimiento=data.get("fecha_vencimiento"),
            observaciones=data.get("observaciones", ""),
            numero_factura=data.get("numero_factura"),
            estado=Venta.Estado.BORRADOR,
        )
        # Gobernanza: toda venta guarda la plantilla del tipo de persona de su cliente y una copia
        # de sus reglas. Quien captura a mano ya la resolvio (y valido); los flujos automaticos
        # (cotizacion, factura) la toman aqui sin validar.
        if "plantilla_snapshot" in data:
            venta.plantilla = data.get("plantilla")
            venta.plantilla_snapshot = data["plantilla_snapshot"]
        else:
            plantilla, reglas = resolver(getattr(cliente, "tipo_persona", None))
            venta.plantilla = plantilla
            venta.plantilla_snapshot = snapshot(plantilla, reglas)
        venta.save()

        items_a_crear = []
        for item in items_data:
            cant = Decimal(str(item.get("cantidad", "1")))
            pu = Decimal(str(item.get("precio_unitario", "0")))
            pct_iva = Decimal(str(item.get("porcentaje_iva", "0")))
            sub = cant * pu
            iva_item = sub * (pct_iva / Decimal("100"))
            subtotal += sub
            impuestos += iva_item

            items_a_crear.append(
                ItemVenta(
                    venta=venta,
                    descripcion=item.get("descripcion", ""),
                    cantidad=cant,
                    precio_unitario=pu,
                    porcentaje_iva=pct_iva,
                    subtotal=sub,
                    producto_id=item.get("producto_id"),
                    servicio_id=item.get("servicio_id"),
                )
            )

        ItemVenta.objects.bulk_create(items_a_crear)

        if data.get("aplica_aiu"):
            venta.aplica_aiu = True
            for campo in VentaCRUDService.CAMPOS_AIU:
                setattr(venta, campo, Decimal(str(data.get(campo) or 0)))
        venta.subtotal, venta.impuestos = VentaCRUDService._totales(
            venta, subtotal, impuestos, items_a_crear
        )
        venta.total_neto = venta.subtotal + venta.impuestos
        venta.save(
            update_fields=[
                "subtotal",
                "impuestos",
                "total_neto",
                "aplica_aiu",
                *VentaCRUDService.CAMPOS_AIU,
            ]
        )

        logger.info("[VentaCRUD] Venta id=%s creada con %d items", venta.id, len(items_a_crear))
        return venta

    @staticmethod
    @transaction.atomic
    def actualizar_venta(venta: Venta, data: dict, items_data: list = None) -> Venta:
        """Actualiza cabecera y, si se proveen, reemplaza los items."""
        if venta.estado != Venta.Estado.BORRADOR:
            raise ValueError("Solo se puede editar una Venta en estado BORRADOR.")

        campos_cabecera = ["fecha_emision", "fecha_vencimiento", "observaciones", "proyecto"]
        for campo in campos_cabecera:
            if campo in data:
                setattr(venta, campo, data[campo])

        if items_data is not None:
            venta.items.all().delete()
            subtotal = Decimal("0.00")
            impuestos = Decimal("0.00")
            nuevos = []
            for item in items_data:
                cant = Decimal(str(item.get("cantidad", "1")))
                pu = Decimal(str(item.get("precio_unitario", "0")))
                pct_iva = Decimal(str(item.get("porcentaje_iva", "0")))
                sub = cant * pu
                subtotal += sub
                impuestos += sub * (pct_iva / Decimal("100"))
                nuevos.append(
                    ItemVenta(
                        venta=venta,
                        descripcion=item.get("descripcion", ""),
                        cantidad=cant,
                        precio_unitario=pu,
                        porcentaje_iva=pct_iva,
                        subtotal=sub,
                        producto_id=item.get("producto_id"),
                        servicio_id=item.get("servicio_id"),
                    )
                )
            ItemVenta.objects.bulk_create(nuevos)
            venta.subtotal, venta.impuestos = VentaCRUDService._totales(
                venta, subtotal, impuestos, nuevos
            )
            venta.total_neto = venta.subtotal + venta.impuestos

        venta.save()
        logger.info("[VentaCRUD] Venta id=%s actualizada", venta.id)
        return venta

    @staticmethod
    @transaction.atomic
    def vincular_factura(venta: Venta, factura) -> Venta:
        """Asigna la factura generada y pasa estado a FACTURADA_DIAN.

        La factura es el documento fiscal: la venta toma su subtotal, IVA y total. Los items de la venta dan
        subtotal x tarifa, que en una factura con AIU (IVA solo sobre la utilidad, base con administracion e
        imprevistos) no es lo facturado: FST355 quedaba con IVA 725.701,96 y total 4.545.185,96 en vez de
        36.285,10 y 3.855.769,10. Las retenciones se recalculan con esos totales mientras la venta sigue en
        BORRADOR (despues ya no se recalculan).
        """
        from apps.ventas.services.retenciones import VentaRetencionesService

        venta.subtotal = factura.subtotal
        venta.impuestos = factura.impuestos
        venta.total_neto = factura.subtotal + factura.impuestos
        venta.save(update_fields=["subtotal", "impuestos", "total_neto"])
        VentaRetencionesService.sincronizar(venta)
        venta.factura_asociada = factura
        venta.estado = Venta.Estado.FACTURADA_DIAN
        venta.save(update_fields=["factura_asociada", "estado"])
        # IVA AIU: la venta toma la modalidad de su factura (la factura manda)
        venta._advertencias_modalidad = VentaCRUDService.aplicar_modalidad_de_factura(
            venta, factura
        )
        # Ciclo comercial: la factura hereda la cotizacion de la que nacio la venta.
        if venta.cotizacion_uuid and not factura.cotizacion_uuid:
            from apps.cotizaciones.models import Cotizacion

            numero = (
                Cotizacion.objects.filter(uuid=venta.cotizacion_uuid)
                .values_list("numero_cotizacion", flat=True)
                .first()
            )
            factura.cotizacion_uuid = venta.cotizacion_uuid
            factura.cotizacion_numero = numero
            factura.save(update_fields=["cotizacion_uuid", "cotizacion_numero", "updated_at"])
        logger.info("[VentaCRUD] Venta id=%s vinculada a Factura id=%s", venta.id, factura.id)
        return venta

    @staticmethod
    def heredar_cotizacion(factura) -> None:
        """La venta de esta factura toma su cotizacion, si no tiene otra y ninguna venta vigente la usa.
        Una venta anulada y sin factura no la retiene: la suelta para la venta facturada."""
        uuid = factura.cotizacion_uuid
        destino = Venta.objects.filter(factura_asociada_id=factura.pk, cotizacion_uuid=None)
        if not uuid or not destino.exists():
            return
        ocupan = Venta.objects.filter(cotizacion_uuid=uuid)
        anuladas = ocupan.filter(estado=Venta.Estado.ANULADA, factura_asociada=None)
        if ocupan.count() != anuladas.count():
            return
        anuladas.update(cotizacion_uuid=None, updated_at=timezone.now())
        destino.update(cotizacion_uuid=uuid, updated_at=timezone.now())

    @staticmethod
    def soltar_cotizacion(factura) -> None:
        """Inverso de `heredar_cotizacion`; se llama antes de quitarle la cotizacion a la factura."""
        if factura.cotizacion_uuid:
            Venta.objects.filter(
                factura_asociada_id=factura.pk, cotizacion_uuid=factura.cotizacion_uuid
            ).update(cotizacion_uuid=None, updated_at=timezone.now())

    @staticmethod
    @transaction.atomic
    def anular_venta(venta: Venta) -> Venta:
        """Marca la venta como ANULADA. La factura asociada no se elimina."""
        if venta.estado == Venta.Estado.FACTURADA_DIAN:
            raise ValueError(
                "Una venta facturada no puede anularse directamente. Emita nota credito."
            )
        venta.estado = Venta.Estado.ANULADA
        venta.save(update_fields=["estado"])
        return venta

    @staticmethod
    @transaction.atomic
    def eliminar_venta_sincronizada(venta: Venta) -> None:
        """PLAN_SINCRONIZACION_FACTURAS_VENTAS_FASES: elimina (hard delete)
        una Venta comercial creada/vinculada por el flujo de sincronizacion.
        Solo borra la fila Venta (y sus ItemVenta, on_delete=CASCADE) --
        NUNCA toca la Factura (SSoT fiscal, permanece intacta y vuelve a
        aparecer como "pendiente" en el panel de sincronizacion)."""
        venta.delete()


class ResolucionFacturacionCRUDService:
    """Operaciones de persistencia para ResolucionFacturacion."""

    @staticmethod
    @transaction.atomic
    def crear_resolucion(data: dict) -> ResolucionFacturacion:
        """Crea una nueva ResolucionFacturacion."""
        resolucion = ResolucionFacturacion(
            numero_resolucion=data["numero_resolucion"],
            prefijo=data.get("prefijo", ""),
            tipo=data.get("tipo", ResolucionFacturacion.TipoDocumento.ELECTRONICA),
            fecha_resolucion=data["fecha_resolucion"],
            fecha_desde=data["fecha_desde"],
            fecha_hasta=data["fecha_hasta"],
            rango_desde=data["rango_desde"],
            rango_hasta=data["rango_hasta"],
            consecutivo_actual=data.get("consecutivo_actual", data.get("rango_desde", 1)),
            vigente=data.get("vigente", True),
        )
        resolucion.full_clean()
        resolucion.save()
        ResolucionFacturacionCRUDService._una_vigente_por_tipo(resolucion)
        logger.info(
            "[ResolucionCRUD] ResolucionFacturacion id=%s creada",
            resolucion.id,
        )
        return resolucion

    @staticmethod
    def _una_vigente_por_tipo(resolucion: ResolucionFacturacion) -> None:
        """Solo una resolucion por tipo puede estar vigente: marcar una desmarca a las demas."""
        if resolucion.vigente:
            ResolucionFacturacion.objects.filter(tipo=resolucion.tipo, vigente=True).exclude(
                pk=resolucion.pk
            ).update(vigente=False)

    @staticmethod
    @transaction.atomic
    def actualizar_resolucion(
        resolucion: ResolucionFacturacion, data: dict
    ) -> ResolucionFacturacion:
        """Actualiza campos editables de ResolucionFacturacion."""
        campos = [
            "numero_resolucion",
            "prefijo",
            "tipo",
            "fecha_resolucion",
            "fecha_desde",
            "fecha_hasta",
            "rango_desde",
            "rango_hasta",
            "vigente",
            "consecutivo_actual",  # solo lo manda el servicio al mover rango_desde sin ventas
        ]
        for campo in campos:
            if campo in data:
                setattr(resolucion, campo, data[campo])
        resolucion.full_clean()
        resolucion.save()
        ResolucionFacturacionCRUDService._una_vigente_por_tipo(resolucion)
        logger.info("[ResolucionCRUD] ResolucionFacturacion id=%s actualizada", resolucion.id)
        return resolucion

    @staticmethod
    @transaction.atomic
    def eliminar_resolucion(resolucion: ResolucionFacturacion) -> None:
        """Elimina la resolucion si no tiene ventas asociadas."""
        if resolucion.ventas_asociadas.exists():
            raise ValueError(
                "No se puede eliminar una resolucion con ventas asociadas. Marquela como inactiva."
            )
        resolucion_id = resolucion.id
        resolucion.delete()
        logger.info("[ResolucionCRUD] ResolucionFacturacion id=%s eliminada", resolucion_id)
