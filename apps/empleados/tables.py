"""
Tablas server-rendered (django-tables2) para los paneles Detail de los
split-pane Master-Detail de Empleados (historial de nominas/liquidaciones
del empleado seleccionado en el Master). El directorio de Empleados,
Contratos, Resoluciones DIAN, Periodos de Nomina, y los paneles Master de
Nominas/Liquidaciones migraron a DataTables (ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md) -- EmpleadoTable/
ContratoTable/ResolucionDIANTable/PeriodoNominaTable/
NominaEmpleadoMasterTable/LiquidacionEmpleadoMasterTable retiradas, ver
apps/empleados/api/viewsets.py (EmpleadoViewSet.dt()/
con_nominas_dt()/con_liquidaciones_dt(), ContratoViewSet.dt(),
ResolucionDIANViewSet.dt(), PeriodoNominaViewSet.dt()).

Los paneles Detail se quedan aqui: no son listados planos independientes,
dependen de la seleccion hecha en el Master (?empleado_uuid=) -- ver views.py
para el detalle de como se resuelve ese filtrado.
"""

import django_tables2 as tables
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from apps.core.formatting import formatear_cop, formatear_numero_cop
from apps.empleados.models import Devengo, LiquidacionPrestacion
from apps.empleados.services.selectors import DevengoSelector

_BADGE_TIPO_LIQUIDACION = {
    "PRIMA_SERVICIOS": ("erp-badge--info", "bi-award", "Prima de servicios"),
    "CESANTIAS": ("erp-badge--pending", "bi-piggy-bank", "Cesantías"),
    "VACACIONES": ("erp-badge--ok", "bi-sun", "Vacaciones"),
    "LIQUIDACION_DEFINITIVA": ("erp-badge--danger", "bi-file-earmark-break", "Liquidación final"),
}


