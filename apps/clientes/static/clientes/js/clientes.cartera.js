/**
 * Feature: Cartera (Cuentas por Cobrar) v4.0 -- PLAN_SSOT_PAGOS_FACTURACION.md, Fase 3b.
 * Cartera es la unica que registra pagos de ventas (clientes.cartera.pagos.js: registrar, historial, reverso).
 * ⚠️ Feature-Sliced Architecture · Vanilla JS · API-First (DRF REST API)
 */
(function(w, d) {
    'use strict';

    w.AppCliente = w.AppCliente || {};

    const DOM = {
        grid: '#grid-cartera',
        search: '#search-cartera',
        btnRefresh: '#btn-refresh-cartera',
        kpiSummary: '#cartera-kpi-summary',
        kpiPendienteMonto: '#cartera-pendiente-monto',
        kpiPendienteCount: '#cartera-pendiente-count',
        kpiPagadoMonto: '#cartera-pagado-monto',
        kpiSinPagoCount: '#cartera-sin-pago-count',
        kpiParcialCount: '#cartera-parcial-count',
        kpiVencidasCount: '#cartera-vencidas-count',
        filtrosEstado: '#filtros-estado-cartera'
    };

    const state = {
        loaded: false,
        loading: false,
        table: null,
        count: 0,
        filtroEstado: ''
    };

    const log = {
        info: (m, d2) => console.log(`[Clientes.Cartera] ${m}`, d2 || ''),
        error: (m, d2) => console.error(`[Clientes.Cartera] ${m}`, d2 || '')
    };

    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    const COP = (v) => (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
        ? w.DOMUtils.formatCurrency(parseFloat(v) || 0, { minimumFractionDigits: 0 })
        : new Intl.NumberFormat('es-CO', {
            style: 'currency', currency: 'COP', minimumFractionDigits: 0
        }).format(parseFloat(v) || 0);

    // ── KPIs ─────────────────────────────────────────────────────────────────
    // Las tarjetas se pintan aqui (el endpoint ya entrega los numeros); las que llevan
    // data-filtro-cartera filtran la lista, igual que en el resto de modulos.

    const ETIQUETA_FILTRO = {
        SIN_PAGO: 'Sin pago', PARCIAL: 'Pago parcial', VENCIDAS: 'Vencidas', PAGADA: 'Cobradas',
    };

    const esc = (txt) => {
        const div = d.createElement('div');
        div.textContent = txt == null ? '' : String(txt);
        return div.innerHTML;
    };

    function pintarTarjetas(k) {
        const panel = d.querySelector('#cartera-kpis-panel');
        if (!panel) return;
        if (k.pagos_no_gestionados) {
            panel.innerHTML = '<div class="alert alert-secondary py-2 small mb-0" role="status"><i class="bi bi-archive me-1"></i>' +
                '<strong>Periodo histórico:</strong> el estado de pago de estas facturas no se gestiona en el ERP (el XML no dice si se cobraron). Se muestran solo para consulta.</div>';
            pintarFiltro();
            return;
        }
        const n = (v) => parseInt(v) || 0;
        const tarjeta = (filtro, clase, icono, titulo, valor, sub, ayuda) =>
            `<button type="button" class="erp-kpi ${clase}" data-filtro-cartera="${filtro}" aria-pressed="false" title="${esc(ayuda)}">
                <span class="erp-kpi__icon"><i class="bi ${icono}"></i></span>
                <span class="erp-kpi__body">
                    <span class="erp-kpi__label d-block">${esc(titulo)}</span>
                    <span class="erp-kpi__value d-block erp-num">${valor}</span>
                    <span class="erp-kpi__sub d-block">${sub}</span>
                </span>
            </button>`;
        const vencido = parseFloat(k.vencido_monto) || 0;
        panel.innerHTML = '<div class="erp-kpi-grid erp-kpi-grid--compact" style="--erp-kpi-min:170px;">' +
            `<div class="erp-kpi ${vencido > 0 ? 'erp-kpi--danger' : 'erp-kpi--info'}" role="group" aria-label="Por cobrar">
                <span class="erp-kpi__icon"><i class="bi bi-cash-coin"></i></span>
                <div class="erp-kpi__body">
                    <div class="erp-kpi__label">Por cobrar</div>
                    <div class="erp-kpi__value erp-num">${COP(k.pendiente_monto)}</div>
                    <div class="erp-kpi__sub">${n(k.pendiente_count) ? n(k.pendiente_count) + (n(k.pendiente_count) === 1 ? ' factura' : ' facturas') : 'Nadie te debe'}</div>
                </div>
            </div>` +
            tarjeta('SIN_PAGO', 'erp-kpi--pending', 'bi-hourglass-split', 'Sin pago', n(k.sin_pago_count), 'Aún no abonan nada', 'Ver las facturas que no han recibido ningún abono') +
            tarjeta('PARCIAL', 'erp-kpi--info', 'bi-pie-chart', 'Pago parcial', n(k.parcial_count), 'Abonaron una parte', 'Ver las facturas con un abono parcial') +
            tarjeta('VENCIDAS', 'erp-kpi--danger', 'bi-alarm', 'Vencidas', n(k.vencidas_count),
                vencido > 0 ? `<span class="erp-trend erp-trend--down">${COP(vencido)}</span> ya vencido` : 'Nada vencido', 'Ver las facturas que ya pasaron su fecha de pago') +
            tarjeta('PAGADA', 'erp-kpi--ok', 'bi-check2-all', 'Cobradas', COP(k.pagado_monto), 'Facturas saldadas', 'Ver las facturas ya cobradas') +
            '</div>' +
            (n(k.posibles_duplicados)
                ? `<div class="alert alert-warning py-2 small mt-2 mb-0" role="alert"><i class="bi bi-exclamation-triangle me-1"></i>` +
                  `${n(k.posibles_duplicados)} ${n(k.posibles_duplicados) === 1 ? 'grupo de facturas parece repetido' : 'grupos de facturas parecen repetidos'} ` +
                  `(mismo número escrito distinto, o mismo cliente, total y fecha). Revísalos en Facturas antes de cobrar.</div>`
                : '');
        pintarFiltro();
    }

    function pintarFiltro() {
        d.querySelectorAll('#cartera-kpis-panel [data-filtro-cartera]').forEach((card) => {
            const activa = card.dataset.filtroCartera === state.filtroEstado;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        const chip = d.getElementById('cartera-filtro-chip');
        const hint = d.getElementById('cartera-filtro-hint');
        const texto = d.getElementById('cartera-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !state.filtroEstado);
            hint.classList.toggle('d-none', !!state.filtroEstado);
            if (state.filtroEstado) texto.textContent = 'Mostrando: ' + (ETIQUETA_FILTRO[state.filtroEstado] || state.filtroEstado);
        }
    }

    async function cargarCarteraKPIs() {
        try {
            const res = await w.AppCliente.carteraApi.kpis();
            if (!res.ok) return;
            pintarTarjetas(res.data);
        } catch (err) {
            log.error('Error cargando KPIs de cartera', err);
        }
    }

    // ── Column Formatters ────────────────────────────────────────────────────
    const AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];
    const iniciales = (nombre) => {
        const partes = String(nombre || '?').split(/\s+/).filter((p) => /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0)));
        return ((partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '')).toUpperCase();
    };
    const colorAvatar = (nombre) => {
        let h = 0;
        String(nombre || '').split('').forEach((ch) => { h = (h * 31 + ch.charCodeAt(0)) >>> 0; });
        return AVATAR_COLORES[h % AVATAR_COLORES.length];
    };

    // El numero de factura va bajo el nombre del cliente: una columna menos y todo cabe sin desplazarse.
    function fmtCliente(cell) {
        const nombre = cell.getValue() || '—';
        const row = cell.getRow().getData();
        const meta = `Factura ${esc(row.numero_factura || '—')} · emitida ${esc(String(row.fecha_emision || '').slice(0, 10))}`;
        return `<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:${colorAvatar(nombre)}" aria-hidden="true">${esc(iniciales(nombre))}</span>` +
            `<div class="min-w-0"><div class="erp-party__name text-truncate" title="${esc(nombre)}">${esc(nombre)}</div>` +
            `<div class="erp-party__meta text-truncate">${meta}</div></div></div>`;
    }

    function fmtEstado(cell) {
        const v = cell.getValue();
        if (cell.getRow().getData().pago_no_gestionado) {
            return '<span class="erp-badge" title="Periodo histórico: el ERP no gestiona el cobro de este documento"><i class="bi bi-archive"></i>No gestionado</span>';
        }
        // Acepta tanto nombres Cartera (SIN_PAGO/PARCIAL) como Factura (NO_PAGADA/PAGO_PARCIAL)
        const cfg = {
            SIN_PAGO: ['erp-badge--pending', 'bi-hourglass-split', 'Sin pago'],
            NO_PAGADA: ['erp-badge--pending', 'bi-hourglass-split', 'Sin pago'],
            PARCIAL: ['erp-badge--info', 'bi-pie-chart', 'Pago parcial'],
            PAGO_PARCIAL: ['erp-badge--info', 'bi-pie-chart', 'Pago parcial'],
            PAGADA: ['erp-badge--ok', 'bi-check-circle-fill', 'Cobrada'],
        }[v];
        if (!cfg) return `<span class="text-muted">${esc(v || '—')}</span>`;
        return `<span class="erp-badge ${cfg[0]}"><i class="bi ${cfg[1]}"></i>${cfg[2]}</span>`;
    }

    // Dias vencida: solo tiene sentido con saldo pendiente (una factura PAGADA no "esta
    // vencida" aunque su fecha de vencimiento ya haya pasado).
    function _diasVencida(row) {
        if (row.estado_pago === 'PAGADA' || row.pago_no_gestionado || !row.fecha_vencimiento) return 0;
        const hoy = new Date(); hoy.setHours(0, 0, 0, 0);
        const vence = new Date(row.fecha_vencimiento + 'T00:00:00');
        const dias = Math.floor((hoy - vence) / 86400000);
        return dias > 0 ? dias : 0;
    }

    // "Vence" dice lo importante: cuanto falta o cuanto lleva vencida.
    function fmtVence(cell) {
        const row = cell.getRow().getData();
        const v = cell.getValue();
        if (!v) return '<span class="text-muted">—</span>';
        const fecha = new Date(v + 'T00:00:00');
        const texto = isNaN(fecha.getTime()) ? esc(v)
            : fecha.toLocaleDateString('es-CO', { day: 'numeric', month: 'short', year: 'numeric' }).replace(/\./g, '');
        const vencida = _diasVencida(row);
        let nota = '';
        if (vencida > 0) {
            nota = `<div class="erp-date__rel" style="color:var(--erp-danger);font-weight:600">vencida hace ${vencida} ${vencida === 1 ? 'día' : 'días'}</div>`;
        } else if (row.estado_pago !== 'PAGADA' && !row.pago_no_gestionado) {
            const hoy = new Date(); hoy.setHours(0, 0, 0, 0);
            const faltan = Math.round((fecha - hoy) / 86400000);
            nota = faltan === 0 ? '<div class="erp-date__rel" style="color:var(--erp-pending);font-weight:600">vence hoy</div>'
                : `<div class="erp-date__rel">en ${faltan} ${faltan === 1 ? 'día' : 'días'}</div>`;
        }
        // Sin fecha propia en la factura: se calculo con el plazo de pago del cliente.
        const calculada = row.vencimiento_origen === 'CLIENTE'
            ? ' <i class="bi bi-calculator text-muted" title="Calculada: emisión + plazo de pago del cliente" aria-label="Fecha calculada con el plazo del cliente"></i>'
            : '';
        return `<div class="erp-date"><div class="erp-date__main">${texto}${calculada}</div>${nota}</div>`;
    }

    const COLUMNS = [
        { title: 'Cliente y factura', field: 'cliente_nombre', widthGrow: 3, minWidth: 220, formatter: fmtCliente },
        { title: 'Vence', field: 'fecha_vencimiento', width: 135, formatter: fmtVence },
        {
            title: 'Total', field: 'valor_total', width: 105, hozAlign: 'right',
            formatter: (cell) => `<span class="erp-num">${COP(cell.getValue())}</span>`
        },
        {
            title: 'Abonado', field: 'valor_pagado', width: 100, hozAlign: 'right',
            formatter: (cell) => cell.getRow().getData().pago_no_gestionado ? '<span class="erp-num text-muted">—</span>'
                : `<span class="erp-num text-muted">${COP(cell.getValue())}</span>`
        },
        {
            title: 'Te deben', field: 'saldo', width: 115, hozAlign: 'right',
            formatter: (cell) => {
                const row = cell.getRow().getData();
                if (row.pago_no_gestionado) return '<span class="erp-num text-muted">—</span>';
                const saldada = row.estado_pago === 'PAGADA' || !(parseFloat(cell.getValue()) > 0);
                return saldada ? `<span class="erp-num text-muted">${COP(cell.getValue())}</span>`
                    : `<span class="erp-num fw-bold" style="color:var(--erp-danger)">${COP(cell.getValue())}</span>`;
            }
        },
        { title: 'Estado', field: 'estado_pago', width: 125, hozAlign: 'center', formatter: fmtEstado },
        { title: 'Último pago', field: 'fecha_ultimo_pago', width: 120, formatter: fmtUltimoPago },
        { title: 'Acciones', field: 'uuid', width: 250, hozAlign: 'right', headerSort: false, formatter: fmtAcciones },
    ];

    // Fecha del ultimo pago vigente; un cobro historico no trae la fecha real del comprobante.
    function fmtUltimoPago(cell) {
        const v = cell.getValue();
        if (!v) return '<span class="text-muted">—</span>';
        const [a, m, dd] = String(v).slice(0, 10).split('-');
        const aprox = cell.getRow().getData().ultimo_pago_aproximado
            ? ' <i class="bi bi-info-circle text-muted" title="Cobro histórico: no se conoce la fecha real del pago" aria-label="Fecha aproximada"></i>' : '';
        return `<span class="erp-num">${esc(dd + '/' + m + '/' + a)}</span>${aprox}`;
    }

    // Acciones en lenguaje de usuario, todas a la vista. El VISOR solo consulta (soporte, pagos y
    // estado de cuenta); registrar pagos y buscar en los buzones es de ADMIN/OPERADOR.
    function fmtAcciones(cell) {
        const row = cell.getRow().getData();
        const uuid = esc(row.uuid);
        const rol = (d.querySelector('.ui-cartera') || {}).dataset?.rol || '';
        const escribe = ['ADMIN', 'OPERADOR'].includes(rol);
        const conSaldo = !row.pago_no_gestionado && row.estado_pago !== 'PAGADA' && parseFloat(row.saldo) > 0;
        const boton = (clase, accion, icono, texto, ayuda) =>
            `<button type="button" class="btn ${clase} btn-sm py-0 text-nowrap" data-cartera-accion="${accion}" data-uuid="${uuid}" title="${ayuda}"><i class="bi ${icono} me-1" aria-hidden="true"></i>${texto}</button>`;
        const botones = [];
        if (conSaldo && escribe) {
            botones.push(boton('btn-primary', 'pagar', 'bi-cash-coin', 'Registrar pago', 'Registrar un pago recibido de esta factura'));
            botones.push(boton('btn-outline-primary', 'soportes', 'bi-envelope-search', 'Buscar pago en correos', 'Buscar el comprobante de pago en los buzones de correo y sincronizarlo con esta factura'));
        }
        if (row.soporte_pdf) {
            botones.push(`<a class="btn btn-outline-success btn-sm py-0 text-nowrap" href="${esc(row.soporte_pdf)}" target="_blank" rel="noopener" title="Abrir el soporte del pago confirmado desde el correo"><i class="bi bi-file-earmark-text me-1" aria-hidden="true"></i>Ver soporte de pago</a>`);
        }
        if (!row.pago_no_gestionado) {
            botones.push(boton('btn-outline-secondary', 'historial', 'bi-clock-history', 'Pagos', 'Ver los pagos de esta factura'));
        }
        if (row.cliente_uuid) {
            botones.push(boton('btn-outline-secondary', 'estado-cuenta', 'bi-file-earmark-pdf', 'Estado de cuenta', 'Estado de cuenta del cliente en PDF'));
        }
        return `<div class="d-flex flex-wrap gap-1 justify-content-end">${botones.join('')}</div>`;
    }
    // ── Table Load ───────────────────────────────────────────────────────────
    async function loadCarteraTable() {
        const gridEl = d.querySelector(DOM.grid);
        if (state.loaded && gridEl && gridEl.children.length > 0) return;

        if (!gridEl || gridEl.children.length === 0) {
            if (state.table) {
                try { state.table.destroy(); } catch (_) {}
                state.table = null;
            }
            state.loaded = false;
        }

        state.loading = true;
        updateUIState();

        try {
            await waitForTabulatorFactory();

            state.table = w.TabulatorFactory.create(
                DOM.grid,
                '/api/v1/clientes/cartera/',
                COLUMNS,
                {
                    paginationSize: 20,
                    paginationSizeSelector: [20, 50, 100],
                    searchInputSelector: DOM.search,
                    // La fabrica arma la URL desde estos parametros: los que se ponen en la URL
                    // de replaceData() se descartan, asi que el filtro activo va por aqui.
                    ajaxParams: () => {
                        if (state.filtroEstado === 'VENCIDAS') return { vencidas: 1 };
                        if (state.filtroEstado) return { estado_pago: state.filtroEstado };
                        // Sin filtro: lo pagado sale de Cartera (se ve con la tarjeta «Pagadas»)
                        return { pendientes: 1 };
                    },
                }
            );

            if (!state.table) throw new Error('TabulatorFactory.create returned null');

            state.loaded = true;

            state.table.on('dataLoaded', (data) => {
                state.count = data.length;
                updateUIState();
            });

            initFiltros();
            setupRefreshBtn();
            cargarCarteraKPIs();

        } catch (err) {
            log.error('Error cargando tabla cartera', err);
            state.loaded = true;
            showError('Error al cargar la tabla de cartera');
        } finally {
            state.loading = false;
            updateUIState();
        }
    }

    function updateUIState() {
        const spinner = d.querySelector(`[data-spinner="cartera"]`);
        if (spinner) spinner.style.display = (!state.loaded && state.loading) ? 'block' : 'none';

        const grid = d.querySelector(`[data-grid="cartera"]`);
        if (grid) grid.style.display = state.loaded ? 'block' : 'none';

        const empty = d.querySelector(`[data-empty-state="cartera"]`);
        if (empty) empty.style.display = (!state.loading && state.loaded && state.count === 0) ? 'block' : 'none';
    }

    function setupRefreshBtn() {
        const btn = d.querySelector(DOM.btnRefresh);
        if (!btn || btn.dataset.bound) return;
        btn.dataset.bound = 'true';
        btn.addEventListener('click', () => {
            if (state.table) state.table.replaceData();
            cargarCarteraKPIs();
        });
    }

    function aplicarFiltro(filtro) {
        if (!state.table) return;
        state.filtroEstado = filtro || '';
        // Pagina 1 con el filtro nuevo (recarga remota con los parametros de ajaxParams).
        state.table.setPage(1);
        pintarFiltro();
    }

    function initFiltros() {
        const panel = d.querySelector('#cartera-kpis-panel');
        if (!panel || panel.dataset.bound) return;
        panel.dataset.bound = 'true';

        panel.addEventListener('click', (e) => {
            const card = e.target.closest('[data-filtro-cartera]');
            if (!card) return;
            // Un segundo clic en la tarjeta activa quita el filtro.
            aplicarFiltro(card.dataset.filtroCartera === state.filtroEstado ? '' : card.dataset.filtroCartera);
        });
        const quitar = d.getElementById('cartera-filtro-quitar');
        if (quitar) quitar.addEventListener('click', () => aplicarFiltro(''));
    }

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

    // ── Notifications ────────────────────────────────────────────────────────
    function showSuccess(msg) {
        if (w.UIManager?.success) w.UIManager.success(msg);
    }

    function showError(msg) {
        if (w.UIManager?.handleError) {
            w.UIManager.handleError({ status: 400, data: { detail: msg } }, 'Clientes');
        } else {
            log.error(msg);
        }
    }

    // ── Events ───────────────────────────────────────────────────────────────
    // Cartera ahora es una pestana de primer nivel del workspace (ver workspace.js).
    d.addEventListener('tab-activated', (e) => {
        if (e.detail?.tabName === 'cartera') {
            loadCarteraTable();
        }
    });

    // Search input
    d.addEventListener('keyup', (e) => {
        if (e.target.matches(DOM.search)) {
            clearTimeout(e.target._t);
            e.target._t = setTimeout(() => {
                if (!state.table) return;
                // La fabrica lee el texto del buscador y el filtro activo (ajaxParams) al armar la URL.
                state.table.setPage(1);
            }, 300);
        }
    });

    // Expose submodule API (skill: vanilla-js.md §1)
    w.CarteraModule = {
        state,
        loadCarteraTable,
        cargarCarteraKPIs,
    };
    w.AppCliente.cartera = w.CarteraModule;

    log.info('Module loaded');

})(window, document);
