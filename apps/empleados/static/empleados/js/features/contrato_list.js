// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * Contrato List Module — tabla "Contratos" es DataTables 3.x (#tabla-contratos,
 * mismo patron ya validado en Ventas/Bancos/Facturas/Clientes/Proveedores/
 * Compras/Gastos/Empleados -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md),
 * poblada via ajax contra POST /api/v1/empleados/contratos/dt/.
 * ContratoTable/ContratoTableView (django-tables2) retirados.
 * Namespace: window.Sintel.Empleados.ContratoList
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const MOD = '[ContratoList]';
    const TABLA_SELECTOR = '#tabla-contratos';
    const TABLA_URL = '/api/v1/empleados/contratos/dt/';
    const API = () => w.Sintel.Empleados.API;
    let _tablaInicializada = false;

    var BADGE_TIPO = {
        INDEFINIDO: ['erp-badge--ok', 'bi-infinity'],
        FIJO: ['erp-badge--info', 'bi-hourglass-split'],
        OBRA: ['erp-badge--pending', 'bi-briefcase'],
        PRESTACION: ['', 'bi-person-check'],
    };
    var BADGE_ESTADO = {
        ACTIVO: ['erp-badge--ok', 'bi-check-circle-fill'],
        INACTIVO: ['erp-badge--pending', 'bi-pause-circle'],
        HISTORICO: ['', 'bi-clock-history'],
        CANCELADO: ['erp-badge--danger', 'bi-x-octagon-fill'],
    };

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function iniciales(nombre) {
        var partes = String(nombre || '?').trim().split(/\s+/);
        return ((partes[0] || '?')[0] + (partes.length > 1 ? partes[1][0] : '')).toUpperCase();
    }

    function fmtFecha(iso) {
        var f = new Date(iso + 'T00:00:00');
        return isNaN(f.getTime()) ? escapeHtml(iso) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
    }

    function renderEmpleado(data, type, row) {
        if (!row.empleado) return '<span class="text-muted">—</span>';
        var nombre = row.empleado_nombre || '';
        return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#2563eb" aria-hidden="true">' + escapeHtml(iniciales(nombre)) + '</span>' +
            '<div class="erp-party__name">' + escapeHtml(nombre) + '</div></div>';
    }

    function renderTipo(data, type, row) {
        var cfg = BADGE_TIPO[row.tipo] || ['', 'bi-file-text'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(row.tipo_display || row.tipo) + '</span>';
    }

    function renderInicio(value) {
        return value ? '<span class="erp-date__main">' + fmtFecha(value) + '</span>' : '<span class="text-muted">—</span>';
    }

    function renderFechaFin(data, type, row) {
        if (row.tipo === 'INDEFINIDO' || !row.fecha_fin) {
            return '<span class="text-muted small">Sin fecha de fin</span>';
        }
        var hoy = new Date(); hoy.setHours(0, 0, 0, 0);
        var vencido = new Date(row.fecha_fin + 'T00:00:00') < hoy && row.estado === 'ACTIVO';
        return vencido
            ? '<span class="text-danger fw-semibold" title="La fecha de fin ya pasó"><i class="bi bi-exclamation-triangle-fill me-1"></i>' + fmtFecha(row.fecha_fin) + '</span>'
            : '<span>' + fmtFecha(row.fecha_fin) + '</span>';
    }

    function renderSalario(value) {
        if (!value) return '<span class="text-muted">—</span>';
        var formatted = (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(value) : ('$' + Number(value).toLocaleString('es-CO'));
        return '<span class="erp-money erp-num">' + formatted + '</span>';
    }

    function renderEstado(data, type, row) {
        var cfg = BADGE_ESTADO[row.estado] || ['', 'bi-question-circle'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(row.estado_display || row.estado) + '</span>';
    }

    function renderAcciones(data, type, row) {
        var botones = '<button type="button" class="btn btn-outline-secondary btn-ver-contrato" data-uuid="' +
            escapeHtml(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>';
        if (row.estado === 'ACTIVO') {
            botones += '<button type="button" class="btn btn-outline-secondary btn-editar-contrato solo-admin" data-uuid="' +
                escapeHtml(row.uuid) + '" title="Editar" aria-label="Editar contrato"><i class="bi bi-pencil"></i></button>' +
                '<button type="button" class="btn btn-outline-danger btn-cancelar-contrato" data-uuid="' +
                escapeHtml(row.uuid) + '" title="Cancelar contrato" aria-label="Cancelar contrato"><i class="bi bi-x-circle"></i></button>';
        }
        if (esAdmin()) {
            botones += '<button type="button" class="btn btn-outline-danger btn-eliminar-contrato solo-admin" data-uuid="' +
                escapeHtml(row.uuid) + '" title="Eliminar con sus nóminas y liquidaciones" aria-label="Eliminar contrato"><i class="bi bi-trash"></i></button>';
        }
        return '<div class="btn-group btn-group-sm">' + botones + '</div>';
    }

    var COLUMNS = [
        { data: null, title: 'Colaborador', render: renderEmpleado },
        { data: null, title: 'Tipo', render: renderTipo },
        { data: 'fecha_inicio', title: 'Inicio', render: function (v) { return renderInicio(v); } },
        { data: null, title: 'Fin', orderable: false, render: renderFechaFin },
        { data: 'salario_mensual', title: 'Salario mensual', className: 'text-end', render: function (v) { return renderSalario(v); } },
        { data: null, title: 'Estado', render: renderEstado },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
    ];

    function initTabla() {
        if (_tablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, TABLA_URL, COLUMNS, {
            pageLength: 20,
            order: [[2, 'desc']],
            emptyTable: '<div class="erp-empty"><i class="bi bi-file-text"></i>' +
                '<strong>Aún no hay contratos</strong>' +
                'Crea el primero con «Nuevo contrato».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos contratos con esa búsqueda</strong>' +
                'Prueba con otro nombre.</div>',
        });
        _tablaInicializada = true;
    }

    /**
     * empleados.module.js invoca init() al activarse el sub-tab "Contratos"
     * -- initTabla() es idempotente (guard _tablaInicializada), seguro
     * llamarla tambien aqui (cubre el caso de que el tab estuviera oculto
     * -- display:none -- cuando setup() corrio la primera vez).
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

    // ── Cancelar Contrato ──────────────────────────────────────────────────────

    async function cancelarContrato(uuid) {
        if (!uuid) return;
        if (!(await w.UIManager?.confirm('Confirmar cancelacion del contrato. Esta accion no se puede deshacer.'))) return;

        const api = API();
        if (!api) return;

        try {
            const resp = await w.Sintel.Empleados.request(api.contratos.cancelar(uuid), {
                method: 'POST',
            });

            if (resp && resp.ok) {
                w.UIManager?.notifySuccess('Contrato cancelado correctamente');
                reload();
                w.Sintel.Empleados.EmpleadoList?.reload();
            } else {
                const msg = resp?.data?.error || resp?.data?.detail || 'Error al cancelar contrato';
                w.UIManager?.notifyError(msg);
            }
        } catch (err) {
            console.error(`${MOD} Error cancelando contrato:`, err);
            w.UIManager?.notifyError('Error de conexion al cancelar contrato');
        }
    }

    function esAdmin() {
        var raiz = d.getElementById('ui-empleados-list');
        return !!raiz && raiz.dataset.rol === 'ADMIN';
    }

    // Borra el contrato con sus nóminas, liquidaciones y asientos (con vista previa).
    async function eliminarContrato(uuid) {
        const api = API();
        if (!uuid || !api) return;
        if (await w.Sintel.Core.Eliminacion.confirmar(api.contratos.detail(uuid), 'el contrato')) {
            reload();
            w.Sintel.Empleados.EmpleadoList?.reload();
        }
    }

    // ── Acciones de fila (delegado sobre document.body -- la tabla se recrea
    // via ajax.reload(), nunca via innerHTML swap de un contenedor) ─────────

    function attachTableListeners() {
        d.body.addEventListener('click', (ev) => {
            if (!ev.target.closest(TABLA_SELECTOR)) return;
            const btnVer = ev.target.closest('.btn-ver-contrato');
            const btnEditar = ev.target.closest('.btn-editar-contrato');
            const btnCancelar = ev.target.closest('.btn-cancelar-contrato');
            const btnEliminar = ev.target.closest('.btn-eliminar-contrato');

            if (btnEliminar) {
                ev.preventDefault();
                eliminarContrato(btnEliminar.dataset.uuid);
                return;
            }

            if (btnVer) {
                ev.preventDefault();
                const uuid = btnVer.dataset.uuid;
                if (uuid && w.Sintel.Empleados.ContratoEditor) {
                    w.Sintel.Empleados.ContratoEditor.openDetail(uuid);
                }
                return;
            }

            if (btnEditar) {
                ev.preventDefault();
                const uuid = btnEditar.dataset.uuid;
                if (uuid && w.Sintel.Empleados.ContratoEditor) {
                    w.Sintel.Empleados.ContratoEditor.open(null, uuid);
                }
                return;
            }

            if (btnCancelar) {
                ev.preventDefault();
                const uuid = btnCancelar.dataset.uuid;
                if (uuid) cancelarContrato(uuid);
            }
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

    w.Sintel.Empleados.ContratoList = { init, reload, redraw };

})(window, document);