class DevengoDetailTable(tables.Table):
    """Detail: historico de nominas (Devengo) del empleado seleccionado en el master."""

    # accessor="periodo_mes" (no "fecha_inicio", que es opcional/nulo): django-tables2
    # omite render_periodo() cuando el valor resuelto por accessor esta en empty_values
    # (None esta ahi por defecto), y fecha_inicio suele ser None porque el flujo de
    # creacion de nomina solo exige periodo_mes. Con ese accessor la columna salia
    # siempre vacia aunque render_periodo tuviera el fallback correcto a periodo_mes.
    periodo = tables.Column(accessor="periodo_mes", verbose_name="Período", orderable=False)
    dias_laborados = tables.Column(verbose_name="Días trabajados")
    fecha_pago = tables.DateColumn(verbose_name="Se paga", format="d M Y")
    salario_base = tables.Column(verbose_name="Salario base")
    valor_horas_extras = tables.Column(verbose_name="Horas extra y recargos")
    neto_pagar = tables.Column(verbose_name="Neto a pagar")
    anulado = tables.Column(verbose_name="Estado")
    acciones = tables.Column(empty_values=(), orderable=False, verbose_name="")

    class Meta:
        model = Devengo
        fields = ()
        sequence = (
            "periodo",
            "dias_laborados",
            "fecha_pago",
            "salario_base",
            "valor_horas_extras",
            "neto_pagar",
            "anulado",
            "acciones",
        )
        attrs = {"class": "table table-hover align-middle mb-0", "id": "tabla-nomina-detail"}
        empty_text = "Este colaborador aún no tiene pagos de nómina"
        order_by = ("-fecha_pago", "-periodo_mes")

    def render_periodo(self, record):
        if record.fecha_inicio and record.fecha_fin:
            return format_html(
                '<div class="small lh-sm fw-semibold">{}</div><div class="small text-muted lh-sm">al {}</div>',
                record.fecha_inicio,
                record.fecha_fin,
            )
        return record.periodo_mes or "—"

    def render_dias_laborados(self, value):
        return format_html(
            '<span class="erp-badge">{} días</span>',
            f"{float(value or 0):g}",
        )

    def render_salario_base(self, value):
        return formatear_cop(value, 0)

    def render_valor_horas_extras(self, value):
        if value:
            return format_html(
                '<span class="erp-money erp-num">${}</span>', formatear_numero_cop(value, 0)
            )
        return mark_safe('<span class="text-muted">—</span>')

    def render_neto_pagar(self, record):
        if record.anulado:
            return format_html(
                '<span class="text-decoration-line-through text-muted small">${}</span> <span class="erp-badge erp-badge--danger ms-1">Anulada</span>',
                formatear_numero_cop(record.neto_pagar, 0),
            )
        return format_html(
            '<span class="erp-money erp-num">${}</span>', formatear_numero_cop(record.neto_pagar, 0)
        )

    def revision(self, record) -> dict:
        """Estado del ciclo de aprobacion (Borrador / Pendiente Admin / Devuelta / Aprobada /
        Pagada / Anulada) de las filas de la tabla, calculado una vez para todas."""
        if not hasattr(self, "_revision"):
            self._revision = DevengoSelector.revision_por_devengo(self.data.data)
        return (
            self._revision.get(record.id)
            or DevengoSelector.revision_por_devengo([record])[record.id]
        )

    def hay_en_revision(self) -> bool:
        """Alguna fila espera la decision del Admin: el panel se refresca solo (HTMX)
        para mostrar la devolucion o la aprobacion sin recargar la pagina."""
        if not hasattr(self, "_revision"):
            self._revision = DevengoSelector.revision_por_devengo(self.data.data)
        return any(r["estado"] == "EN_REVISION" for r in self._revision.values())

    def render_anulado(self, record):
        return self.render_revision(record)

    def render_revision(self, record):
        rev = self.revision(record)
        badge = format_html(
            '<span class="erp-badge {}"><i class="bi {}"></i>{}</span>',
            rev["clase"],
            rev["icono"],
            rev["etiqueta"],
        )
        if rev["estado"] != "DEVUELTO":
            return badge
        # Devuelta con novedad: el motivo del Admin queda a la vista, desplegable.
        return format_html(
            '{}<details class="erp-devolucion mt-1 small text-danger" open>'
            '<summary class="fw-semibold">Motivo de la devolución</summary>'
            '<div class="erp-devolucion__texto">{}</div></details>',
            badge,
            rev["comentario"] or "El Admin no dejó comentario.",
        )

    def render_acciones(self, record):
        # feature 2026-09-10: "Ver" (detalle solo lectura) + "PDF" (desprendible
        # para enviar al empleado) -- antes esta columna solo tenia "Anular".
        # feature 2026-10-09: "Editar" -- edicion real de nomina habilitada
        # (DevengoViewSet.update(), antes bloqueado con 405), pedido explicito
        # del usuario. Oculto si ya esta anulada (DevengoBusinessService.
        # procesar_devengo ya rechaza editar una nomina anulada).
        # "Eliminar" borra en cualquier estado, con su asiento y con vista previa
        # (apps/core/eliminacion.py; decision del usuario 2026-11-30).
        botones = format_html(
            '<button type="button" class="btn btn-sm btn-outline-secondary btn-ver-nomina" data-uuid="{0}" title="Ver detalle" aria-label="Ver detalle">'
            '<i class="bi bi-eye"></i></button>'
            '<a href="/api/v1/empleados/devengos/{0}/pdf/" target="_blank" class="btn btn-sm btn-outline-secondary" title="Desprendible de pago (PDF)" aria-label="Desprendible PDF">'
            '<i class="bi bi-file-earmark-pdf"></i></a>'
            '<button type="button" class="btn btn-outline-danger btn-eliminar-nomina solo-admin" data-uuid="{0}" title="Eliminar definitivamente" aria-label="Eliminar nómina">'
            '<i class="bi bi-trash"></i></button>',
            record.uuid,
        )
        if record.anulado:
            return format_html('<div class="btn-group btn-group-sm">{}</div>', botones)
        if record.estado_pago != "PENDIENTE":
            # Aprobada o pagada: tambien se edita (pedido del usuario 2026-12-01; se regeneran sus
            # asientos al guardar) y se puede anular con motivo.
            return format_html(
                '<div class="btn-group btn-group-sm">{0}'
                '<button type="button" class="btn btn-outline-primary btn-editar-nomina solo-admin" data-uuid="{1}" '
                'data-empleado-uuid="{2}" data-empleado-nombre="{3}" title="Editar" aria-label="Editar nómina">'
                '<i class="bi bi-pencil"></i></button>'
                '<button type="button" class="btn btn-outline-warning btn-anular-contabilizada solo-admin" '
                'data-uuid="{1}" title="Anular con motivo y eliminar su asiento" '
                'aria-label="Anular nómina contabilizada"><i class="bi bi-slash-circle"></i></button></div>',
                botones,
                record.uuid,
                record.empleado.uuid,
                record.empleado.nombre_completo,
            )
        return format_html(
            '<div class="btn-group btn-group-sm">{0}'
            '<button type="button" class="btn btn-outline-primary btn-editar-nomina solo-admin" data-uuid="{1}" '
            'data-empleado-uuid="{2}" data-empleado-nombre="{3}" title="Editar" aria-label="Editar nómina">'
            '<i class="bi bi-pencil"></i></button>'
            '<button type="button" class="btn btn-outline-warning btn-anular-nomina solo-admin" data-uuid="{1}" title="Anular: queda sin efecto pero se conserva" aria-label="Anular nómina">'
            '<i class="bi bi-slash-circle"></i></button></div>',
            botones,
            record.uuid,
            record.empleado.uuid,
            record.empleado.nombre_completo,
        )


