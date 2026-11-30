"""
ViewSets para Cotizaciones v2.62.0 - SINTEL FSD
"""

import logging
from decimal import Decimal

from django.http import FileResponse, HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.mixins import FechaEnEjercicioMixin, ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsAdminOrReadOnly
from apps.core.api.renderers import SafeTemplateHTMLRenderer
from apps.core.datatable import ColumnFilter, ColumnFilterType, DataTableServer, DataTableSpec
from apps.perfil.services.crud_service import PerfilCRUDService

from ..models import Cotizacion, CotizacionItem, Producto, Servicio
from ..services import (
    CotizacionItemServiceMixin,
    CotizacionPDFExportService,
    CotizacionServiceMixin,
    ProductoServiceMixin,
    ServicioServiceMixin,
)
from ..services.aprobacion_cliente_service import AprobacionClienteService
from ..services.business_service import CotizacionService
from ..services.factura_link_service import ORDEN_CONFIANZA, CotizacionFacturaService
from ..services.selectors import CotizacionSelector
from .serializers import (
    AprobacionClienteSerializer,
    CotizacionItemSerializer,
    CotizacionListSerializer,
    CotizacionSerializer,
    CrearDesdeFacturasSerializer,
    ProductoSerializer,
    ServicioSerializer,
    SoporteAprobacionSerializer,
    VincularFacturaSerializer,
    VincularFacturasSerializer,
)

logger = logging.getLogger(__name__)


