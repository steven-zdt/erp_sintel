"""
API Mixins para Inventario - Inyeccion de servicios en ViewSets.

[ARQ-C2] Extraido de business_service.py: los Service Mixins deben vivir en su
propio archivo (services/api_mixins.py), igual que en el resto de apps
(ver p.ej. apps/gastos/services/api_mixins.py). business_service.py
conserva unicamente logica de negocio (KardexService y las funciones de
calculo/registro de stock); este archivo solo inyecta esos servicios en los
ViewSets via herencia.

Reglas (heredadas de business_service.py, sin cambios de comportamiento):
- PROHIBIDO queries directas en Mixins sin pasar por selectors.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.inventario.models import (
    ActivoFijo,
    CategoriaItem,
    HistorialServicio,
    MovimientoInventario,
    Producto,
    Servicio,
)
from apps.inventario.services.business_service import (
    KardexService,
    TrasladoInventarioService,
)
from apps.inventario.services.selectors import (
    ActivoFijoSelector,
    CategoriaItemSelector,
    MovimientoInventarioSelector,
    ProductoSelector,
    ServicioSelector,
    TrasladoInventarioSelector,
)


class CategoriaItemServiceMixin:
    """Mixin para inyectar logica de negocio de Categorias en ViewSets."""

    def service_categoria_destroy(self, instance):
        """Elimina la categoria desvinculando items relacionados (set NULL)."""
        with transaction.atomic():
            Producto.objects.filter(categoria=instance).update(categoria=None)
            Servicio.objects.filter(categoria=instance).update(categoria=None)
            ActivoFijo.objects.filter(categoria=instance).update(categoria=None)
            instance.delete()
        return True

    def service_categoria_get_resumen(self, instance):
        """Retorna conteo de items asociados a la categoria."""
        conteo_productos = Producto.objects.filter(categoria=instance).only("id").count()
        conteo_servicios = Servicio.objects.filter(categoria=instance).only("id").count()
        conteo_activos = ActivoFijo.objects.filter(categoria=instance).only("id").count()
        return {
            "id": instance.id,
            "nombre": instance.nombre,
            "activo": instance.activo,
            "conteo_productos": conteo_productos,
            "conteo_servicios": conteo_servicios,
            "conteo_activos": conteo_activos,
            "total_items": conteo_productos + conteo_servicios + conteo_activos,
        }

    def service_categoria_get_offcanvas_context(self, id_instancia=None):
        """Contexto para formulario de categoria (HTMX Offcanvas)."""
        categoria = None
        if id_instancia:
            categoria = CategoriaItemSelector.get_detail(categoria_uuid=id_instancia)
        return {
            "categoria": categoria,
            "aplicaciones": CategoriaItem.Aplicacion.choices,
        }


class ProductoServiceMixin:
    """Mixin para inyectar logica de negocio de Productos en ViewSets."""

    def service_producto_destroy(self, instance):
        """Validacion de seguridad: no se eliminan productos activos."""
        if instance.activo:
            raise ValidationError(
                "No se puede eliminar un item activo. Cambielo a 'Inactivo' antes de borrar."
            )
        with transaction.atomic():
            instance.delete()
        return True

    def service_producto_get_stock(self, pk):
        """Retorna solo campos de stock (id, nombre, stock_actual)."""
        producto = (
            Producto.objects.filter(uuid=pk).only("id", "uuid", "nombre", "stock_actual").first()
        )
        if not producto:
            from rest_framework.exceptions import NotFound

            raise NotFound("Producto no encontrado")
        return producto

    def service_producto_get_kardex(self, pk):
        """Obtiene producto y sus movimientos de Kardex optimizados."""
        producto = (
            Producto.objects.filter(uuid=pk)
            .only("id", "uuid", "codigo", "nombre", "stock_actual")
            .first()
        )
        if not producto:
            from rest_framework.exceptions import NotFound

            raise NotFound("Producto no encontrado")

        movimientos = MovimientoInventarioSelector.get_kardex_for_producto(producto.id)
        return producto, movimientos

    def service_producto_get_offcanvas_context(self, id_instancia=None, tipo_formulario="producto"):
        """Centraliza la carga de datos para formularios HTMX de productos."""
        producto = None
        if id_instancia:
            producto = ProductoSelector.get_detail(producto_uuid=id_instancia)

        categorias = (
            CategoriaItem.objects.filter(activo=True)
            .only("id", "uuid", "nombre", "aplicacion")
            .order_by("nombre")[:100]
        )

        tipos_movimiento = []
        if tipo_formulario == "ajuste":
            tipos_movimiento = MovimientoInventario.TipoMovimiento.choices

        return {
            "producto": producto,
            "categorias": categorias,
            "tipo_formulario": tipo_formulario,
            "tipos_movimiento": tipos_movimiento,
        }


class ServicioServiceMixin:
    """Mixin para inyectar logica de negocio de Servicios en ViewSets."""

    def service_servicio_destroy(self, instance):
        """Validacion de seguridad: no se eliminan servicios activos."""
        if instance.activo:
            raise ValidationError(
                "No se puede eliminar un servicio activo. Cambielo a 'Inactivo' antes de borrar."
            )
        with transaction.atomic():
            instance.delete()
        return True

    def service_servicio_get_offcanvas_context(self, id_instancia=None):
        """Centraliza la carga de datos para formularios HTMX de servicios."""
        servicio = None
        if id_instancia:
            servicio = ServicioSelector.get_detail(servicio_uuid=id_instancia)

        categorias = (
            CategoriaItem.objects.filter(
                activo=True,
                aplicacion__in=[CategoriaItem.Aplicacion.SERVICIO, CategoriaItem.Aplicacion.TODO],
            )
            .only("id", "uuid", "nombre", "aplicacion")
            .order_by("nombre")[:100]
        )
        return {
            "servicio": servicio,
            "categorias": categorias,
        }

    def service_servicio_get_historial_context(self):
        """Contexto para el formulario de historial de servicio."""
        return {}


class ActivoFijoServiceMixin:
    """Mixin para inyectar logica de negocio de Activos Fijos en ViewSets."""

    def service_activo_destroy(self, instance):
        """
        Elimina el activo fijo.

        Mismo guard de seguridad que ProductoServiceMixin/ServicioServiceMixin
        (api_mixins.py): no se borra un item en uso, para no perder en CASCADE
        el historial de Kardex asociado por un clic accidental. Para ActivoFijo
        el equivalente de "activo=False" es su propio estado terminal
        (BAJA/VENDIDO) — no se inventa un campo nuevo, se reutiliza el que ya
        existe en el modelo.
        """
        if instance.estado not in (ActivoFijo.Estado.BAJA, ActivoFijo.Estado.VENDIDO):
            raise ValidationError(
                "No se puede eliminar un activo fijo en uso. "
                "Cambie su estado a 'De Baja' o 'Vendido' antes de borrarlo."
            )
        instance.delete()
        return True

    def service_activo_list_all(self):
        """QuerySet optimizado para DataTables ajax directo."""
        return ActivoFijoSelector.get_list().order_by("nombre")

    def service_activo_get_offcanvas_context(self, id_instancia=None):
        """Contexto para formulario de activo fijo (HTMX Offcanvas)."""
        activo = None
        if id_instancia:
            activo = ActivoFijoSelector.get_detail(activo_uuid=id_instancia)

        categorias = (
            CategoriaItem.objects.filter(
                activo=True,
                aplicacion__in=[CategoriaItem.Aplicacion.ACTIVO, CategoriaItem.Aplicacion.TODO],
            )
            .only("id", "uuid", "nombre", "aplicacion")
            .order_by("nombre")[:100]
        )
        return {
            "activo": activo,
            "categorias": categorias,
        }


class MovimientoServiceMixin:
    """Mixin para logica de Movimientos de Inventario (Kardex)."""

    def service_movimiento_perform_create(self, serializer):
        """Guarda el movimiento y recalcula stock atomicamente (v3.8.1: soporta Activo Fijo)."""
        data = serializer.validated_data
        producto = data.get("producto")
        activo_fijo = data.get("activo_fijo")

        if data["tipo"] in KardexService.TIPOS_TRASLADO:
            raise ValidationError(
                "Los movimientos de traslado se generan solo desde un traslado entre sedes."
            )
        # INV-013: autor del registro manual -- PerfilCRUDService.perfil_de() lo crea
        # perezosamente si el usuario autenticado todavia no tiene Perfil.
        from apps.perfil.services.crud_service import PerfilCRUDService

        creado_por = PerfilCRUDService.perfil_de(getattr(self.request, "user", None))
        if producto:
            movimiento = KardexService.registrar_movimiento(
                producto_id=producto.id,
                tipo=data["tipo"],
                cantidad=data["cantidad"],
                costo_unitario=data.get("costo_unitario") or Decimal("0"),
                origen_referencia=data.get("origen_referencia"),
                cliente_referencia=data.get("cliente_referencia"),
                observaciones=data.get("observaciones"),
                gobernar=True,
                creado_por=creado_por,
            )
        elif activo_fijo:
            movimiento = KardexService.registrar_movimiento_activo(
                activo_fijo_id=activo_fijo.id,
                tipo=data["tipo"],
                costo_unitario=data.get("costo_unitario") or Decimal("0"),
                origen_referencia=data.get("origen_referencia"),
                cliente_referencia=data.get("cliente_referencia"),
                observaciones=data.get("observaciones"),
                gobernar=True,
                creado_por=creado_por,
            )
        else:
            raise ValidationError("Debe especificar un Producto o un Activo Fijo.")

        serializer.instance = movimiento
        return movimiento

    def service_movimiento_perform_update(self, instance, validated_data):
        """Actualiza movimiento delegando recalculo atomico a KardexService."""
        return KardexService.actualizar_movimiento(
            movimiento=instance,
            nueva_cantidad=validated_data.get("cantidad"),
            nuevo_tipo=validated_data.get("tipo"),
            nuevo_costo=validated_data.get("costo_unitario"),
            nuevo_origen=validated_data.get("origen_referencia"),
            nuevas_observaciones=validated_data.get("observaciones"),
            usuario=self._perfil_del_request(),
        )

    def _perfil_del_request(self):
        from apps.perfil.services.crud_service import PerfilCRUDService

        return PerfilCRUDService.perfil_de(getattr(self.request, "user", None))

    def service_movimiento_perform_destroy(self, instance):
        """Elimina movimiento delegando recalculo atomico a KardexService."""
        KardexService.eliminar_movimiento(movimiento=instance)

    def service_movimiento_get_offcanvas_context(self, id_instancia=None):
        """Contexto para formulario de registro/edicion de movimiento (Kardex)."""
        movimiento = None
        if id_instancia:
            try:
                movimiento = MovimientoInventarioSelector.get_detail(movimiento_uuid=id_instancia)
            except MovimientoInventario.DoesNotExist:
                movimiento = None
        return {
            "movimiento": movimiento,
            "tipos": MovimientoInventario.TipoMovimiento.choices,
        }


class TrasladoInventarioServiceMixin:
    """Mixin para inyectar el flujo de Traslado entre Sedes (F21) en el ViewSet."""

    def get_qs_list(self, estado=None):
        return TrasladoInventarioSelector.get_list(estado=estado)

    def get_qs_detail(self, traslado_uuid):
        return TrasladoInventarioSelector.get_detail(traslado_uuid)

    def service_traslado_solicitar(self, usuario_id, data: dict):
        return TrasladoInventarioService.solicitar(
            producto_id=data["producto"].id,
            cantidad=data["cantidad"],
            sede_origen_id=data["sede_origen"].id,
            sede_destino_id=data["sede_destino"].id,
            usuario_id=usuario_id,
            area_origen_id=data.get("area_origen").id if data.get("area_origen") else None,
            area_destino_id=data.get("area_destino").id if data.get("area_destino") else None,
            motivo=data.get("motivo", ""),
        )

    def service_traslado_aprobar(self, traslado_uuid, usuario_id, autoaprobado=False):
        return TrasladoInventarioService.aprobar(
            traslado_uuid=traslado_uuid,
            usuario_id=usuario_id,
            autoaprobado=autoaprobado,
        )

    def service_traslado_enviar(self, traslado_uuid):
        return TrasladoInventarioService.enviar(traslado_uuid=traslado_uuid)

    def service_traslado_recibir(self, traslado_uuid, usuario_id):
        return TrasladoInventarioService.recibir(
            traslado_uuid=traslado_uuid,
            usuario_id=usuario_id,
        )

    def service_traslado_cancelar(self, traslado_uuid):
        return TrasladoInventarioService.cancelar(traslado_uuid=traslado_uuid)


class HistorialServiceMixin:
    """Mixin para logica de Historial de Servicios."""

    def service_historial_get_queryset(self):
        """QuerySet optimizado con select_related y campos explicitos."""
        return (
            HistorialServicio.objects.select_related("servicio")
            .only(
                "id",
                "uuid",
                "fecha_registro",
                "cantidad",
                "valor_cobrado",
                "origen_referencia",
                "cliente_referencia",
                "observaciones",
                "servicio",
                "servicio__uuid",
                "servicio__codigo",
                "servicio__nombre",
            )
            .order_by("-fecha_registro")
        )
