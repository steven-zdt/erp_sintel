/**
 * activos_list.js - Controlador de Lista de Activos Fijos
 * Namespace: window.ActivosList (legacy, consumido por activos_editor.js)
 *
 * Tabla "Activos Fijos" es DataTables 3.x (#tabla-activos, mismo patron ya
 * validado en Ventas/Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/
 * Empleados/Proyectos/Inventario -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/inventario/activos/dt/. ActivoFijoTable/
 * ActivoFijoTableView (django-tables2) retirados. Los KPIs (total/valor
 * libros/por estado) siguen server-rendered via HTMX (kpis_activos.html,
 * ActivoFijoKpisView) -- mismo patron ya usado en Ventas/Compras/Gastos/
 * Proyectos.
 *
 * Las acciones de fila (editar/eliminar) se delegan sobre document.body
 * (persistente -- la tabla se recrea via ajax.reload(), nunca via
 * innerHTML swap de un contenedor).
 */
(function (w, d) {
    'use strict';

    const MOD = '[activos.list]';
    const CORE_API_BASE = '/api/v1/inventario/activos';
    const TABLA_SELECTOR = '#tabla-activos';
    const TABLA_URL = '/api/v1/inventario/activos/dt/';
    let _delegated = false;
    let _tablaInicializada = false;

    var BADGE_ESTADO = {
        ACTIVO: ['erp-badge--ok', 'bi-check-circle-fill', 'En uso'],
        MANTENIMIENTO: ['erp-badge--pending', 'bi-tools', 'En mantenimiento'],
        BAJA: ['erp-badge--danger', 'bi-x-octagon-fill', 'De baja'],
        VENDIDO: ['', 'bi-tag-fill', 'Vendido'],
    };

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function renderActivo(data, type, row) {
        var cat = row.categoria
            ? '<span class="erp-badge"><i class="bi bi-tag"></i>' + escapeHtml(row.categoria_nombre || '') + '</span>' : '';
        var cod = row.codigo ? '<span class="font-monospace text-muted" style="font-size:.74rem">' + escapeHtml(row.codigo) + '</span>' : '';
        var resp = row.responsable
            ? '<div class="erp-party__meta mt-1"><i class="bi bi-person me-1"></i>' + escapeHtml(row.responsable) + '</div>' : '';
        return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#b45309;border-radius:10px" aria-hidden="true"><i class="bi bi-pc-display"></i></span>' +
            '<div class="min-w-0" style="max-width:300px"><div class="erp-party__name text-truncate" title="' + escapeHtml(row.nombre || '') + '">' + escapeHtml(row.nombre || '—') + '</div>' +
            '<div class="d-flex align-items-center gap-2 mt-1">' + cod + cat + '</div>' + resp + '</div></div>';
    }

    function renderAdquisicion(data, type, row) {
        var fecha = row.fecha_adquisicion
            ? new Date(row.fecha_adquisicion + 'T00:00:00').toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : 'Sin fecha';
        var costo = row.costo_adquisicion
            ? '<div class="erp-money erp-num">$' + Number(row.costo_adquisicion).toLocaleString('es-CO', { maximumFractionDigits: 0 }) + '</div>' : '';
        return '<div class="text-end lh-sm">' + costo + '<div class="erp-party__meta">' + fecha + '</div></div>';
    }

    function renderEstado(data, type, row) {
        var cfg = BADGE_ESTADO[row.estado] || ['', 'bi-question-circle', row.estado_display || row.estado || '—'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(cfg[2]) + '</span>';
    }

    function renderAcciones(data, type, row) {
        return '<div class="btn-group btn-group-sm" role="group">' +
            '<button type="button" class="btn btn-outline-secondary btn-ficha-activo" data-uuid="' + escapeHtml(row.id) + '" title="Ficha contable" aria-label="Ficha contable">' +
            '<i class="bi bi-journal-text"></i></button>' +
            '<button type="button" class="btn btn-outline-secondary btn-edit-activo solo-admin" data-uuid="' + escapeHtml(row.id) + '" title="Editar" aria-label="Editar activo">' +
            '<i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn btn-outline-danger btn-delete-activo solo-admin" data-uuid="' + escapeHtml(row.id) + '" title="Eliminar" aria-label="Eliminar activo">' +
            '<i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    // Nota: en ActivoFijoListSerializer el campo JSON "id" es en realidad el
    // UUID (source='uuid') -- "pk" es el id entero. Los botones de accion
    // usan row.id (mismo patron ya documentado en productos_list.js).
    var COLUMNS = [
        { data: null, title: 'Activo', render: renderActivo },
        { data: null, title: 'Costo y fecha de compra', className: 'text-end', render: renderAdquisicion },
        { data: null, title: 'Estado', render: renderEstado },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
    ];

    // Filtro desde las tarjetas: usa el filtro de la columna Estado (2). Las tarjetas se re-renderizan por
    // HTMX, asi que el filtro activo vive aqui y se repinta tras cada swap.
    var ETIQUETA_FILTRO = { ACTIVO: 'En uso', MANTENIMIENTO: 'En mantenimiento', BAJA: 'De baja', VENDIDO: 'Vendidos' };
    var filtroActivo = '';

    function pintarFiltro() {
        d.querySelectorAll('#activos-kpis-panel [data-filtro-act]').forEach(function (card) {
            var activa = card.dataset.filtroAct === filtroActivo;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        var chip = d.getElementById('activos-filtro-chip');
        var hint = d.getElementById('activos-filtro-hint');
        var texto = d.getElementById('activos-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !filtroActivo);
            hint.classList.toggle('d-none', !!filtroActivo);
            if (filtroActivo) texto.textContent = 'Mostrando: ' + ETIQUETA_FILTRO[filtroActivo];
        }
    }

    function filtrarActivos(filtro) {
        filtroActivo = filtro || '';
        var dt = w.Sintel.Core.DataTablesFactory.get(TABLA_SELECTOR);
        if (dt) dt.column(2).search(filtroActivo).draw();
        pintarFiltro();
    }

    var _filtroEnlazado = false;
    function bindFiltros() {
        if (_filtroEnlazado) return;
        _filtroEnlazado = true;
        var panel = d.getElementById('activos-kpis-panel');
        if (panel) {
            panel.addEventListener('click', function (ev) {
                var card = ev.target.closest('[data-filtro-act]');
                if (!card) return;
                // Un segundo clic en la tarjeta activa quita el filtro.
                filtrarActivos(card.dataset.filtroAct === filtroActivo ? '' : card.dataset.filtroAct);
            });
        }
        d.body.addEventListener('htmx:afterSwap', function (ev) {
            if (ev.target && ev.target.id === 'activos-kpis-panel') pintarFiltro();
        });
        var quitar = d.getElementById('activos-filtro-quitar');
        if (quitar) quitar.addEventListener('click', function () { filtrarActivos(''); });
    }

    function initTabla() {
        if (_tablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, TABLA_URL, COLUMNS, {
            pageLength: 20,
            order: [[0, 'asc']],
            createdRow: function (row, data) { row.dataset.uuid = data.id; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-pc-display"></i>' +
                '<strong>Aún no tienes activos fijos</strong>' +
                'Registra el primero con el botón «Nuevo activo».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos activos con ese filtro</strong>' +
                'Prueba otra búsqueda o quita el filtro activo.</div>',
        });
        bindFiltros();
        _tablaInicializada = true;
    }

    function refresh() {
        if (w.Sintel && w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
        }
        // Los KPIs siguen server-rendered via HTMX (kpis_activos.html).
        d.body.dispatchEvent(new CustomEvent('activo-updated'));
    }

    function init() {
        initTabla();
    }

    function initDelegation() {
        if (_delegated) return;
        _delegated = true;

        d.body.addEventListener('click', async (e) => {
            // Toda la fila abre el activo (los botones siguen ahi para teclado y lectores).
            const fila = e.target.closest('#tabla-activos tbody tr');
            if (fila && fila.dataset.uuid && !e.target.closest('button, a')) {
                fila.querySelector('.btn-edit-activo')?.click();
                return;
            }

            // Botón Editar
            const btnEdit = e.target.closest('.btn-edit-activo');
            if (btnEdit) {
                e.preventDefault();
                const uuid = btnEdit.dataset.uuid;
                if (!uuid) return;

                const originalHTML = btnEdit.innerHTML;
                btnEdit.disabled = true;
                btnEdit.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    await htmx.ajax('GET', `${CORE_API_BASE}/gestor-offcanvas/?id=${uuid}`, {
                        target: '#offcanvas-container-activos',
                        swap: 'innerHTML'
                    });
                    const offcanvasEl = d.getElementById('offcanvas-activos');
                    if (offcanvasEl) w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
                } catch (error) {
                    console.error(`${MOD} Error al cargar Offcanvas:`, error);
                    if (w.SintelFeedback?.error) w.SintelFeedback.error('Error al cargar el formulario de activo');
                } finally {
                    btnEdit.disabled = false;
                    btnEdit.innerHTML = originalHTML;
                }
                return;
            }

            // Botón Eliminar
            const btnDelete = e.target.closest('.btn-delete-activo');
            if (btnDelete) {
                e.preventDefault();
                const uuid = btnDelete.dataset.uuid;
                if (!uuid) return;

                let activoRes;
                if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
                    // T-9: delega a la SSoT de endpoints (inventario.api.js).
                    activoRes = await w.Sintel.Inventario.API.activos.get(uuid);
                } else {
                    console.error(`${MOD} API no disponible`);
                    return;
                }
                if (!activoRes.ok || !activoRes.data) {
                    if (w.UIManager?.handleError) w.UIManager.handleError(activoRes, MOD);
                    return;
                }

                const activo = activoRes.data;
                if (activo.estado === 'ACTIVO') {
                    if (w.SintelFeedback?.error) w.SintelFeedback.error('El activo está activo. Desactívelo primero.');
                    return;
                }

                if (!(await w.UIManager?.confirm('¿Está seguro de eliminar este activo fijo?'))) return;

                const originalHTML = btnDelete.innerHTML;
                btnDelete.disabled = true;
                btnDelete.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    const deleteRes = await w.Sintel.Inventario.API.activos.delete(uuid);
                    if (!deleteRes.ok) {
                        if (w.UIManager?.handleError) w.UIManager.handleError(deleteRes, MOD);
                        return;
                    }

                    const offcanvasActivo = d.getElementById('offcanvas-activos');
                    if (offcanvasActivo && typeof bootstrap !== 'undefined' && bootstrap.Offcanvas) {
                        const instance = bootstrap.Offcanvas.getInstance(offcanvasActivo);
                        if (instance) instance.hide();
                    }

                    if (w.SintelFeedback?.success) w.SintelFeedback.success('Activo fijo eliminado correctamente');
                    refresh();
                } catch (error) {
                    console.error(`${MOD} Error al eliminar activo:`, error);
                    if (w.SintelFeedback?.error) w.SintelFeedback.error('Error al eliminar el activo');
                } finally {
                    btnDelete.disabled = false;
                    btnDelete.innerHTML = originalHTML;
                }
                return;
            }
        });
    }

    initDelegation();

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', initTabla);
    } else {
        initTabla();
    }

    // Namespace legacy plano — activos_editor.js lo consume directamente.
    if (!w.ActivosList) {
        w.ActivosList = {
            init: init,
            recargar: refresh
        };
    }

})(window, document);
