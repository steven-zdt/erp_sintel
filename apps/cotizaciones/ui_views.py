"""
Vistas UI para Cotizaciones v2.62.0 - SINTEL FSD
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Sum
from django.http import Http404
from django.utils import timezone
from django.views.generic import TemplateView

from .models import Cotizacion
from .services import CotizacionSelector
from .services.aprobacion_cliente_service import AprobacionClienteService
from .services.business_service import CotizacionService


class CotizacionTemplateView(LoginRequiredMixin, TemplateView):
    """Vista base para templates (solo renderiza HTML)."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Uso de Selectors para carga optimizada
        context["clientes"] = CotizacionSelector.get_clientes_activos()
        context["configuraciones"] = CotizacionSelector.get_configuraciones_activas()
        return context


class CotizacionKpisView(LoginRequiredMixin, TemplateView):
    """
    KPIs del listado principal de Cotizaciones (Total/Borrador/Enviada/
    Aceptada/Vencidas/Monto), extraidos al migrar la grilla a DataTables --
    antes se computaban 100% client-side en cotizaciones.table.js sobre
    TODAS las filas ya cargadas por Tabulator (dataLoaded/dataFiltered);
    con paginacion server-side eso ya no es posible, mismo patron ya usado
    en Ventas/Compras/Gastos/Proyectos/Inventario.
    """

    template_name = "cotizaciones/partials/kpis_cotizaciones.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        qs = CotizacionSelector.get_list()
        hoy = timezone.localdate()
        por_estado = {
            fila["estado"]: fila
            for fila in qs.order_by()
            .values("estado")
            .annotate(n=Count("id"), monto=Sum("total_con_impuestos"))
        }

        def _tarjeta(estado):
            fila = por_estado.get(estado) or {}
            return {"n": fila.get("n", 0), "monto": fila.get("monto") or 0}

        context["borrador"] = _tarjeta("BORRADOR")
        context["enviada"] = _tarjeta("ENVIADA")
        context["aprobada"] = _tarjeta("APROBADA")
        context["rechazada"] = _tarjeta("RECHAZADA")
        context["archivada"] = _tarjeta("ARCHIVADA")
        # Abiertas = lo que aun puede cerrarse (borrador + enviada); "vencidas" son las abiertas cuya
        # fecha de vencimiento ya paso.
        context["abiertas"] = {
            "n": context["borrador"]["n"] + context["enviada"]["n"],
            "monto": context["borrador"]["monto"] + context["enviada"]["monto"],
        }
        context["vencidas"] = qs.filter(
            estado__in=["BORRADOR", "ENVIADA"], fecha_vencimiento__lt=hoy
        ).count()
        context["total"] = qs.count()
        return context


class CotizacionEditorTemplateView(CotizacionTemplateView):
    """Vista para editor con UUID."""

    template_name = "cotizaciones/editor_cotizacion.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        uuid = kwargs.get("uuid")
        if uuid:
            try:
                context["cotizacion"] = CotizacionSelector.get_detail_by_uuid(uuid).get()
                context["is_draft"] = False
            except Cotizacion.DoesNotExist:
                raise Http404("Cotizacion no encontrada") from None
        else:
            context["cotizacion"] = None
            context["is_draft"] = True
        return context


class CotizacionEditorDraftView(CotizacionEditorTemplateView):
    """Vista para editor en modo borrador."""

    template_name = "cotizaciones/editor_cotizacion.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["cotizacion"] = None
        context["is_draft"] = True
        return context


class ConfiguracionCrearOffcanvasView(CotizacionTemplateView):
    """Vista para offcanvas de creacion de plantilla."""

    template_name = "cotizaciones/offcanvas_plantilla_crear.html"


class ConfiguracionEditarOffcanvasView(CotizacionTemplateView):
    """Vista para offcanvas de edicion de plantilla."""

    template_name = "cotizaciones/offcanvas_plantilla_editar.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        config_uuid = kwargs.get("uuid")
        if config_uuid:
            context["configuracion"] = CotizacionSelector.get_configuracion_by_uuid(config_uuid)
            if not context["configuracion"]:
                raise Http404("Configuracion no encontrada")
        return context


class ConfiguracionListOffcanvasView(CotizacionTemplateView):
    """Vista para offcanvas de lista de plantillas."""

    template_name = "cotizaciones/offcanvas_list_plantillas.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["plantillas"] = CotizacionSelector.get_configuraciones_lista_completa()
        return context


class ConfiguracionVerOffcanvasView(CotizacionTemplateView):
    """Vista para offcanvas de detalle de plantilla."""

    template_name = "cotizaciones/offcanvas_plantilla_detalle.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        config_uuid = kwargs.get("uuid")
        if config_uuid:
            context["configuracion"] = CotizacionSelector.get_configuracion_by_uuid(config_uuid)
            if not context["configuracion"]:
                raise Http404("Configuracion no encontrada")
        return context


class CotizacionDetalleOffcanvasView(CotizacionTemplateView):
    """Vista para offcanvas de detalle de cotizacion."""

    template_name = "cotizaciones/offcanvas_detalle_cotizacion.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        uuid = kwargs.get("uuid")
        if uuid:
            try:
                context["cotizacion"] = CotizacionSelector.get_detail_by_uuid(uuid).get()
            except Cotizacion.DoesNotExist:
                raise Http404("Cotizacion no encontrada") from None
            context["resumen"] = CotizacionService.resumen(context["cotizacion"])
            context["utilidad"] = CotizacionService.resumen_utilidad(context["cotizacion"])
            context.update(AprobacionClienteService.contexto_detalle(context["cotizacion"]))
            # El boton de la tabla abre el panel con el formulario de aprobacion ya desplegado.
            context["abrir_aprobacion"] = bool(self.request.GET.get("aprobar"))
            context["abrir_factura"] = bool(self.request.GET.get("facturar"))
        return context
