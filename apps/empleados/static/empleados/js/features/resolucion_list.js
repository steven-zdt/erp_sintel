// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * Resolucion List Module — tabla "Resoluciones DIAN" (nomina electronica) es
 * DataTables 3.x (#tabla-resoluciones-empleados, mismo patron ya validado en
 * Ventas/Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/empleados/resoluciones-dian/dt/.
 * ResolucionDIANTable/ResolucionDIANTableView (django-tables2) retirados.
 * Namespace: window.Sintel.Empleados.ResolucionList
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const MOD = '[ResolucionList]';
    const TABLA_SELECTOR = '#tabla-resoluciones-empleados';
    const TABLA_URL = '/api/v1/empleados/resoluciones-dian/dt/';
    let _tablaInicializada = false;

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function relativo(iso) {
        var hoy = new Date(); hoy.setHours(0, 0, 0, 0);
        var dias = Math.round((new Date(iso + 'T00:00:00') - hoy) / 86400000);
        if (dias === 0) return 'vence hoy';
        if (dias === 1) return 'vence mañana';
        if (dias === -1) return 'venció ayer';
        return dias > 0 ? 'vence en ' + dias + ' días' : 'venció hace ' + (-dias) + ' días';
    }

    function fmtFecha(iso) {
        var f = new Date(iso + 'T00:00:00');
        return isNaN(f.getTime()) ? escapeHtml(iso) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
    }

    function renderNumeroResolucion(value) {
        if (!value) return '<span class="text-muted">—</span>';
        return '<span class="fw-semibold">' + escapeHtml(value) + '</span>';
    }

    function renderPrefijo(value) {
        if (!value) return '<span class="text-muted small">Sin prefijo</span>';
        return '<span class="erp-badge font-monospace">' + escapeHtml(value) + '</span>';
    }

    function renderRango(data, type, row) {
        var desde = Number(row.rango_desde || 0).toLocaleString('es-CO');
        var hasta = Number(row.rango_hasta || 0).toLocaleString('es-CO');
        return '<span class="small erp-num">' + desde + ' a ' + hasta + '</span>';
    }

    // Cuanto del rango autorizado ya se uso: avisa cuando se esta acabando.
    function renderConsecutivo(data, type, row) {
        var desde = Number(row.rango_desde || 0);
        var hasta = Number(row.rango_hasta || 0);
        var actual = Number(row.consecutivo || 0);
        var total = Math.max(0, hasta - desde + 1);
        var usados = Math.max(0, Math.min(total, actual - desde));
        var pct = total > 0 ? Math.round((usados / total) * 100) : 0;
        var color = pct >= 90 ? 'var(--erp-danger)' : pct >= 70 ? '#d97706' : 'var(--erp-ok)';
        return '<div style="min-width:150px;line-height:1.2;">' +
            '<div class="small"><span class="fw-semibold erp-num">' + actual.toLocaleString('es-CO') + '</span> <span class="text-muted">· ' + pct + '% usado</span></div>' +
            '<div class="progress mt-1" style="height:6px;border-radius:3px;" role="progressbar" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100" aria-label="Numeración usada">' +
            '<div class="progress-bar" style="width:' + pct + '%;background:' + color + ';"></div></div></div>';
    }

    function renderVigencia(data, type, row) {
        var vencida = row.fecha_fin && new Date(row.fecha_fin + 'T00:00:00') < new Date(new Date().setHours(0, 0, 0, 0));
        return '<div class="erp-date lh-sm"><div class="erp-date__main">' + fmtFecha(row.fecha_inicio) + ' → ' + fmtFecha(row.fecha_fin) + '</div>' +
            '<div class="erp-date__rel' + (vencida ? ' text-danger' : '') + '">' + (row.fecha_fin ? relativo(row.fecha_fin) : '') + '</div></div>';
    }

    function renderVigente(value, type, row) {
        var vencida = row && row.fecha_fin && new Date(row.fecha_fin + 'T00:00:00') < new Date(new Date().setHours(0, 0, 0, 0));
        if (value && !vencida) return '<span class="erp-badge erp-badge--ok" title="Es la que se usa para numerar"><i class="bi bi-check-circle-fill"></i>Vigente</span>';
        if (vencida) return '<span class="erp-badge erp-badge--danger" title="Su plazo terminó: pide una nueva a la DIAN"><i class="bi bi-calendar-x"></i>Vencida</span>';
        return '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactiva</span>';
    }

    function renderAcciones(data, type, row) {
        return '<button type="button" class="btn btn-outline-primary btn-sm btn-editar-resolucion me-1 solo-admin" ' +
            'data-uuid="' + escapeHtml(row.uuid) + '" title="Editar" aria-label="Editar resolución"><i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn btn-outline-danger btn-sm btn-eliminar-resolucion solo-admin" ' +
            'data-uuid="' + escapeHtml(row.uuid) + '" title="Eliminar" aria-label="Eliminar resolución"><i class="bi bi-trash"></i></button>';
    }

    // Rediseño 2026-10-29: aviso calculado en el servidor (ResolucionDIANSerializer.alerta).
    function renderAlerta(data, type, row) {
        var a = row.alerta || {};
        var cfg = { danger: ['erp-badge--danger', 'bi-exclamation-octagon-fill'], warning: ['erp-badge--pending', 'bi-exclamation-triangle-fill'], ok: ['erp-badge--ok', 'bi-check-circle'] }[a.nivel] || ['', 'bi-info-circle'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(a.mensaje || '—') + '</span>';
    }

    var COLUMNS = [
        { data: 'numero_resolucion', title: 'Resolución', render: function (v) { return renderNumeroResolucion(v); } },
        { data: 'prefijo', title: 'Prefijo', render: function (v) { return renderPrefijo(v); } },
        { data: null, title: 'Rango', orderable: false, render: renderRango },
        { data: null, title: 'Por cuál número va', render: renderConsecutivo },
        { data: null, title: 'Vigencia', orderable: false, render: renderVigencia },
        { data: 'vigente', title: 'Estado', render: renderVigente },
        { data: null, title: 'Aviso', orderable: false, searchable: false, render: renderAlerta },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
    ];

    function initTabla() {
        if (_tablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, TABLA_URL, COLUMNS, {
            pageLength: 20,
            order: [[5, 'desc']],
            emptyTable: '<div class="erp-empty"><i class="bi bi-file-earmark-lock2"></i>' +
                '<strong>Aún no tienes resoluciones</strong>' +
                'Registra la que te dio la DIAN para numerar tus documentos de nómina.</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos resoluciones con ese filtro</strong>' +
                'Prueba otra búsqueda.</div>',
        });
        _tablaInicializada = true;
    }

    /**
     * empleados.module.js invoca init() al activarse el sub-tab "Resoluciones
     * DIAN" -- initTabla() es idempotente (guard _tablaInicializada), seguro
     * llamarla tambien aqui (cubre el caso de que el tab estuviera oculto
     * cuando setup() corrio la primera vez).
     */
    function init() {
        initTabla();
    }

    function redraw() {}

    function reload() {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
        }
    }

    async function _eliminar(uuid) {
        try {
            // T-9: delega a la SSoT de endpoints (empleados.api.js).
            const res = await w.Sintel.Core.Http.request('DELETE', w.Sintel.Empleados.API.resoluciones.detail(uuid));
            if (res.ok) {
                w.UIManager?.notifySuccess('Resolución eliminada correctamente');
                reload();
            } else {
                const msg = res.data?.detail || 'Error al eliminar la resolución';
                w.UIManager?.notifyError(msg);
            }
        } catch (err) {
            console.error(`${MOD} Error al eliminar:`, err);
            w.UIManager?.notifyError('Error de conexión al eliminar la resolución');
        }
    }

    function attachTableListeners() {
        d.body.addEventListener('click', async (ev) => {
            if (!ev.target.closest(TABLA_SELECTOR)) return;
            const editar = ev.target.closest('.btn-editar-resolucion');
            if (editar) {
                ev.preventDefault();
                w.Sintel.Empleados.ResolucionEditor?.open(editar.dataset.uuid);
                return;
            }
            const btn = ev.target.closest('.btn-eliminar-resolucion');
            if (!btn) return;
            ev.preventDefault();
            const uuid = btn.dataset.uuid;
            if (!uuid) return;
            if (!(await w.UIManager?.confirm('¿Eliminar esta resolución DIAN? Esta acción no se puede deshacer.'))) return;
            _eliminar(uuid);
        });
    }

    function setup() {
        initTabla();
        attachTableListeners();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', setup);
    } else {
        setup();
    }

    w.Sintel.Empleados.ResolucionList = { init, reload, redraw };

})(window, document);
