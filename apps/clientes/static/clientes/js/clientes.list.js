// @ts-nocheck
/**
 * Clientes List Module
 *
 * La grilla "clientes" es DataTables 3.x (#tabla-clientes, mismo patron ya
 * validado en Ventas/Bancos/Facturas -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/clientes/dt/. ClienteTable/ClienteTableView
 * (django-tables2) retirados; los KPIs siguen server-rendered via HTMX
 * (kpis_clientes.html).
 *
 * La grilla "contactos" y el historial de facturas (dentro del offcanvas de
 * detalle) siguen con Tabulator por ahora -- unidades separadas, fuera de
 * alcance de esta migracion.
 *
 * Namespace: window.AppCliente / window.ClientesListModule
 */

(function(w, d) {
    'use strict';

    w.AppCliente = w.AppCliente || {};

    // ── DOM SSoT ────────────────────────────────────────────────────────────
    const DOM = {
        containerClientes:  '#offcanvas-container-clientes',
        containerContactos: '#offcanvas-container-contactos',
        gridContactos:      '#grid-contactos',
        searchContacto:     '#search-contacto',
        offcanvasCliente:   'offcanvas-cliente',
        offcanvasContacto:  'offcanvas-contacto-cliente',
        dataSpinner: (t) => `[data-spinner="${t}"]`,
        dataGrid:    (t) => `[data-grid="${t}"]`,
        dataEmpty:   (t) => `[data-empty-state="${t}"]`,
    };

    // ── State ────────────────────────────────────────────────────────────────
    const state = {
        contactosLoaded: false,
        contactosLoading: false,
        contactosTable: null,
        contactosCount: 0,
    };

    const log = {
        info:  (m, d2) => console.log(`[Clientes.List] ${m}`, d2 || ''),
        warn:  (m, d2) => console.warn(`[Clientes.List] ${m}`, d2 || ''),
        error: (m, d2) => console.error(`[Clientes.List] ${m}`, d2 || ''),
    };

    // Funcion global de refresco: recarga la tabla DataTables + dispara el
    // evento que el panel HTMX de KPIs escucha via
    // hx-trigger="load, cliente-updated from:body".
    w.refreshClientesTable = function () {
        if (w.Sintel && w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload('#tabla-clientes');
        }
        d.body.dispatchEvent(new CustomEvent('cliente-updated'));
    };

    // ── DataTables (tabla "Clientes") ───────────────────────────────────────

    var CLIENTES_SELECTOR = '#tabla-clientes';
    var CLIENTES_DT_URL = '/api/v1/clientes/dt/';
    var _clientesTablaInicializada = false;

    var AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];

    function fmtCop(value) {
        var n = parseFloat(value || 0);
        if (isNaN(n)) return '$ 0';
        return '$ ' + n.toLocaleString('es-CO', { maximumFractionDigits: 0 });
    }

    function escapeHtmlCliente(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function iniciales(nombre) {
        var partes = String(nombre || '?').split(/\s+/).filter(function (p) {
            return /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0));
        });
        return ((partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '')).toUpperCase();
    }

    function colorAvatar(nombre) {
        var h = 0;
        String(nombre || '').split('').forEach(function (c) { h = (h * 31 + c.charCodeAt(0)) >>> 0; });
        return AVATAR_COLORES[h % AVATAR_COLORES.length];
    }

    function renderClienteNombre(data, type, row) {
        var nombre = row.razon_social || row.nombre_comercial || '—';
        var doc = row.numero_documento
            ? '<div class="erp-party__meta">' + escapeHtmlCliente(row.tipo_documento_display || '') + ' ' + escapeHtmlCliente(row.numero_documento) + '</div>'
            : '';
        return '<div class="erp-party">' +
            '<span class="erp-avatar" style="--avatar-bg:' + colorAvatar(nombre) + '" aria-hidden="true">' + escapeHtmlCliente(iniciales(nombre)) + '</span>' +
            '<div class="min-w-0"><div class="erp-party__name text-truncate">' + escapeHtmlCliente(nombre) + '</div>' + doc + '</div></div>';
    }

    function renderTipoPersona(value) {
        return value === 'JURIDICA'
            ? '<span class="erp-badge erp-badge--info"><i class="bi bi-building"></i>Empresa</span>'
            : '<span class="erp-badge"><i class="bi bi-person"></i>Persona</span>';
    }

    function renderRegimen(data, type, row) {
        var label = row.regimen_tributario_display || '—';
        var ret = row.es_retenedor
            ? '<div class="mt-1"><span class="erp-badge erp-badge--pending" title="Te descuenta retenciones al pagarte"><i class="bi bi-shield-check"></i>Retenedor</span></div>' : '';
        return '<div class="small">' + escapeHtmlCliente(label) + '</div>' + ret;
    }

    function renderCartera(data, type, row) {
        var c = row.cartera_resumen || { pendiente_count: 0, cobrada_count: 0, total_count: 0 };
        if (!c.total_count) return '<span class="text-muted small" title="Aun no hay facturas a su nombre">Sin facturas</span>';
        if (c.pendiente_count > 0) {
            return '<div class="erp-money erp-num text-start" style="color:var(--erp-danger)">' + fmtCop(c.pendiente_monto) + '</div>' +
                '<div class="erp-party__meta">' + c.pendiente_count + (c.pendiente_count === 1 ? ' factura por cobrar' : ' facturas por cobrar') + '</div>';
        }
        return '<span class="erp-badge erp-badge--ok" title="Todas sus facturas estan cobradas"><i class="bi bi-check-circle-fill"></i>Al día</span>';
    }

    function renderContacto(data, type, row) {
        var parts = [];
        if (row.email) parts.push('<div class="text-truncate small"><i class="bi bi-envelope me-1 text-muted"></i>' + escapeHtmlCliente(row.email) + '</div>');
        if (row.telefono) parts.push('<div class="small"><i class="bi bi-telephone me-1 text-muted"></i>' + escapeHtmlCliente(row.telefono) + '</div>');
        if (row.ciudad) parts.push('<div class="small text-muted"><i class="bi bi-geo-alt me-1"></i>' + escapeHtmlCliente(row.ciudad) + '</div>');
        return parts.length ? '<div class="lh-sm">' + parts.join('') + '</div>' : '<span class="text-muted small" title="Sin datos de contacto">—</span>';
    }

    function renderClienteEstado(value) {
        return value
            ? '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Activo</span>'
            : '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactivo</span>';
    }

    function renderClienteAcciones(data, type, row) {
        return '<div class="btn-group btn-group-sm" role="group">' +
            '<button class="btn btn-outline-secondary" data-action="view" data-uuid="' + escapeHtmlCliente(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
            '<button class="btn btn-outline-secondary" data-action="edit" data-uuid="' + escapeHtmlCliente(row.uuid) + '" title="Editar" aria-label="Editar"><i class="bi bi-pencil"></i></button>' +
            '<button class="btn btn-outline-danger" data-action="delete" data-uuid="' + escapeHtmlCliente(row.uuid) + '" data-activo="' + (row.activo ? 'true' : 'false') + '" data-nombre="' + escapeHtmlCliente(row.razon_social || '') + '" title="Eliminar" aria-label="Eliminar"><i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    var CLIENTES_COLUMNS = [
        { data: 'razon_social', title: 'Cliente', render: renderClienteNombre },
        { data: 'tipo_persona', title: 'Tipo', render: renderTipoPersona },
        { data: null, title: 'Régimen', orderable: false, render: renderRegimen },
        { data: 'cartera_resumen', title: 'Te debe', orderable: false, searchable: false, render: renderCartera },
        { data: null, title: 'Contacto', orderable: false, searchable: false, render: renderContacto },
        { data: 'activo', title: 'Estado', render: renderClienteEstado },
        { data: null, title: '', orderable: false, searchable: false, render: renderClienteAcciones },
    ];

    // ── Filtros combinados: tarjeta (estado/retenedor) + tipo de persona ─────
    // Columna 1 = tipo_persona, 2 = es_retenedor, 5 = activo (ClienteViewSet.dt() -- column_filters).

    var ETIQUETA_FILTRO = { ACTIVO: 'Activos', RETENEDOR: 'Retenedores', INACTIVO: 'Inactivos' };
    var filtroTarjeta = '';
    var filtroTipo = '';

    function aplicarFiltrosClientes() {
        var Factory = w.Sintel.Core.DataTablesFactory;
        Factory.columnSearch(CLIENTES_SELECTOR, 1, filtroTipo);
        Factory.columnSearch(CLIENTES_SELECTOR, 2, filtroTarjeta === 'RETENEDOR' ? 'true' : '');
        Factory.columnSearch(CLIENTES_SELECTOR, 5, filtroTarjeta === 'ACTIVO' ? 'true' : filtroTarjeta === 'INACTIVO' ? 'false' : '');
        pintarFiltrosClientes();
    }

    function pintarFiltrosClientes() {
        d.querySelectorAll('#clientes-kpis-panel [data-filtro-cl]').forEach(function (card) {
            var activa = card.dataset.filtroCl === filtroTarjeta;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        d.querySelectorAll('#filtros-tipo-clientes [data-tipo-cl]').forEach(function (b) {
            b.classList.toggle('active', b.dataset.tipoCl === filtroTipo);
        });
        var chip = d.getElementById('clientes-filtro-chip');
        var hint = d.getElementById('clientes-filtro-hint');
        var texto = d.getElementById('clientes-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !filtroTarjeta);
            hint.classList.toggle('d-none', !!filtroTarjeta);
            if (filtroTarjeta) texto.textContent = 'Mostrando: ' + ETIQUETA_FILTRO[filtroTarjeta];
        }
    }

    function bindFiltrosTipoCliente() {
        var panel = d.getElementById('clientes-kpis-panel');
        if (panel) {
            panel.addEventListener('click', function (ev) {
                var card = ev.target.closest('[data-filtro-cl]');
                if (!card) return;
                // Un segundo clic en la tarjeta activa quita el filtro.
                filtroTarjeta = card.dataset.filtroCl === filtroTarjeta ? '' : card.dataset.filtroCl;
                aplicarFiltrosClientes();
            });
        }
        // Las tarjetas se re-renderizan por HTMX: el estado activo vive aqui y se repinta tras cada swap.
        d.body.addEventListener('htmx:afterSwap', function (ev) {
            if (ev.target && ev.target.id === 'clientes-kpis-panel') pintarFiltrosClientes();
        });
        var quitar = d.getElementById('clientes-filtro-quitar');
        if (quitar) quitar.addEventListener('click', function () { filtroTarjeta = ''; aplicarFiltrosClientes(); });

        var contenedor = d.getElementById('filtros-tipo-clientes');
        if (contenedor) {
            contenedor.addEventListener('click', function (ev) {
                var btn = ev.target.closest('[data-tipo-cl]');
                if (!btn) return;
                filtroTipo = btn.dataset.tipoCl;
                aplicarFiltrosClientes();
            });
        }
    }

    function initClientesTabla() {
        if (_clientesTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(CLIENTES_SELECTOR, CLIENTES_DT_URL, CLIENTES_COLUMNS, {
            pageLength: 20,
            order: [[0, 'asc']],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-people"></i>' +
                '<strong>Aún no tienes clientes</strong>' +
                'Crea el primero con el botón «Nuevo cliente».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos clientes con ese filtro</strong>' +
                'Prueba otra búsqueda o quita el filtro activo.</div>',
        });
        bindFiltrosTipoCliente();
        _clientesTablaInicializada = true;
    }

    function esc(v) {
        return String(v == null ? '' : v).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function iniciales(nombre) {
        var partes = String(nombre || '?').trim().split(/\s+/);
        return ((partes[0] || '?')[0] + (partes.length > 1 ? partes[1][0] : '')).toUpperCase();
    }

    function fmtEstado(cell) {
        const v = cell.getValue();
        return v
            ? '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Activo</span>'
            : '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactivo</span>';
    }

    // ── Table Columns (solo contactos -- clientes es server-rendered) ────────

    const TABLE_COLUMNS = {
        contactos: [
            {
                title: 'Contacto', field: 'nombre_completo', widthGrow: 2,
                formatter: (cell) => {
                    const r = cell.getRow().getData();
                    const principal = r.is_principal
                        ? ' <span class="erp-badge erp-badge--info" title="Contacto principal del cliente"><i class="bi bi-star-fill"></i>Principal</span>' : '';
                    const cargo = r.cargo ? '<div class="erp-party__meta">' + esc(r.cargo) + '</div>' : '';
                    return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#6366f1" aria-hidden="true">' + esc(iniciales(r.nombre_completo)) + '</span>' +
                        '<div class="lh-sm"><div class="erp-party__name">' + esc(r.nombre_completo || '—') + principal + '</div>' + cargo + '</div></div>';
                },
            },
            { title: 'Cliente', field: 'cliente_nombre', widthGrow: 1.5, formatter: (cell) => esc(cell.getValue() || '—') },
            {
                title: 'Cómo contactarlo', field: 'email', widthGrow: 1.5,
                formatter: (cell) => {
                    const r = cell.getRow().getData();
                    const mail = r.email ? '<div class="small"><i class="bi bi-envelope text-muted me-1"></i>' + esc(r.email) + '</div>' : '';
                    const tel = r.telefono ? '<div class="small"><i class="bi bi-telephone text-muted me-1"></i>' + esc(r.telefono) + '</div>' : '';
                    return (mail + tel) || '<span class="text-muted">—</span>';
                },
            },
            {
                title: 'Estado', field: 'activo', width: 110, hozAlign: 'center',
                formatter: fmtEstado,
            },
            {
                title: '', width: 120, hozAlign: 'center', headerSort: false,
                formatter: () => `<div class="btn-group btn-group-sm" role="group">
                    <button class="btn btn-outline-secondary" data-action="view" title="Ver" aria-label="Ver contacto"><i class="bi bi-eye"></i></button>
                    <button class="btn btn-outline-secondary" data-action="edit" title="Editar" aria-label="Editar contacto"><i class="bi bi-pencil"></i></button>
                    <button class="btn btn-outline-danger" data-action="delete" title="Eliminar" aria-label="Eliminar contacto"><i class="bi bi-trash"></i></button>
                </div>`,
                cellClick: (e, cell) => handleCellAction(e, cell, 'contactos'),
            },
        ],
    };

    // ── Table Initialization ─────────────────────────────────────────────────

    async function loadContactosTable() {
        const gridEl = d.querySelector(DOM.gridContactos);

        if (state.contactosLoaded && gridEl && gridEl.children.length > 0) return;

        if (!gridEl || gridEl.children.length === 0) {
            if (state.contactosTable) {
                try { state.contactosTable.destroy(); } catch (_) {}
                state.contactosTable = null;
            }
            state.contactosLoaded = false;
        }

        state.contactosLoading = true;
        updateUIState('contactos');

        try {
            await waitForTabulatorFactory();

            state.contactosTable = w.TabulatorFactory.create(
                DOM.gridContactos,
                '/api/v1/clientes/contactos/',
                TABLE_COLUMNS.contactos,
                { searchInputSelector: DOM.searchContacto }
            );

            if (!state.contactosTable) throw new Error('TabulatorFactory.create returned null');

            state.contactosLoaded = true;

            state.contactosTable.on('dataLoaded', (data) => {
                state.contactosCount = data.length;
                updateUIState('contactos');
            });

            setupRefreshBtnContactos();

        } catch (err) {
            log.error('Error loading contactos table', err);
            state.contactosLoaded = true;
            showError('Error al cargar la tabla de contactos');
        } finally {
            state.contactosLoading = false;
            updateUIState('contactos');
        }
    }

    function reloadTable(type) {
        if (type === 'clientes') w.refreshClientesTable();
        else if (type === 'contactos' && state.contactosTable) state.contactosTable.replaceData();
    }

    // ── Refresh Buttons ──────────────────────────────────────────────────────

    function setupRefreshBtn() {
        const btn = d.getElementById('btn-refresh-clientes');
        if (!btn || btn.dataset.bound) return;
        btn.dataset.bound = 'true';
        btn.addEventListener('click', () => reloadTable('clientes'));
    }
    setupRefreshBtn();

    function setupRefreshBtnContactos() {
        const btn = d.getElementById('btn-refresh-contactos');
        if (!btn || btn.dataset.bound) return;
        btn.dataset.bound = 'true';
        btn.addEventListener('click', () => reloadTable('contactos'));
    }

    // ── TabulatorFactory helper ──────────────────────────────────────────────

    async function waitForTabulatorFactory() {
        if (w.TabulatorFactory) return;
        return new Promise((resolve, reject) => {
            let tries = 0;
            const iv = setInterval(() => {
                tries++;
                if (w.TabulatorFactory) { clearInterval(iv); resolve(); }
                else if (tries > 50)   { clearInterval(iv); reject(new Error('TabulatorFactory timeout')); }
            }, 100);
        });
    }

    // ── Cell Actions (contactos, sigue con Tabulator cellClick) ──────────────

    function handleCellAction(e, cell, type) {
        const btn = e.target.closest('[data-action]');
        if (!btn) return;
        const action = btn.dataset.action;
        const row = cell.getRow().getData();
        if (action === 'view')   viewContacto(row.uuid);
        if (action === 'edit')   editContacto(row.uuid);
        if (action === 'delete') deleteContacto(row.uuid);
    }

    // ── Clientes Actions (DataTables: delegacion sobre document.body) ────────
    // Los botones de #tabla-clientes llevan data-action/data-uuid (ver
    // renderClienteAcciones en clientes.list.js), no dependen de un objeto
    // de fila de Tabulator.

    d.body.addEventListener('click', (e) => {
        const btn = e.target.closest('#tabla-clientes button[data-action]');
        if (!btn) {
            // Toda la fila abre el detalle (los botones siguen ahi para teclado y lectores).
            const fila = e.target.closest('#tabla-clientes tbody tr');
            if (fila && fila.dataset.uuid) viewCliente(fila.dataset.uuid);
            return;
        }
        e.preventDefault();
        e.stopPropagation();
        const action = btn.dataset.action;
        const uuid = btn.dataset.uuid;
        if (!uuid) return;
        if (action === 'edit')   editCliente(uuid);
        if (action === 'view')   viewCliente(uuid);
        if (action === 'delete') deleteCliente(uuid, btn.dataset.activo === 'true', btn.dataset.nombre);
    });

    function editCliente(uuid) {
        htmx.ajax('GET', `/api/v1/clientes/${uuid}/render-offcanvas/editar/`, {
            target: DOM.containerClientes, swap: 'innerHTML'
        });
    }

    function viewCliente(uuid) {
        htmx.ajax('GET', `/api/v1/clientes/${uuid}/render-offcanvas/detalle/`, {
            target: DOM.containerClientes, swap: 'innerHTML'
        });
    }

    async function deleteCliente(uuid, activo, nombre) {
        if (activo === true) {
            showError(`El cliente "${nombre || 'este cliente'}" está activo. Inactívelo antes de eliminarlo.`);
            return;
        }
        if (!(await w.UIManager?.confirm('¿Eliminar este cliente de forma permanente?'))) return;
        // T-9: delega a la SSoT de endpoints (clientes.api.js).
        const res = await w.clientesAPI.delete(uuid);
        if (res.ok || res.status === 204) {
            showSuccess('Cliente eliminado');
            d.dispatchEvent(new CustomEvent('clienteEliminado'));
        } else {
            showError(res.data?.detail || 'No se pudo eliminar el cliente');
        }
    }

    function viewContacto(uuid) {
        htmx.ajax('GET', `/api/v1/clientes/contactos/${uuid}/render-offcanvas/detalle/`, {
            target: DOM.containerContactos, swap: 'innerHTML'
        });
    }

    function editContacto(uuid) {
        htmx.ajax('GET', `/api/v1/clientes/contactos/${uuid}/render-offcanvas/editar/`, {
            target: DOM.containerContactos, swap: 'innerHTML'
        });
    }

    async function deleteContacto(uuid) {
        if (!(await w.UIManager?.confirm('¿Eliminar este contacto?'))) return;
        // T-9: delega a la SSoT de endpoints (clientes.api.js).
        const res = await w.contactosAPI.delete(uuid);
        if (res.ok || res.status === 204) {
            showSuccess('Contacto eliminado');
            d.dispatchEvent(new CustomEvent('contactoEliminado'));
        } else {
            showError('No se pudo eliminar el contacto');
        }
    }

    // ── Historial Facturas (en offcanvas detalle) ────────────────────────────

    let _historialTable = null;
    let _historialUUID = null;

    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    const COP = (v) => (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
        ? w.DOMUtils.formatCurrency(parseFloat(v) || 0, { minimumFractionDigits: 0 })
        : new Intl.NumberFormat('es-CO', {
            style: 'currency', currency: 'COP', minimumFractionDigits: 0
        }).format(parseFloat(v) || 0);

    const HISTORIAL_COLUMNS = [
        {
            title: 'Número', field: 'numero', widthGrow: 1,
            formatter: (cell) => {
                const v = cell.getValue() || '—';
                return `<span class="fw-semibold small">${v}</span>`;
            }
        },
        {
            title: 'Fecha', field: 'fecha_emision', width: 95,
            formatter: (cell) => {
                const v = cell.getValue();
                return v ? `<span class="small">${v.substring(0,10)}</span>` : '—';
            }
        },
        {
            title: 'Estado', field: 'estado', width: 95, hozAlign: 'center',
            formatter: (cell) => {
                const v = cell.getValue();
                const cls = {
                    'ACEPTADA': 'bg-success', 'PENDIENTE': 'bg-warning text-dark',
                    'ANULADA': 'bg-danger',   'RECHAZADA': 'bg-danger',
                    'BORRADOR': 'bg-secondary',
                }[v] || 'bg-light text-muted';
                return `<span class="badge ${cls}">${v || '—'}</span>`;
            }
        },
        {
            title: 'Total', field: 'total', widthGrow: 1, hozAlign: 'right',
            formatter: (cell) => `<span class="small fw-semibold">${COP(cell.getValue())}</span>`
        },
    ];

    function initHistorialFacturas(offcanvasEl) {
        const uuid = offcanvasEl?.dataset?.clienteUuid;
        if (!uuid) return;
        _historialUUID = uuid;

        // Wire tab shown event (one time per offcanvas instance)
        const tabBtn = d.getElementById('tab-facturas-btn');
        if (tabBtn && !tabBtn.dataset.historialBound) {
            tabBtn.dataset.historialBound = 'true';
            tabBtn.addEventListener('shown.bs.tab', () => _cargarHistorial(uuid));
        }

        // Wire estado filter chips
        const filtros = d.getElementById('historial-filtros-estado');
        if (filtros && !filtros.dataset.bound) {
            filtros.dataset.bound = 'true';
            filtros.addEventListener('click', (e) => {
                const btn = e.target.closest('[data-historial-estado]');
                if (!btn || !_historialTable) return;
                filtros.querySelectorAll('[data-historial-estado]').forEach(b => b.classList.remove('active'));
                btn.classList.add('active');
                const estado = btn.dataset.historialEstado;
                _historialTable.clearFilter();
                if (estado) _historialTable.setFilter('estado', '=', estado);
            });
        }
    }

    async function _cargarHistorial(uuid) {
        if (!uuid) return;

        // Destroy previous instance if UUID changed
        if (_historialTable) {
            try { _historialTable.destroy(); } catch (_) {}
            _historialTable = null;
        }

        const spinner = d.getElementById('historial-facturas-spinner');
        const empty   = d.getElementById('historial-facturas-empty');
        const grid    = d.getElementById('historial-facturas-grid');
        if (!grid) return;

        if (spinner) spinner.style.display = 'block';
        if (empty)   empty.style.display   = 'none';

        try {
            await waitForTabulatorFactory();

            _historialTable = w.TabulatorFactory.create(
                '#historial-facturas-grid',
                `/api/v1/facturas/?cliente_uuid=${uuid}&naturaleza=VENTA`,
                HISTORIAL_COLUMNS,
                { ajaxSorting: true }
            );

            if (!_historialTable) throw new Error('Tabulator null');

            _historialTable.on('dataLoaded', (data) => {
                if (spinner) spinner.style.display = 'none';
                if (empty)   empty.style.display   = data.length === 0 ? 'block' : 'none';
                _actualizarKPIsHistorial(data);
            });

        } catch (err) {
            log.error('Error cargando historial facturas', err);
            if (spinner) spinner.style.display = 'none';
        }
    }

    function _actualizarKPIsHistorial(rows) {
        const set = (id, v) => { const el = d.getElementById(id); if (el) el.textContent = v; };
        const total    = rows.length;
        const monto    = rows.reduce((s, r) => s + (parseFloat(r.total) || 0), 0);
        const pendiente = rows
            .filter(r => r.estado === 'PENDIENTE' || r.estado === 'ENVIADA')
            .reduce((s, r) => s + (parseFloat(r.total) || 0), 0);
        set('hkpi-total',    total);
        set('hkpi-monto',    COP(monto));
        set('hkpi-pendiente', COP(pendiente));
    }

    // ── UI State ─────────────────────────────────────────────────────────────

    function updateUIState(type) {
        const loading = state.contactosLoading;
        const loaded  = state.contactosLoaded;
        const count   = state.contactosCount;

        const spinner = d.querySelector(DOM.dataSpinner(type));
        if (spinner) spinner.style.display = (!loaded && loading) ? 'block' : 'none';

        const grid = d.querySelector(DOM.dataGrid(type));
        if (grid) grid.style.display = loaded ? 'block' : 'none';

        const empty = d.querySelector(DOM.dataEmpty(type));
        if (empty) empty.style.display = (!loading && loaded && count === 0) ? 'block' : 'none';
    }

    // ── Event Listeners ──────────────────────────────────────────────────────

    // Search debounce — contactos (busqueda de clientes va via hx-trigger
    // directo en el input, ver clientes_list.html)
    d.addEventListener('keyup', (e) => {
        if (e.target.matches(DOM.searchContacto)) {
            clearTimeout(e.target._t);
            e.target._t = setTimeout(() => reloadTable('contactos'), 300);
        }
    });

    // Sub-tab shown: load contactos lazily
    d.addEventListener('shown.bs.tab', (e) => {
        if (e.target?.dataset?.bsTarget === '#tab-pane-contactos') loadContactosTable();
    });

    // HTMX afterSettle → show offcanvas + init historial
    d.body.addEventListener('htmx:afterSettle', (e) => {
        const tid = e.detail?.target?.id;
        if (tid === 'offcanvas-container-clientes') {
            requestAnimationFrame(() => {
                const el = d.getElementById(DOM.offcanvasCliente);
                if (el && w.UIManager?.handleOffcanvas) {
                    w.UIManager.handleOffcanvas(el, 'show');
                    initHistorialFacturas(el);
                }
            });
        } else if (tid === 'offcanvas-container-contactos') {
            requestAnimationFrame(() => {
                const el = d.getElementById(DOM.offcanvasContacto);
                if (el && w.UIManager?.handleOffcanvas) w.UIManager.handleOffcanvas(el, 'show');
            });
        }
    });

    // CRUD completion → reload (KPIs se recalculan server-side con la tabla)
    d.addEventListener('clienteGuardado',  () => w.refreshClientesTable());
    d.addEventListener('clienteEliminado', () => w.refreshClientesTable());
    d.addEventListener('contactoGuardado',  () => reloadTable('contactos'));
    d.addEventListener('contactoEliminado', () => reloadTable('contactos'));

    // ── Notifications ────────────────────────────────────────────────────────

    function showSuccess(msg) {
        if (w.UIManager) w.UIManager.success(msg);
    }

    function showError(msg) {
        if (w.UIManager?.handleError) w.UIManager.handleError({ status: 400, data: { detail: msg } }, 'Clientes');
        else log.error(msg);
    }

    // ── Export ───────────────────────────────────────────────────────────────

    log.info('Module loaded');

    w.ClientesListModule = { state, loadContactosTable, reloadTable };
    w.AppCliente.main = w.ClientesListModule;

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', initClientesTabla);
    } else {
        initClientesTabla();
    }

})(window, document);