class ProductoViewSet(ProductoServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    serializer_class = ProductoSerializer
    permission_classes = [IsAdminOrReadOnly]
    queryset = Producto.objects.none()

    def get_queryset(self):
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            instance = self.service_crear_producto(serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(instance).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        partial = kwargs.get("partial", False)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        try:
            updated = self.service_actualizar_producto(instance, serializer)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(updated).data)

    def destroy(self, request, *args, **kwargs):
        """DELETE via Service Layer (antes bypaseaba a business/crud service --
        hallazgo real, auditoria REL Cotizaciones FASE 5, 2026-08-26)."""
        instance = self.get_object()
        self.service_eliminar_producto(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, **kwargs):
        """El backend ya soportaba PATCH; el boton 'Editar' de la grilla era
        un stub (console.log, sin efecto) porque nunca existio esta vista ni
        su template de edicion -- hallazgo real, auditoria de modernizacion
        Cotizaciones, 2026-08-27. Reutiliza el mismo template de creacion
        (Regla Absoluta #1: no crear un segundo formulario)."""
        instance = self.get_object()
        return Response(
            {"instance": instance},
            template_name="cotizaciones/offcanvas_crear_producto.html",
        )


class ServicioViewSet(ServicioServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    serializer_class = ServicioSerializer
    permission_classes = [IsAdminOrReadOnly]
    queryset = Servicio.objects.none()

    def get_queryset(self):
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = self.service_crear_servicio(serializer)
        return Response(self.get_serializer(instance).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        partial = kwargs.get("partial", False)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        updated = self.service_actualizar_servicio(instance, serializer)
        return Response(self.get_serializer(updated).data)

    def destroy(self, request, *args, **kwargs):
        """DELETE via Service Layer (antes bypaseaba a business/crud service --
        hallazgo real, auditoria REL Cotizaciones FASE 5, 2026-08-26)."""
        instance = self.get_object()
        self.service_eliminar_servicio(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, **kwargs):
        """Ver ProductoViewSet.render_offcanvas_editar -- mismo hallazgo y
        mismo fix (boton 'Editar' era un stub sin vista de edicion)."""
        instance = self.get_object()
        return Response(
            {"instance": instance},
            template_name="cotizaciones/offcanvas_crear_servicio.html",
        )


class CotizacionViewSet(
    FechaEnEjercicioMixin, CotizacionServiceMixin, ServiceErrorMixin, BaseModelViewSet
):
    campo_fecha_ejercicio = "fecha_emision"
    lookup_field = "uuid"
    queryset = Cotizacion.objects.none()
    serializer_class = CotizacionSerializer
    permission_classes = [IsAdminOrReadOnly]
    renderer_classes = [JSONRenderer]
    pagination_class = StandardResultsSetPagination

    def get_queryset(self):
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def get_serializer_class(self):
        if self.action == "list":
            return CotizacionListSerializer
        return CotizacionSerializer

    @action(detail=False, methods=["post"], url_path="dt")
    def dt(self, request):
        """
        DataTables 3.x server-side (mismo patron ya validado en Ventas/
        Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
        Proyectos/Inventario/Contabilidad -- ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md, extendido aqui
        a Cotizaciones). Reemplaza el Tabulator client-side de
        cotizaciones.table.js (traia TODAS las cotizaciones en un solo GET
        sin busqueda por columna server-side). Los KPIs (Total/Borrador/
        Enviada/Aceptada/Vencidas/Monto) se extraen a CotizacionKpisView
        (mismo patron ya usado en Ventas/Compras/Gastos/Proyectos/
        Inventario) -- antes se computaban client-side sobre TODAS las
        filas ya cargadas por Tabulator, incompatible con paginacion
        server-side.
        """
        from ..services.procesos_service import anotar_procesos

        base_qs = anotar_procesos(self.get_qs_list())

        spec = DataTableSpec(
            fields_map={
                0: "numero_cotizacion",
                1: "cliente__razon_social",
                2: "fecha_emision",
                3: "fecha_vencimiento",
                4: "estado",
                5: "total_con_impuestos",
                6: "factura_numero",
            },
            search_fields=["numero_cotizacion", "codigo_unico", "cliente__razon_social"],
            base_qs=base_qs,
            serializer=CotizacionListSerializer,
            column_filters={
                0: ColumnFilter("numero_cotizacion", ColumnFilterType.ICONTAINS),
                1: ColumnFilter("cliente__razon_social", ColumnFilterType.ICONTAINS),
                2: ColumnFilter("fecha_emision", ColumnFilterType.DATE_RANGE),
                3: ColumnFilter("fecha_vencimiento", ColumnFilterType.DATE_RANGE),
                4: ColumnFilter("estado", ColumnFilterType.EXACT),
                5: ColumnFilter("total_con_impuestos", ColumnFilterType.NUMBER_RANGE),
            },
        )
        return DataTableServer(spec).handle(request)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = self.service_crear_cotizacion(serializer)
        return Response(self.get_serializer(instance).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        partial = kwargs.get("partial", False)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        updated = self.service_actualizar_cotizacion(instance, serializer)
        return Response(self.get_serializer(updated).data, status=status.HTTP_200_OK)

    def destroy(self, request, *args, **kwargs):
        """DELETE via Service Layer -- antes usaba el destroy() por defecto
        de DRF (hard-delete directo, sin ningun chequeo de trazabilidad).
        Bloqueado si la cotizacion ya fue vinculada a una Factura (ver
        CotizacionService.eliminar_cotizacion) -- hallazgo real, auditoria
        REL Cotizaciones FASE 5, 2026-08-26."""
        instance = self.get_object()
        self.service_eliminar_cotizacion(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"], url_path="exportar-pdf")
    def exportar_pdf(self, request, **kwargs):
        """Descarga el PDF sin importar el estado (nunca cambia el estado --
        mismo criterio que siempre tuvo este endpoint). Para la transicion
        BORRADOR->ENVIADA gated por PDF, usar POST .../generar-pdf/."""
        instance = self.get_object()
        pdf_content = CotizacionPDFExportService.generar_pdf_publico(instance, request)
        if not pdf_content:
            return Response(
                {"error": "Error generando PDF"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        filename = f"Cotizacion_{instance.codigo_unico or instance.numero_cotizacion}.pdf"
        response = HttpResponse(pdf_content, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=["post"], url_path="generar-pdf")
    def generar_pdf(self, request, **kwargs):
        """COTIZACIONES-02 Fase 04: BORRADOR -> genera PDF -> exito: ENVIADA
        / error: permanece BORRADOR. Si la cotizacion ya no esta en
        BORRADOR, genera el PDF igual (compatibilidad con exportar-pdf) pero
        no toca el estado. Devuelve el PDF como adjunto (mismo
        Content-Disposition que exportar-pdf) para no romper consumidores
        que ya esperan descargar el archivo en la misma llamada."""
        instance = self.get_object()
        usuario = PerfilCRUDService.perfil_de(request.user)
        cotizacion, pdf_content = CotizacionService.generar_pdf_y_enviar(instance, usuario=usuario)
        filename = f"Cotizacion_{cotizacion.codigo_unico or cotizacion.numero_cotizacion}.pdf"
        response = HttpResponse(pdf_content, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["X-Cotizacion-Estado"] = cotizacion.estado
        return response

    @action(detail=True, methods=["post"], url_path="solicitar-aprobacion")
    def solicitar_aprobacion(self, request, **kwargs):
        """LOOP 5 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md): gate
        administrativo ANTES de enviar al cliente -- distinto de
        aprobar/rechazar de arriba (esos son la decision del CLIENTE sobre
        una cotizacion ya ENVIADA). Crea la SolicitudAprobacion real; el
        Centro de Aprobaciones del Dashboard decide (ver apps.approvals). CotizacionService.generar_pdf_y_enviar() la exige antes
        de permitir el primer envio."""
        instance = self.get_object()
        usuario = PerfilCRUDService.perfil_de(request.user)
        cotizacion = CotizacionService.solicitar_aprobacion(instance, usuario)
        return Response(self.get_serializer(cotizacion).data)

    @action(
        detail=False,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/crear",
    )
    def render_offcanvas_crear(self, request):
        context = {
            "cotizacion": None,
            "clientes": CotizacionSelector.get_clientes_activos(),
            "configuraciones": CotizacionSelector.get_configuraciones_activas(),
        }
        return Response(context, template_name="cotizaciones/editor_cotizacion.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/editar",
    )
    def render_offcanvas_editar(self, request, **kwargs):
        cotizacion = self.get_object()
        context = {
            "cotizacion": cotizacion,
            "clientes": CotizacionSelector.get_clientes_activos(),
            "configuraciones": CotizacionSelector.get_configuraciones_activas(),
        }
        return Response(context, template_name="cotizaciones/editor_cotizacion.html")

    @action(
        detail=True,
        methods=["get"],
        renderer_classes=[SafeTemplateHTMLRenderer],
        url_path="render-offcanvas/detalle",
    )
    def render_offcanvas_detalle(self, request, **kwargs):
        cotizacion = self.get_object()
        return Response(
            {
                "cotizacion": cotizacion,
                "resumen": CotizacionService.resumen(cotizacion),
                **AprobacionClienteService.contexto_detalle(cotizacion),
            },
            template_name="cotizaciones/offcanvas_detalle_cotizacion.html",
        )

    @action(detail=True, methods=["post"], url_path="recalcular")
    def recalcular(self, request, **kwargs):
        instance = self.get_object()
        CotizacionService.calcular_totales(instance.id)
        instance.refresh_from_db()
        return Response(self.get_serializer(instance).data)

    # ------------------------------------------------------------------
    # Maquina de estados (COTIZACIONES-01, extendida en COTIZACIONES-02
    # Fase 05) -- accion de dominio explicita, nunca PATCH generico al
    # campo 'estado'. BORRADOR->ENVIADA ya no es una transicion manual --
    # solo ocurre gated por PDF exitoso en generar_pdf() arriba.
    # ------------------------------------------------------------------
    def _cambiar_estado_action(self, nuevo_estado, request):
        # CotizacionService.cambiar_estado() lanza rest_framework.exceptions
        # .ValidationError -- DRF la captura automaticamente y responde 400
        # con el detalle estructurado, igual que create()/update() de esta
        # misma vista (no envuelven sus propias llamadas al service).
        instance = self.get_object()
        usuario = PerfilCRUDService.perfil_de(request.user)
        motivo = request.data.get("motivo", "") if hasattr(request, "data") else ""
        cotizacion = CotizacionService.cambiar_estado(
            instance, nuevo_estado, usuario=usuario, motivo=motivo
        )
        return Response(self.get_serializer(cotizacion).data)

    @action(detail=True, methods=["post"], url_path="volver-a-borrador")
    def volver_a_borrador(self, request, **kwargs):
        return self._cambiar_estado_action(Cotizacion.Estado.BORRADOR, request)

    @action(detail=True, methods=["post"], url_path="aprobar")
    def aprobar(self, request, **kwargs):
        return self._cambiar_estado_action(Cotizacion.Estado.APROBADA, request)

    @extend_schema(request=AprobacionClienteSerializer, responses={200: CotizacionSerializer})
    @action(detail=True, methods=["post"], url_path="aprobar-cliente")
    def aprobar_cliente(self, request, **kwargs):
        """El cliente aprobó: la cotización (borrador o enviada) queda APROBADA, con su aprobación
        escrita u orden de compra si se anexa."""
        instance = self.get_object()
        entrada = AprobacionClienteSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        cotizacion = AprobacionClienteService.registrar(
            instance,
            usuario=PerfilCRUDService.perfil_de(request.user),
            **entrada.validated_data,
        )
        return Response(self.get_serializer(cotizacion).data)

    @extend_schema(
        methods=["get"], responses={200: SoporteAprobacionSerializer(many=True)}, filters=False
    )
    @extend_schema(
        methods=["post"],
        request=SoporteAprobacionSerializer,
        responses={201: SoporteAprobacionSerializer},
    )
    @action(
        detail=True,
        methods=["get", "post"],
        url_path="soportes-aprobacion",
        pagination_class=None,
    )
    def soportes_aprobacion(self, request, **kwargs):
        """Aprobaciones escritas y órdenes de compra del cliente de una cotización aprobada."""
        instance = self.get_object()
        if request.method == "GET":
            filas = AprobacionClienteService.soportes(instance)
            return Response(SoporteAprobacionSerializer(filas, many=True).data)
        entrada = SoporteAprobacionSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        soporte = AprobacionClienteService.anexar(
            instance,
            usuario=PerfilCRUDService.perfil_de(request.user),
            **entrada.validated_data,
        )
        return Response(SoporteAprobacionSerializer(soporte).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(
        detail=True,
        methods=["get"],
        url_path=r"soportes-aprobacion/(?P<soporte_uuid>[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})/descargar",
    )
    def descargar_soporte_aprobacion(self, request, soporte_uuid=None, **kwargs):
        """Descarga autenticada: el archivo vive fuera de /media/ y debe ser de esta cotización."""
        instance = self.get_object()
        soporte = AprobacionClienteService.soportes(instance).filter(uuid=soporte_uuid).first()
        if soporte is None or not soporte.archivo.storage.exists(soporte.archivo.name):
            raise NotFound("Soporte no encontrado para esta cotización.")
        return FileResponse(
            soporte.archivo.open("rb"), as_attachment=True, filename=soporte.nombre_original
        )

    @action(detail=True, methods=["post"], url_path="rechazar")
    def rechazar(self, request, **kwargs):
        return self._cambiar_estado_action(Cotizacion.Estado.RECHAZADA, request)

    @action(detail=True, methods=["post"], url_path="archivar")
    def archivar(self, request, **kwargs):
        return self._cambiar_estado_action(Cotizacion.Estado.ARCHIVADA, request)

    @action(detail=True, methods=["get"], url_path="historial")
    def historial(self, request, **kwargs):
        """COTIZACIONES-02 Fase 03: lectura del historial append-only."""
        instance = self.get_object()
        filas = instance.historial_estados.select_related("usuario__user").all()
        payload = [
            {
                "estado_anterior": h.estado_anterior,
                "estado_nuevo": h.estado_nuevo,
                "usuario": str(h.usuario.user) if h.usuario_id else None,
                "motivo": h.motivo,
                "created_at": h.created_at.isoformat(),
            }
            for h in filas
        ]
        return Response(payload)

    @extend_schema(request=VincularFacturasSerializer, responses={200: dict})
    @action(detail=False, methods=["post"], url_path="vincular-facturas")
    def vincular_facturas(self, request, **kwargs):
        """Asocia por VALOR (y cliente/fecha) cada factura de venta a su cotizacion; la cotizacion
        queda APROBADA. `modo=simular` solo propone; `modo=aplicar` asocia las de la coincidencia pedida."""
        serializer = VincularFacturasSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        return Response(
            CotizacionFacturaService.vincular_por_valor(
                aplicar=d["modo"] == "aplicar",
                confianza_minima=d["confianza_minima"],
                desde=d.get("desde"),
                hasta=d.get("hasta"),
                usuario=PerfilCRUDService.perfil_de(request.user),
                tolerancia=d["tolerancia"],
                precio_primero=d["precio_primero"],
            )
        )

    @extend_schema(request=CrearDesdeFacturasSerializer, responses={200: dict})
    @action(detail=False, methods=["post"], url_path="crear-desde-facturas")
    def crear_desde_facturas(self, request, **kwargs):
        """Crea (y deja APROBADA y asociada) la cotizacion de cada factura de venta que no tiene ninguna.
        `modo=simular` solo lista las facturas; `modo=aplicar` crea las cotizaciones."""
        serializer = CrearDesdeFacturasSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        pedidas = {str(u) for u in d["facturas"]} if d.get("facturas") else None
        facturas = [
            f
            for f in CotizacionFacturaService.facturas_sin_cotizacion()
            if pedidas is None or str(f.uuid) in pedidas
        ]
        creadas, errores = [], []
        if d["modo"] == "aplicar":
            perfil = PerfilCRUDService.perfil_de(request.user)
            for f in facturas:
                try:
                    cot = CotizacionFacturaService.crear_desde_factura(f, usuario=perfil)
                    creadas.append({"factura": f.numero, "cotizacion": cot.numero_cotizacion})
                except Exception as exc:
                    errores.append({"factura": f.numero, "error": str(exc)})
        return Response(
            {
                "aplicado": d["modo"] == "aplicar",
                "facturas": [
                    {"numero": f.numero, "cliente": f.receptor_razon_social, "total": str(f.total)}
                    for f in facturas
                ],
                "creadas": creadas,
                "errores": errores,
            }
        )

    @extend_schema(request=VincularFacturaSerializer, responses={200: dict})
    @action(detail=True, methods=["post"], url_path="vincular-factura")
    def vincular_factura(self, request, **kwargs):
        """Asocia UNA factura de venta a esta cotizacion (debe estar APROBADA)."""
        from apps.facturas.models import Factura

        instance = self.get_object()
        serializer = VincularFacturaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        factura = Factura.objects.filter(uuid=serializer.validated_data["factura_uuid"]).first()
        if factura is None:
            return Response(
                {"error": "not_found", "message": "La factura no existe."},
                status=status.HTTP_404_NOT_FOUND,
            )
        factura = CotizacionFacturaService.vincular(
            instance, factura, usuario=PerfilCRUDService.perfil_de(request.user)
        )
        return Response(
            {
                "factura_uuid": str(factura.uuid),
                "factura_numero": factura.numero,
                "cotizacion_uuid": str(instance.uuid),
                "diferencia": str(abs((instance.total_con_impuestos or 0) - (factura.total or 0))),
            }
        )

    @action(detail=True, methods=["post"], url_path="desvincular-factura")
    def desvincular_factura(self, request, **kwargs):
        """Quita la asociacion con su factura (la cotizacion conserva su estado)."""
        from apps.facturas.models import Factura

        instance = self.get_object()
        factura = Factura.objects.filter(cotizacion_uuid=instance.uuid).first()
        if factura is None:
            return Response(
                {"error": "sin_factura", "message": "Esta cotización no tiene factura asociada."},
                status=status.HTTP_404_NOT_FOUND,
            )
        CotizacionFacturaService.desvincular(factura)
        return Response({"factura_numero": factura.numero})

    @action(detail=True, methods=["get"], url_path="facturas-candidatas")
    def facturas_candidatas(self, request, **kwargs):
        """Facturas de venta sin cotizacion que encajan (por valor y cliente) con esta cotizacion."""
        instance = self.get_object()
        candidatas = []
        for fac in CotizacionFacturaService.facturas_sin_cotizacion():
            e = CotizacionFacturaService._evaluar(instance, fac)
            if e:
                candidatas.append(
                    {
                        "uuid": str(fac.uuid),
                        "numero": fac.numero,
                        "fecha": str(CotizacionFacturaService._fecha(fac)),
                        "cliente": fac.receptor_razon_social,
                        "total": str(fac.total),
                        "nivel": e["nivel"],
                        "diferencia": str(e["diferencia"]),
                        "motivos": e["motivos"],
                    }
                )
        candidatas.sort(key=lambda c: (-ORDEN_CONFIANZA[c["nivel"]], Decimal(c["diferencia"])))
        return Response({"candidatas": candidatas})

    @action(detail=True, methods=["post"], url_path="convertir-a-venta")
    def convertir_a_venta(self, request, **kwargs):
        """Solo desde APROBADA (mandato §6). Idempotente (§14): un segundo
        POST devuelve la misma Venta ya creada, con 200 (no 201). Import
        diferido de Venta (apps externas siempre dentro del metodo, mismo
        criterio que eliminar_cotizacion() con Factura)."""
        instance = self.get_object()
        from apps.ventas.models import Venta

        ya_existia = Venta.objects.filter(cotizacion_uuid=instance.uuid).exists()
        venta = CotizacionService.convertir_a_venta(instance)
        payload = {
            "uuid": str(venta.uuid),
            "estado": venta.estado,
            "cliente_id": venta.cliente_id,
            "subtotal": str(venta.subtotal),
            "impuestos": str(venta.impuestos),
            "total_neto": str(venta.total_neto),
            "cotizacion_uuid": str(venta.cotizacion_uuid),
        }
        return Response(
            payload, status=status.HTTP_200_OK if ya_existia else status.HTTP_201_CREATED
        )

    @action(detail=True, methods=["post"], url_path="facturar-venta")
    def facturar_venta(self, request, **kwargs):
        """COTIZACIONES-02 Fase 07: Venta (ya creada via convertir-a-venta)
        -> Factura VENTA, reutilizando VentaBusinessService.
        procesar_y_facturar_venta(). Idempotente por herencia (COMERCIAL-04):
        un segundo POST devuelve la misma Venta/Factura, 200 en vez de 201."""
        instance = self.get_object()
        sede_id = request.data.get("sede_id") if hasattr(request, "data") else None
        venta, status_code = CotizacionService.facturar_venta_de_cotizacion(
            instance, sede_id=sede_id
        )
        payload = {
            "uuid": str(venta.uuid),
            "estado": venta.estado,
            "factura_uuid": str(venta.factura_asociada.uuid) if venta.factura_asociada_id else None,
            "cotizacion_uuid": str(venta.cotizacion_uuid),
        }
        return Response(payload, status=status_code)

    @action(detail=True, methods=["post"], url_path="convertir-a-proyecto")
    def convertir_a_proyecto(self, request, **kwargs):
        """COTIZACIONES-02 Fase 11: items SERVICIO de una cotizacion APROBADA
        -> Proyecto (reutiliza orchestrate_create_proyecto ya existente).
        Idempotente por codigo derivado -- ver CotizacionService.
        convertir_a_proyecto()."""
        instance = self.get_object()
        proyecto = CotizacionService.convertir_a_proyecto(instance)
        payload = {
            "uuid": str(proyecto.uuid),
            "codigo": proyecto.codigo,
            "nombre": proyecto.nombre,
            "valor_contrato_proyectado": str(proyecto.valor_contrato_proyectado),
        }
        return Response(payload, status=status.HTTP_200_OK)


class CotizacionItemViewSet(CotizacionItemServiceMixin, ServiceErrorMixin, BaseModelViewSet):
    serializer_class = CotizacionItemSerializer
    permission_classes = [IsAdminOrReadOnly]
    queryset = CotizacionItem.objects.none()

    def get_queryset(self):
        if self.action == "list":
            return self.get_qs_list()
        return self.get_qs_detail()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = self.service_crear_item(serializer)
        return Response(self.get_serializer(instance).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        partial = kwargs.get("partial", False)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        updated = self.service_actualizar_item(instance, serializer)
        return Response(self.get_serializer(updated).data, status=status.HTTP_200_OK)

    def destroy(self, _request, *args, **kwargs):
        instance = self.get_object()
        self.service_eliminar_item(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)
