/**
 * Feature: Ledger Universal — Movimientos Recientes (Timeline Unificado) v3.9.0
 * Consolida Productos (Kardex), Activos Fijos (Eventos) y Servicios (Historial).
 * Endpoint: GET /api/v1/inventario/movimientos/timeline/
 * Dependencias: TabulatorFactory, Sintel.Core.Http (F32.7), w.SintelFeedback, htmx, bootstrap
 */
(function(w, d) {
    'use strict';

    const MOD = '[movimientos.list.v390]';

    // Abre un offcanvas de forma segura, limpiando backdrops huerfanos primero.
    function mostrarOffcanvasSeguro(el) {
        // FE-A5: delega al helper SSoT (core/js/common/offcanvas.helper.js).
        return w.Sintel?.Core?.mostrarOffcanvasSeguro(el);
    }
    const GRID_ID = '#grid-movimientos';
    const SEARCH_ID = '#search-movimiento';
    const API_URL = '/api/v1/inventario/movimientos/timeline/';
    const API_MOV = '/api/v1/inventario/movimientos';
    const API_HIST = '/api/v1/inventario/historial-servicios';
    let table = null;
    let moduloActivo = '';

    w.SintelInventarioTables = w.SintelInventarioTables || {};
    if (w.SintelInventarioTables.movimientos?.destroy) {
        try { w.SintelInventarioTables.movimientos.destroy(); } catch (_) {}
    }

    // -----------------------------------------------------------------------
    // Helpers de formato
    // -----------------------------------------------------------------------

    function esc(v) {
        return String(v == null ? '' : v).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function fmtFecha(val) {
        if (!val) return '-';
        try {
            // Acepta tanto 'YYYY-MM-DD' como ISO datetime
            const d = new Date(val.length === 10 ? val + 'T00:00:00' : val);
            return d.toLocaleString('es-CO');
        } catch (_) { return val; }
    }

    // Fecha corta con su cercania ("hoy", "ayer", "hace 3 dias") para leer el historial de un vistazo.
    function fechaRelativa(val) {
        if (!val) return '<span class="text-muted">-</span>';
        const f = new Date(val.length === 10 ? val + 'T00:00:00' : val);
        if (isNaN(f.getTime())) return esc(val);
        const hoy = new Date();
        const dias = Math.round((new Date(hoy.getFullYear(), hoy.getMonth(), hoy.getDate()) - new Date(f.getFullYear(), f.getMonth(), f.getDate())) / 86400000);
        const rel = dias <= 0 ? 'hoy' : dias === 1 ? 'ayer' : dias < 30 ? 'hace ' + dias + ' días' : '';
        const hora = val.length > 10 ? ' · ' + f.toLocaleTimeString('es-CO', { hour: '2-digit', minute: '2-digit' }) : '';
        return '<div class="erp-date lh-sm"><div class="erp-date__main">' + f.toLocaleDateString('es-CO') + '</div>' +
            '<div class="erp-date__rel">' + (rel ? rel : '') + hora + '</div></div>';
    }

    function fmtMoneda(val) {
        const n = parseFloat(val) || 0;
        // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
        if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
            return w.DOMUtils.formatCurrency(n, { minimumFractionDigits: 0 });
        }
        return new Intl.NumberFormat('es-CO', {
            style: 'currency', currency: 'COP', minimumFractionDigits: 0
        }).format(n);
    }

    const MODULOS = {
        PRODUCTO: { txt: 'Producto', icono: 'bi-box-seam', color: '#64748b' },
        ACTIVO_FIJO: { txt: 'Activo fijo', icono: 'bi-pc-display', color: '#b45309' },
        SERVICIO: { txt: 'Servicio', icono: 'bi-tools', color: '#0e7490' }
    };

    function badgeModulo(modulo) {
        const m = MODULOS[modulo];
        if (!m) return '<span class="erp-badge">' + esc(modulo || '-') + '</span>';
        return '<span class="erp-badge"><i class="bi ' + m.icono + '"></i>' + m.txt + '</span>';
    }

    // La transaccion dice en palabras si suma o resta al inventario.
    function badgeTipoAccion(tipo, tipoDisplay) {
        const label = esc(tipoDisplay || tipo || '-');
        let cls = 'erp-badge', icono = 'bi-arrow-left-right';
        if (tipo && tipo.includes('ENTRADA')) { cls += ' erp-badge--ok'; icono = 'bi-box-arrow-in-down'; }
        else if (tipo && tipo.includes('BAJA')) { cls += ' erp-badge--danger'; icono = 'bi-trash3'; }
        else if (tipo && tipo.includes('SALIDA')) { cls += ' erp-badge--danger'; icono = 'bi-box-arrow-up'; }
        else if (tipo && (tipo.includes('TRASLADO') || tipo.includes('ASIGNACION'))) { cls += ' erp-badge--pending'; icono = 'bi-arrow-left-right'; }
        else if (tipo === 'VENTA_SERVICIO') { cls += ' erp-badge--info'; icono = 'bi-receipt'; }
        return '<span class="' + cls + '"><i class="bi ' + icono + '"></i>' + label + '</span>';
    }

    // -----------------------------------------------------------------------
    // Columnas
    // -----------------------------------------------------------------------

    function getColumns() {
        return [
            {
                title: 'Fecha',
                field: 'fecha',
                formatter: function(cell) { return fechaRelativa(cell.getValue()); },
                width: 135
            },
            {
                title: 'Qué se movió',
                field: 'item_nombre',
                formatter: function(cell) {
                    const d = cell.getRow().getData();
                    const m = MODULOS[d.modulo_origen] || MODULOS.PRODUCTO;
                    const codigo = d.item_codigo
                        ? '<span class="font-monospace text-muted" style="font-size:.74rem">' + esc(d.item_codigo) + '</span>' : '';
                    return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:' + m.color + ';border-radius:10px" aria-hidden="true"><i class="bi ' + m.icono + '"></i></span>' +
                        '<div class="min-w-0" style="max-width:300px"><div class="erp-party__name text-truncate" title="' + esc(d.item_nombre || '') + '">' + esc(d.item_nombre || '—') + '</div>' +
                        '<div class="d-flex align-items-center gap-2 mt-1">' + codigo + badgeModulo(d.modulo_origen) + '</div></div></div>';
                },
                minWidth: 260
            },
            {
                title: 'Qué pasó',
                field: 'tipo_accion',
                formatter: function(cell) {
                    const d = cell.getRow().getData();
                    return badgeTipoAccion(d.tipo_accion, d.tipo_accion_display);
                },
                width: 190
            },
            {
                title: 'Cantidad o valor',
                field: 'cantidad',
                formatter: function(cell) {
                    const d = cell.getRow().getData();
                    if (d.modulo_origen === 'SERVICIO') {
                        return '<span class="erp-money erp-num">' + fmtMoneda(parseFloat(d.valor_costo) || 0) + '</span>';
                    }
                    if (d.modulo_origen === 'ACTIVO_FIJO') {
                        return '<span class="text-muted small">Evento del activo</span>';
                    }
                    // Entradas suman (+), salidas restan (-): el signo y el color evitan leer el tipo para entenderlo.
                    const cant = parseFloat(d.cantidad) || 0;
                    const t = d.tipo_accion || '';
                    const entra = t.includes('ENTRADA');
                    const sale = t.includes('SALIDA');
                    const txt = cant.toLocaleString('es-CO', { maximumFractionDigits: 3 });
                    const color = entra ? 'var(--erp-ok)' : sale ? 'var(--erp-danger)' : 'inherit';
                    return '<span class="fw-semibold erp-num" style="color:' + color + '">' + (entra ? '+' : sale ? '−' : '') + txt + '</span>';
                },
                width: 175,
                hozAlign: 'right',
                headerHozAlign: 'right'
            },
            {
                title: 'Referencia',
                field: 'referencia',
                formatter: function(cell) {
                    const v = cell.getValue();
                    return v ? '<span class="small">' + esc(v) + '</span>' : '<span class="text-muted">-</span>';
                },
                minWidth: 130
            },
            {
                title: '',
                field: 'uuid',
                formatter: function(cell) {
                    const row = cell.getRow().getData();
                    const uuid = esc(row.uuid);
                    const modulo = esc(row.modulo_origen);
                    const verBtn = '<button class="btn btn-outline-secondary btn-km-ver" data-uuid="' + uuid + '" data-modulo="' + modulo + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>';
                    const delBtn = '<button class="btn btn-outline-danger btn-km-eliminar" data-uuid="' + uuid + '" data-modulo="' + modulo + '" title="Eliminar" aria-label="Eliminar"><i class="bi bi-trash"></i></button>';
                    if (modulo === 'SERVICIO') {
                        // Servicio: ver + proyecto + eliminar (sin editar: no hay formulario de edicion)
                        let proyPart = '';
                        if (row.proyecto_uuid) {
                            proyPart = '<button class="btn btn-outline-success btn-km-proyecto-link" data-uuid="' + esc(row.proyecto_uuid) + '" title="Proyecto: ' + esc(row.proyecto_nombre || 'Ver proyecto') + '" aria-label="Ver proyecto"><i class="bi bi-folder-check"></i></button>';
                        } else {
                            proyPart = '<button class="btn btn-outline-success btn-km-crear-proyecto solo-admin" data-uuid="' + uuid + '" title="Crear proyecto" aria-label="Crear proyecto"><i class="bi bi-plus-circle"></i></button>';
                        }
                        return '<div class="btn-group btn-group-sm">' + verBtn + proyPart + delBtn + '</div>';
                    }
                    const editBtn = '<button class="btn btn-outline-secondary btn-km-editar" data-uuid="' + uuid + '" title="Editar" aria-label="Editar"><i class="bi bi-pencil"></i></button>';
                    return '<div class="btn-group btn-group-sm">' + verBtn + editBtn + delBtn + '</div>';
                },
                width: 140,
                headerSort: false,
                resizable: false,
                hozAlign: 'center',
                responsive: 0,
                frozen: true
            }
        ];
    }

    // -----------------------------------------------------------------------
    // Inicializar tabla
    // -----------------------------------------------------------------------

    function initTable() {
        const el = d.querySelector(GRID_ID);
        if (!el || !w.TabulatorFactory?.create) return null;

        table = w.TabulatorFactory.create(GRID_ID, API_URL, getColumns(), {
            searchInputSelector: SEARCH_ID,
            pagination: true,
            paginationMode: 'remote',
            paginationSize: 15,
            paginationSizeSelector: [10, 15, 25, 50],
            layout: 'fitDataFill',
            responsiveLayout: false,
            resizeColumns: false,
            // Filtro por tipo de elemento: Tabulator ignora los params de la URL en replaceData, van por aqui.
            ajaxParams: function() { return moduloActivo ? { modulo: moduloActivo } : {}; },
            placeholder: '<div class="erp-empty"><i class="bi bi-journal-text"></i><strong>Aún no hay movimientos</strong>Registra una entrada o salida con «Registrar movimiento».</div>',
            locale: 'es'
        });

        w.SintelInventarioTables.movimientos = table;
        initListEvents();
        initFiltroModulo();
        return table;
    }

    // -----------------------------------------------------------------------
    // Acciones: Ver, Editar, Eliminar
    // -----------------------------------------------------------------------

    async function abrirDetalle(uuid, modulo) {
        if (!w.Sintel || !w.Sintel.Core || !w.Sintel.Core.Http) return;
        try {
            const apiBase = modulo === 'SERVICIO' ? API_HIST : API_MOV;
            const res = await w.Sintel.Core.Http.request('GET', apiBase + '/' + uuid + '/');
            if (!res.ok) { mostrarError('No se pudo cargar el detalle.'); return; }
            const m = res.data;

            const itemNombre = m.item_nombre || m.producto_nombre || m.activo_fijo_nombre
                || (m.servicio ? (m.servicio.nombre || m.servicio_nombre) : '') || '-';
            const itemCodigo = m.item_codigo || m.producto_codigo || m.activo_fijo_codigo
                || (m.servicio ? (m.servicio.codigo || '') : '') || '';

            const badgeMod = badgeModulo(modulo);
            const tipoDisplay = m.tipo_accion_display || m.tipo_display || m.tipo || '-';

            const html = '<dl class="row mb-0 small">'
                + '<dt class="col-5">Tipo</dt><dd class="col-7">' + badgeMod + '</dd>'
                + '<dt class="col-5">Qué se movió</dt><dd class="col-7">' + (itemCodigo ? '[' + itemCodigo + '] ' : '') + itemNombre + '</dd>'
                + '<dt class="col-5">Qué pasó</dt><dd class="col-7">' + tipoDisplay + '</dd>'
                + '<dt class="col-5">Cantidad</dt><dd class="col-7">' + (m.cantidad || '-') + '</dd>'
                + '<dt class="col-5">Valor / Costo</dt><dd class="col-7">' + fmtMoneda(m.costo_unitario || m.valor_cobrado || 0) + '</dd>'
                + '<dt class="col-5">Referencia</dt><dd class="col-7">' + (m.origen_referencia || m.referencia || '-') + '</dd>'
                + '<dt class="col-5">Destino</dt><dd class="col-7">' + (m.cliente_referencia || '-') + '</dd>'
                + '<dt class="col-5">Observaciones</dt><dd class="col-7">' + (m.observaciones || '-') + '</dd>'
                + '<dt class="col-5">Fecha</dt><dd class="col-7">' + fmtFecha(m.created_at || m.fecha_registro || '') + '</dd>'
                + '</dl>';

            const container = d.getElementById('offcanvas-container-movimientos');
            if (container) {
                container.innerHTML = '<div class="offcanvas offcanvas-end show" tabindex="-1" id="offcanvas-movimiento-detalle" style="width:480px;">'
                    + '<div class="offcanvas-header border-bottom">'
                    + '<h5 class="offcanvas-title fw-semibold">Detalle del movimiento</h5>'
                    + '<button type="button" class="btn-close" data-bs-dismiss="offcanvas" aria-label="Cerrar"></button>'
                    + '</div><div class="offcanvas-body">' + html + '</div></div>';
                const el = d.getElementById('offcanvas-movimiento-detalle');
                mostrarOffcanvasSeguro(el);
            }
        } catch (err) {
            console.error(MOD, err);
            mostrarError('Error al cargar el detalle.');
        }
    }

    async function abrirEditar(uuid) {
        try {
            await htmx.ajax('GET', API_MOV + '/gestor-offcanvas/?id=' + uuid, {
                target: '#offcanvas-container-movimientos',
                swap: 'innerHTML'
            });
            await new Promise(r => setTimeout(r, 80));
            const el = d.getElementById('offcanvas-movimientos');
            mostrarOffcanvasSeguro(el);
        } catch (err) {
            console.error(MOD, err);
            mostrarError('Error al cargar el formulario de edicion.');
        }
    }

    async function eliminar(uuid, modulo, btn) {
        const esServicio = modulo === 'SERVICIO';
        const msgConfirm = esServicio
            ? 'Eliminar este registro de Historial de Servicio? Esta accion es irreversible.'
            : 'Eliminar este movimiento? El stock del producto sera recalculado automaticamente.';

        if (!(await w.UIManager?.confirm(msgConfirm))) return;

        const original = btn.innerHTML;
        btn.disabled = true;
        btn.innerHTML = '<i class="bi bi-hourglass-split"></i>';

        try {
            const apiBase = esServicio ? API_HIST : API_MOV;
            const res = await w.Sintel.Core.Http.request('DELETE', apiBase + '/' + uuid + '/');
            if (!res.ok) {
                mostrarError(res.data?.detail || 'Error al eliminar.');
                return;
            }
            const msg = esServicio ? 'Historial eliminado.' : 'Movimiento eliminado. Stock recalculado.';
            w.SintelFeedback?.success?.(msg);
            table?.replaceData();
        } catch (err) {
            console.error(MOD, err);
            mostrarError('Error inesperado al eliminar.');
        } finally {
            btn.disabled = false;
            btn.innerHTML = original;
        }
    }

    function initFiltroModulo() {
        const grupo = d.getElementById('movimientos-filtro-modulo');
        if (!grupo) return;
        grupo.addEventListener('click', function(e) {
            const btn = e.target.closest('[data-modulo-mov]');
            if (!btn) return;
            moduloActivo = btn.dataset.moduloMov;
            grupo.querySelectorAll('[data-modulo-mov]').forEach(function(b) {
                const activo = b === btn;
                b.classList.toggle('btn-primary', activo);
                b.classList.toggle('btn-outline-secondary', !activo);
            });
            if (table) { table.setPage ? table.setPage(1) : table.replaceData(); }
        });
    }

    // -----------------------------------------------------------------------
    // Event delegation
    // -----------------------------------------------------------------------

    function initListEvents() {
        const grid = d.querySelector(GRID_ID);
        if (!grid) return;

        grid.addEventListener('click', async function(e) {
            const btnVer = e.target.closest('.btn-km-ver');
            if (btnVer) {
                e.preventDefault(); e.stopPropagation();
                await abrirDetalle(btnVer.dataset.uuid, btnVer.dataset.modulo);
                return;
            }

            const btnEdit = e.target.closest('.btn-km-editar');
            if (btnEdit) {
                e.preventDefault(); e.stopPropagation();
                const original = btnEdit.innerHTML;
                btnEdit.disabled = true;
                btnEdit.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try { await abrirEditar(btnEdit.dataset.uuid); }
                finally { btnEdit.disabled = false; btnEdit.innerHTML = original; }
                return;
            }

            const btnDel = e.target.closest('.btn-km-eliminar');
            if (btnDel) {
                e.preventDefault(); e.stopPropagation();
                await eliminar(btnDel.dataset.uuid, btnDel.dataset.modulo, btnDel);
                return;
            }

            // Crear proyecto desde venta de servicio (v3.9.7)
            const btnCrearProy = e.target.closest('.btn-km-crear-proyecto');
            if (btnCrearProy) {
                e.preventDefault(); e.stopPropagation();
                const uuid = btnCrearProy.dataset.uuid;
                const original = btnCrearProy.innerHTML;
                btnCrearProy.disabled = true;
                btnCrearProy.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    await htmx.ajax('GET', '/api/v1/proyectos/gestor-offcanvas/?historial_uuid=' + uuid, {
                        target: '#offcanvas-container-inventario-proyecto',
                        swap: 'innerHTML'
                    });
                } catch (err) {
                    console.error(MOD, err);
                    mostrarError('Error al iniciar la creación de proyecto.');
                } finally {
                    btnCrearProy.disabled = false;
                    btnCrearProy.innerHTML = original;
                }
                return;
            }

            // Ver proyecto vinculado (v3.9.7)
            const btnLinkProy = e.target.closest('.btn-km-proyecto-link');
            if (btnLinkProy) {
                e.preventDefault(); e.stopPropagation();
                const uuid = btnLinkProy.dataset.uuid;
                const original = btnLinkProy.innerHTML;
                btnLinkProy.disabled = true;
                btnLinkProy.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    await htmx.ajax('GET', '/api/v1/proyectos/gestor-offcanvas/?uuid=' + uuid, {
                        target: '#offcanvas-container-inventario-proyecto',
                        swap: 'innerHTML'
                    });
                } catch (err) {
                    console.error(MOD, err);
                    mostrarError('Error al cargar el proyecto.');
                } finally {
                    btnLinkProy.disabled = false;
                    btnLinkProy.innerHTML = original;
                }
                return;
            }
        });
    }

    // -----------------------------------------------------------------------
    // Helpers UI
    // -----------------------------------------------------------------------

    function mostrarError(msg) {
        const el = d.getElementById('feedback-movimientos-list');
        if (el) {
            el.className = 'alert alert-danger mb-2';
            el.textContent = msg;
            el.classList.remove('d-none');
            setTimeout(() => el.classList.add('d-none'), 5000);
        }
    }

    function recargar() {
        if (table) table.replaceData();
    }

    // -----------------------------------------------------------------------
    // Init
    // -----------------------------------------------------------------------

    function init() {
        const el = d.querySelector(GRID_ID);
        if (!el) return;
        initTable();

        // Escuchar cuando un proyecto es guardado o creado para recargar el grid
        d.addEventListener('proyectoGuardado', recargar);
    }

    w.MovimientosList = { init, recargar, getTable: () => table };

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', init);
    } else if (w.DOMUtils?.onVisibleOnce) {
        w.DOMUtils.onVisibleOnce('#pane-movimientos', init);
    } else {
        const tab = d.querySelector('#tab-movimientos');
        if (tab?.classList.contains('active')) {
            init();
        } else if (tab) {
            tab.addEventListener('shown.bs.tab', function() { if (!table) init(); });
        }
    }

})(window, document);