class DevengoPeriodoDetailTable(DevengoDetailTable):
    """
    Detail: TODAS las nominas (Devengo) creadas en el periodo seleccionado
    en el master (PLAN_REDISENO_UX_NOMINA: el master de la pestaña "Nominas
    (Devengos)" paso de listar empleados-con-nomina a listar periodos --
    clic en un periodo muestra quien ya tiene nomina calculada ahi).

    Hereda columnas/acciones de DevengoDetailTable sin tocarlas (mismo
    render_acciones, mismas clases .btn-ver-nomina/.btn-editar-nomina/etc.
    que ya consume nomina_list.js) -- solo agrega "Empleado" al frente,
    porque aqui cada fila es de un empleado distinto (en DevengoDetailTable
    el empleado ya esta fijo por ?empleado_uuid= y se muestra en el header).
    """

    empleado = tables.Column(accessor="empleado", verbose_name="Colaborador", orderable=False)
    # DEUDA-31 (AUDITORIA_FLUJO_EMPLEADOS.md): aprobacion/pago INDIVIDUAL
    # por empleado dentro del periodo -- antes solo existia a nivel de
    # PeriodoNomina completo. Columna nueva, exclusiva de esta vista (la
    # del empleado en DevengoDetailTable no la necesita: ahi el usuario ya
    # esta viendo el historico de UN empleado, no gestionando un periodo).
    estado_pago = tables.Column(verbose_name="Avance del pago", orderable=False)

    class Meta(DevengoDetailTable.Meta):
        sequence = (
            "empleado",
            "periodo",
            "dias_laborados",
            "fecha_pago",
            "salario_base",
            "valor_horas_extras",
            "neto_pagar",
            "estado_pago",
            "acciones",
        )
        exclude = ("anulado",)
        empty_text = "Aún no hay pagos de nómina en este período"

    def render_empleado(self, record):
        return format_html(
            '<div class="fw-semibold small lh-sm">{}</div>'
            '<div class="text-muted small lh-sm"><code>{}</code></div>',
            record.empleado.nombre_completo,
            record.empleado.numero_documento,
        )

    def render_estado_pago(self, record):
        return self.render_revision(record)

    def render_acciones(self, record):
        # Reutiliza los botones ya probados de la clase base (Ver/PDF/
        # Eliminar/Editar/Anular) y les agrega, al frente, las 2 acciones
        # individuales de DEUDA-31 -- nunca duplica esos otros botones.
        base = super().render_acciones(record)
        if record.anulado:
            return base
        acciones_pago = ""
        estado = self.revision(record)["estado"]
        if estado in ("BORRADOR", "DEVUELTO"):
            titulo = (
                "Reenviar al Admin ya corregida"
                if estado == "DEVUELTO"
                else ("Enviar a revisión del Admin (Centro de Aprobaciones)")
            )
            acciones_pago = format_html(
                '<button type="button" class="btn btn-outline-secondary btn-enviar-revision-individual" '
                'data-uuid="{}" title="{}" aria-label="{}">'
                '<i class="bi bi-send-check"></i></button>',
                record.uuid,
                titulo,
                titulo,
            )
        elif record.estado_pago == "APROBADO":
            acciones_pago = format_html(
                '<button type="button" class="btn btn-outline-success btn-marcar-pagado-individual" '
                'data-uuid="{}" title="Registrar que ya se pagó" aria-label="Registrar pago">'
                '<i class="bi bi-cash-stack"></i></button>',
                record.uuid,
            )
        if not acciones_pago:
            return base
        return format_html(
            '<div class="btn-group btn-group-sm me-1">{}</div>{}', acciones_pago, base
        )


