// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * Periodo List Module — tabla "Periodos de Nomina" es DataTables 3.x
 * (#tabla-periodos-nomina, mismo patron ya validado en Ventas/Bancos/
 * Facturas/Clientes/Proveedores/Compras/Gastos/Empleados -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/empleados/periodos-nomina/dt/.
 * PeriodoNominaTable/PeriodoNominaTableView (django-tables2) retirados.
 * Namespace: window.Sintel.Empleados.PeriodoList
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const TABLA_SELECTOR = '#tabla-periodos-nomina';
    const TABLA_URL = '/api/v1/empleados/periodos-nomina/dt/';
    let _tablaInicializada = false;

    // Lo que sigue en el ciclo del periodo: abierto -> preliquidado -> en revision -> aprobado -> pagado -> cerrado.
    var BADGE_ESTADO = {
        ABIERTO: ['erp-badge--info', 'bi-unlock'],
        PRELIQUIDADO: ['erp-badge--info', 'bi-calculator'],
        EN_REVISION: ['erp-badge--pending', 'bi-eye'],
        APROBADO: ['erp-badge--info', 'bi-hand-thumbs-up'],
        PAGADO: ['erp-badge--ok', 'bi-cash-coin'],
        CERRADO: ['', 'bi-lock'],
        ANULADO: ['erp-badge--danger', 'bi-x-octagon'],
        BLOQUEADO: ['erp-badge--danger', 'bi-slash-circle'],
    };

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function fmtFecha(iso) {
        if (!iso) return '—';
        var f = new Date(iso + 'T00:00:00');
        return isNaN(f.getTime()) ? escapeHtml(iso) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
    }

    function renderPeriodo(value) {
        return '<span class="fw-semibold">' + escapeHtml(value) + '</span>';
    }

    function renderVigencia(data, type, row) {
        return '<span class="small">' + fmtFecha(row.fecha_inicio) + ' → ' + fmtFecha(row.fecha_fin) + '</span>';
    }

    function renderFechaPago(value) {
        return value ? '<span class="erp-date__main">' + fmtFecha(value) + '</span>' : '<span class="text-muted small">Sin fecha</span>';
    }

    function renderEmpleadosCount(value) {
        var n = value || 0;
        return '<span class="small"><i class="bi bi-people text-muted me-1"></i>' + n + '</span>';
    }

    // PLAN_REDISENO_UX_NOMINA (F3): el listado trae pendientes_count anotado
    // (PeriodoNominaSelector.get_list()) para saber a quien le falta liquidar
    // sin abrir cada periodo.
    function renderPendientesCount(value) {
        var n = value || 0;
        return n > 0
            ? '<span class="erp-badge erp-badge--pending" title="Colaboradores sin liquidar en este período"><i class="bi bi-hourglass-split"></i>' + n + ' por liquidar</span>'
            : '<span class="erp-badge erp-badge--ok"><i class="bi bi-check2-all"></i>Todo liquidado</span>';
    }

    function renderTotalNeto(value) {
        var monto = value || 0;
        return '<span class="erp-money erp-num">$' + Number(monto).toLocaleString('es-CO', { maximumFractionDigits: 0 }) + '</span>';
    }

    function renderEstado(data, type, row) {
        var cfg = BADGE_ESTADO[row.estado] || ['', 'bi-question-circle'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(row.estado_display || row.estado) + '</span>';
    }

    function esAdmin() {
        var raiz = d.getElementById('ui-empleados-list');
        return !!raiz && raiz.dataset.rol === 'ADMIN';
    }

    function renderAcciones(data, type, row) {
        var gestionar = '<button type="button" class="btn btn-primary btn-sm btn-gestionar-periodo text-nowrap" ' +
            'data-uuid="' + escapeHtml(row.uuid) + '" title="Abrir el período para liquidar, aprobar y pagar"><i class="bi bi-arrow-right-circle me-1"></i>Gestionar</button>';
        // Un período inactivo (anulado) lo borra el Admin; los demás se anulan primero.
        if (row.estado !== 'ANULADO' || !esAdmin()) return gestionar;
        return '<button type="button" class="btn btn-outline-danger btn-sm btn-eliminar-periodo me-1 solo-admin" ' +
            'data-uuid="' + escapeHtml(row.uuid) + '" data-mes="' + escapeHtml(row.periodo_mes || '') + '" ' +
            'title="Borrar este período inactivo y sus nóminas anuladas" aria-label="Borrar período inactivo"><i class="bi bi-trash"></i></button>' + gestionar;
    }

    async function eliminarPeriodo(uuid, mes) {
        if (!(await w.UIManager?.confirm('¿Borrar el período ' + mes + '? Está anulado; se borrarán también sus nóminas anuladas. Esta acción no se puede deshacer.'))) return;
        try {
            var res = await w.Sintel.Core.Http.request('DELETE', w.Sintel.Empleados.API.periodos.detail(uuid));
            if (res.ok) {
                w.UIManager?.notifySuccess('Período borrado');
                reload();
                return;
            }
            var detalle = res.data && (res.data.detail || res.data.error || res.data);
            var msg = detalle && typeof detalle === 'object' ? Object.values(detalle).flat().join(' ') : String(detalle || 'No se pudo borrar el período');
            w.UIManager?.notifyError(msg);
        } catch (err) {
            console.error('[PeriodoList] Error borrando período:', err);
            w.UIManager?.notifyError('Error de conexión al borrar el período');
        }
    }

    var COLUMNS = [
        { data: 'periodo_mes', title: 'Período', render: function (v, type, row) { return renderPeriodo((row && row.nombre) || v); } },
        { data: null, title: 'Del…al', orderable: false, render: renderVigencia },
        { data: 'fecha_pago', title: 'Se paga', render: function (v) { return renderFechaPago(v); } },
        { data: 'empleados_count', title: 'Colaboradores', orderable: false, render: function (v) { return renderEmpleadosCount(v); } },
        { data: 'pendientes_count', title: 'Por liquidar', orderable: false, render: function (v) { return renderPendientesCount(v); } },
        { data: 'total_neto_periodo', title: 'Total neto', className: 'text-end', orderable: false, render: function (v) { return renderTotalNeto(v); } },
        { data: null, title: 'Estado', render: renderEstado },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-end', render: renderAcciones },
    ];

    function initTabla() {
        if (_tablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, TABLA_URL, COLUMNS, {
            pageLength: 20,
            order: [[0, 'desc']],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid || ''; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-calendar-week"></i>' +
                '<strong>Aún no hay períodos de pago</strong>' +
                'Crea el primero con «Nuevo período» para empezar a liquidar la nómina.</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos períodos con ese filtro</strong>' +
                'Prueba otro estado.</div>',
        });
        _tablaInicializada = true;
    }

    /**
     * empleados.module.js invoca init() al activarse el sub-tab "Periodos de
     * Nomina" -- initTabla() es idempotente (guard _tablaInicializada),
     * seguro llamarla tambien aqui (cubre el caso de que el tab estuviera
     * oculto cuando setup() corrio la primera vez).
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

    function attachTableListeners() {
        d.body.addEventListener('click', (ev) => {
            if (!ev.target.closest(TABLA_SELECTOR)) return;
            // Toda la fila abre el período (el botón sigue ahi para teclado y lectores).
            const fila = ev.target.closest('tbody tr');
            if (fila && fila.dataset.uuid && !ev.target.closest('button, a')) {
                fila.querySelector('.btn-gestionar-periodo')?.click();
                return;
            }
            const borrar = ev.target.closest('.btn-eliminar-periodo');
            if (borrar) {
                ev.preventDefault();
                eliminarPeriodo(borrar.dataset.uuid, borrar.dataset.mes);
                return;
            }
            const btn = ev.target.closest('.btn-gestionar-periodo');
            if (!btn) return;
            ev.preventDefault();
            const uuid = btn.dataset.uuid;
            if (!uuid) return;
            w.Sintel.Empleados.PeriodoDetail?.open(uuid);
        });
    }

    function attachToolbarListeners() {
        const btnNuevo = d.getElementById('btn-nuevo-periodo');
        if (btnNuevo && !btnNuevo.dataset.bound) {
            btnNuevo.dataset.bound = '1';
            btnNuevo.addEventListener('click', () => {
                w.Sintel.Empleados.PeriodoEditor?.open();
            });
        }

        const selectEstado = d.getElementById('empleados-filtro-estado-periodo');
        if (selectEstado && !selectEstado.dataset.bound) {
            selectEstado.dataset.bound = '1';
            selectEstado.addEventListener('change', () => {
                if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                    // indice 6 = Estado (desplazado por la columna Pendientes nueva)
                    w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 6, selectEstado.value);
                }
            });
        }
    }

    function _init() {
        initTabla();
        attachTableListeners();
        attachToolbarListeners();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', _init);
    } else {
        _init();
    }

    w.Sintel.Empleados.PeriodoList = { init, reload, redraw };

})(window, document);
