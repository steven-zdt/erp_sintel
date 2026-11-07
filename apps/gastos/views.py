"""
Vistas HTML server-rendered para los listados de gastos.

Ambas grillas ("Gastos"/Documentos Soporte y "Resoluciones DIAN") migraron a
DataTables -- POST /api/v1/gastos/dt/ (GastoViewSet.dt()) y POST
/api/v1/gastos/resoluciones/dt/ (ResolucionDIANViewSet.dt()) + DataTables JS,
ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md. DocumentoSoporteTable/
DocumentoSoporteTableView y ResolucionDIANTable/ResolucionDIANTableView
(django-tables2) retirados. Solo queda GastoKpisView (KPIs de "Gastos").
"""

import datetime as dt
from decimal import Decimal

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Sum
from django.views.generic import TemplateView

from apps.core.ejercicios import fecha_referencia
from apps.gastos.choices.categoria_contable import CATEGORIA_CONTABLE_CHOICES
from apps.gastos.models import DocumentoSoporte
from apps.gastos.services.selectors import DocumentoSelector

MESES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
ETIQUETA_CATEGORIA = dict(CATEGORIA_CONTABLE_CHOICES)


def _gastado_mes(anio: int, mes: int) -> Decimal:
    """Total de los documentos NO anulados del mes (el mismo criterio del resumen financiero)."""
    return DocumentoSoporte.objects.filter(
        fecha__year=anio, fecha__month=mes, anulado=False
    ).aggregate(t=Sum("total"))["t"] or Decimal("0")


class GastoKpisView(LoginRequiredMixin, TemplateView):
    """Renderiza los KPIs de Documentos Soporte (pestaña "Gastos")."""

    template_name = "gastos/partials/kpis_gastos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Las tarjetas muestran el panorama completo: no dependen de los filtros de la tabla.
        qs = DocumentoSelector.get_list()
        vigentes = qs.filter(anulado=False).aggregate(n=Count("id"), monto=Sum("total"))
        context["vigentes"] = {"n": vigentes["n"], "monto": vigentes["monto"] or Decimal("0")}
        context["anulados"] = qs.filter(anulado=True).count()
        context["total_documentos"] = vigentes["n"] + context["anulados"]

        hoy = fecha_referencia()
        mes_anterior = (hoy.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
        actual = _gastado_mes(hoy.year, hoy.month)
        anterior = _gastado_mes(mes_anterior.year, mes_anterior.month)
        context["mes_nombre"] = MESES[hoy.month - 1]
        context["mes_monto"] = actual
        context["mes_anterior_nombre"] = MESES[mes_anterior.month - 1]
        context["mes_variacion"] = round((actual - anterior) / anterior * 100) if anterior else None

        # En que se va la plata este mes: la categoria que mas pesa y su parte del total.
        principal = (
            DocumentoSoporte.objects.filter(
                fecha__year=hoy.year, fecha__month=hoy.month, anulado=False
            )
            .values("categoria_contable")
            .annotate(monto=Sum("total"))
            .order_by("-monto")
            .first()
        )
        if principal and actual:
            context["categoria_principal"] = {
                "nombre": ETIQUETA_CATEGORIA.get(
                    principal["categoria_contable"],
                    principal["categoria_contable"] or "Sin categoría",
                ),
                "monto": principal["monto"],
                "porcentaje": round(principal["monto"] / actual * 100),
            }
        return context