# ============================================================================
# MASTER-DETAIL: Liquidaciones
# ============================================================================


class LiquidacionDetailTable(tables.Table):
    """Detail: historico de liquidaciones del empleado seleccionado en el master."""

    tipo_liquidacion = tables.Column(verbose_name="Concepto")
    fecha_corte = tables.Column(verbose_name="Fecha de corte")
    base_salarial = tables.Column(verbose_name="Base salarial")
    valor_total = tables.Column(verbose_name="Total")
    estado = tables.Column(verbose_name="Estado")
    acciones = tables.Column(empty_values=(), orderable=False, verbose_name="")

    class Meta:
        model = LiquidacionPrestacion
        fields = ()
        sequence = (
            "tipo_liquidacion",
            "fecha_corte",
            "base_salarial",
            "valor_total",
            "estado",
            "acciones",
        )
        attrs = {"class": "table table-hover align-middle mb-0", "id": "tabla-liquidacion-detail"}
        empty_text = "Este colaborador aún no tiene liquidaciones"
        order_by = "-fecha_corte"

    def render_tipo_liquidacion(self, value, record):
        # `value` llega como la etiqueta de las choices (no el codigo): se busca por el codigo real.
        value = record.tipo_liquidacion
        cls, icon, label = _BADGE_TIPO_LIQUIDACION.get(value, ("", "bi-calculator", value or "—"))
        return format_html(
            '<span class="erp-badge {}"><i class="bi {}"></i>{}</span>',
            cls,
            icon,
            label,
        )

    def render_fecha_corte(self, value):
        if not value:
            return "—"
        return format_html(
            '<span class="font-monospace small">{}</span>', value.strftime("%d %b %y")
        )

    def render_base_salarial(self, value):
        return format_html(
            '<span class="font-monospace small text-muted">${}</span>',
            formatear_numero_cop(value, 0),
        )

    def render_valor_total(self, value):
        return format_html(
            '<span class="erp-money erp-num">${}</span>',
            formatear_numero_cop(value, 0),
        )

    def render_estado(self, value):
        if value == "PAGADO":
            return mark_safe(
                '<span class="erp-badge erp-badge--ok"><i class="bi bi-check2-all"></i>Pagado</span>'
            )
        return mark_safe(
            '<span class="erp-badge erp-badge--pending" title="Calculada, aún no se paga"><i class="bi bi-hourglass-split"></i>Por pagar</span>'
        )

    def render_acciones(self, record):
        return format_html(
            '<div class="btn-group btn-group-sm">'
            '<button class="btn btn-outline-secondary py-0 px-2 btn-ver-liquidacion" data-uuid="{0}" title="Ver liquidación" aria-label="Ver liquidación">'
            '<i class="bi bi-eye"></i></button>'
            '<a class="btn btn-outline-secondary py-0 px-2" href="/api/v1/empleados/liquidaciones-prestaciones/{0}/pdf/" target="_blank" title="Descargar PDF" aria-label="Descargar PDF">'
            '<i class="bi bi-file-earmark-pdf"></i></a>'
            '<button class="btn btn-outline-danger py-0 px-2 btn-eliminar-liquidacion solo-admin" data-uuid="{0}" title="Eliminar" aria-label="Eliminar liquidación">'
            '<i class="bi bi-trash"></i></button>'
            "</div>",
            record.uuid,
        )
