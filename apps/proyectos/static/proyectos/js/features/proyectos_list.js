/**
 * Feature: Listado Proyectos
 * La tabla "Proyectos" es DataTables 3.x (#tabla-proyectos, mismo patron ya
 * validado en Ventas/Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/
 * Empleados -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md),
 * poblada via ajax contra POST /api/v1/proyectos/dt/. ProyectoTable/
 * ProyectoTableView (django-tables2) retirados. TareaCortaTable ("Tareas
 * Cortas") sigue en django-tables2/HTMX -- no migrada en esta pasada.
 *
 * Este archivo maneja: init de la tabla, delegacion global de clicks
 * (editar/eliminar/tareas-cortas) sobre document.body, y los chips de
 * filtro por fase (columna 1, fase_actual).
 */
(function (w, d) {
    'use strict';

    const MOD = '[proyectos.list]';

    // ─── DataTables (tabla "Proyectos") ────────────────────────────────────

    var TABLA_PROYECTOS_SELECTOR = '#tabla-proyectos';
    var TABLA_PROYECTOS_URL = '/api/v1/proyectos/dt/';
    var _proyectosTablaInicializada = false;

    var FASE_MAP = {
        BORRADOR: ['', 'bi-lightbulb', 'Oportunidad'], INICIO: ['erp-badge--info', 'bi-flag', 'Inicio'],
        PLANEACION: ['erp-badge--info', 'bi-diagram-3', 'Planeación'], EJECUCION: ['erp-badge--pending', 'bi-lightning-charge', 'Ejecución'],
        CIERRE: ['erp-badge--ok', 'bi-check2-all', 'Cierre'],
    };
    var ESTADO_TAREA_MAP = {
        PENDIENTE: ['', 'bi-hourglass-split', 'Por arrancar'], EN_PROCESO: ['erp-badge--pending', 'bi-play-circle', 'En marcha'],
        DETENIDO: ['erp-badge--danger', 'bi-pause-circle', 'Detenido'], COMPLETADO: ['erp-badge--ok', 'bi-check-circle-fill', 'Terminado'],
    };
    var MESES_PROYECTO = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];

    function escapeHtmlProyecto(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function fmtFechaProyecto(iso) {
        if (!iso) return '—';
        var parsed = new Date(iso + 'T00:00:00');
        if (isNaN(parsed.getTime())) return escapeHtmlProyecto(iso);
        return String(parsed.getDate()).padStart(2, '0') + ' ' + MESES_PROYECTO[parsed.getMonth()] + ' ' + parsed.getFullYear();
    }

    function fmtMonedaProyecto(value) {
        var n = parseFloat(value || 0);
        if (isNaN(n)) return '—';
        return '$ ' + n.toLocaleString('es-CO', { maximumFractionDigits: 0 });
    }

    function iniciales(nombre) {
        var partes = String(nombre || '?').trim().split(/\s+/);
        return ((partes[0] || '?')[0] + (partes.length > 1 ? partes[1][0] : '')).toUpperCase();
    }

    // Cliente bajo el nombre del proyecto: es lo primero que se pregunta ("¿de quién es?").
    function renderNombreProyecto(data, type, row) {
        var tipoHtml = row.tipo_servicio_display
            ? '<span class="erp-badge"><i class="bi bi-tag"></i>' + escapeHtmlProyecto(row.tipo_servicio_display) + '</span>' : '';
        var codigoHtml = row.codigo ? '<span class="font-monospace text-muted" style="font-size:.74rem">' + escapeHtmlProyecto(row.codigo) + '</span>' : '';
        var cliente = row.cliente_nombre ? '<div class="erp-party__meta mt-1"><i class="bi bi-person me-1"></i>' + escapeHtmlProyecto(row.cliente_nombre) + '</div>' : '';
        return '<div class="lh-sm"><div class="fw-semibold text-truncate" style="max-width:260px;" title="' + escapeHtmlProyecto(row.nombre) + '">' + escapeHtmlProyecto(row.nombre || '—') + '</div>' +
            '<div class="d-flex align-items-center gap-2 mt-1">' + codigoHtml + tipoHtml + '</div>' + cliente + '</div>';
    }

    function renderFaseProyecto(value) {
        var cfg = FASE_MAP[value] || ['', 'bi-question-circle', value || '—'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtmlProyecto(cfg[2]) + '</span>';
    }

    function renderEstadoTareaProyecto(value) {
        var cfg = ESTADO_TAREA_MAP[value] || ['', 'bi-question-circle', value || '—'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtmlProyecto(cfg[2]) + '</span>';
    }

    function renderAvanceProyecto(value) {
        var pct = Math.max(0, Math.min(100, parseFloat(value) || 0));
        var color = pct >= 80 ? 'var(--erp-ok)' : pct >= 40 ? '#d97706' : '#64748b';
        return '<div style="min-width:90px;line-height:1.2;"><div class="fw-semibold erp-num" style="font-size:.82rem;color:' + color + ';">' + pct + '%</div>' +
            '<div class="progress mt-1" style="height:6px;border-radius:3px;" role="progressbar" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100" aria-label="Avance del proyecto">' +
            '<div class="progress-bar" style="width:' + pct + '%;background:' + color + ';"></div></div></div>';
    }

    function renderResponsableProyecto(data, type, row) {
        var nombre = row.responsable_actual_nombre;
        if (!nombre) return '<span class="text-muted small">Sin responsable</span>';
        return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#6366f1;width:28px;height:28px;font-size:.65rem" aria-hidden="true">' + escapeHtmlProyecto(iniciales(nombre)) + '</span>' +
            '<span class="text-truncate small" style="max-width:130px;" title="' + escapeHtmlProyecto(nombre) + '">' + escapeHtmlProyecto(nombre) + '</span></div>';
    }

    function renderClienteProyecto(value) {
        if (!value) return '<span class="text-muted small">—</span>';
        return '<span class="text-truncate d-block small" style="max-width:145px;" title="' + escapeHtmlProyecto(value) + '">' + escapeHtmlProyecto(value) + '</span>';
    }

    function renderDocumentosProyecto(data, type, row) {
        var parts = [];
        if (row.factura_costo_numero) {
            parts.push('<span class="erp-badge" title="Factura de costo"><i class="bi bi-receipt"></i>' + escapeHtmlProyecto(row.factura_costo_numero) + '</span>');
        }
        if (row.cotizacion_numero) {
            parts.push('<span class="erp-badge erp-badge--info" title="Cotización de origen"><i class="bi bi-file-earmark-text"></i>' + escapeHtmlProyecto(row.cotizacion_numero) + '</span>');
        }
        if (!parts.length) return '<span class="text-muted small">—</span>';
        return '<div class="d-flex flex-column gap-1 align-items-start">' + parts.join('') + '</div>';
    }

    function renderPeriodoProyecto(data, type, row) {
        return '<div class="lh-sm small text-nowrap">' +
            '<div>Inicia ' + fmtFechaProyecto(row.fecha_inicio) + '</div>' +
            '<div class="text-muted">Termina ' + fmtFechaProyecto(row.fecha_fin_prevista) + '</div></div>';
    }

    function renderContratoProyecto(data, type, row) {
        var margen = parseFloat(row.margen_rentabilidad || 0);
        var cls = margen > 0 ? 'erp-badge--ok' : margen < 0 ? 'erp-badge--danger' : '';
        return '<div class="text-end lh-sm">' +
            '<div class="erp-money erp-num text-nowrap">' + fmtMonedaProyecto(row.valor_contrato_proyectado) + '</div>' +
            '<div class="mt-1"><span class="erp-badge ' + cls + '" title="Margen de rentabilidad"><i class="bi bi-graph-up"></i>' + margen.toFixed(1) + '%</span></div></div>';
    }

    function renderAccionesProyecto(data, type, row) {
        var empUuid = row.responsable_empleado_uuid || '';
        var empNombre = row.responsable_actual_nombre || '';
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-tareas-cortas" data-uuid="' + escapeHtmlProyecto(row.uuid) + '" data-emp-uuid="' + escapeHtmlProyecto(empUuid) + '" data-emp-nombre="' + escapeHtmlProyecto(empNombre) + '" title="Tareas cortas" aria-label="Tareas cortas"><i class="bi bi-list-task"></i></button>' +
            '<button type="button" class="btn btn-outline-secondary btn-edit-proyecto solo-admin" data-uuid="' + escapeHtmlProyecto(row.uuid) + '" title="Abrir proyecto" aria-label="Abrir proyecto"><i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn btn-outline-danger btn-delete-proyecto solo-admin" data-uuid="' + escapeHtmlProyecto(row.uuid) + '" title="Eliminar proyecto" aria-label="Eliminar proyecto"><i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    // El cliente ya se ve bajo el nombre; su columna (5) se conserva oculta para no mover los indices
    // de columna que usan los filtros del servidor.
    var PROYECTOS_COLUMNS = [
        { data: null, title: 'Proyecto', render: renderNombreProyecto },
        { data: 'fase_actual', title: 'Etapa', render: renderFaseProyecto },
        { data: 'estado_tarea', title: 'Estado', render: renderEstadoTareaProyecto },
        { data: 'porcentaje_avance', title: 'Avance', render: renderAvanceProyecto },
        { data: null, title: 'Responsable', render: renderResponsableProyecto },
        { data: 'cliente_nombre', title: 'Cliente', visible: false, render: renderClienteProyecto },
        { data: null, title: 'Documentos', orderable: false, searchable: false, render: renderDocumentosProyecto },
        { data: null, title: 'Plazo', orderable: false, searchable: false, render: renderPeriodoProyecto },
        { data: null, title: 'Contrato y margen', className: 'text-end', orderable: false, searchable: false, render: renderContratoProyecto },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAccionesProyecto },
    ];

    function initProyectosTabla() {
        if (_proyectosTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_PROYECTOS_SELECTOR, TABLA_PROYECTOS_URL, PROYECTOS_COLUMNS, {
            pageLength: 20,
            order: [],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid || ''; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-folder2-open"></i>' +
                '<strong>Aún no tienes proyectos</strong>' +
                'Crea el primero con el botón «Nuevo proyecto».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos proyectos con ese filtro</strong>' +
                'Prueba otra búsqueda o quita el filtro activo.</div>',
        });
        _proyectosTablaInicializada = true;
    }

    // ─── Filtros: etapa (columna 1, chips) y estado (columna 2, tarjetas) ─────────
    // Se combinan entre si. Las tarjetas se re-renderizan por HTMX: el filtro activo vive aqui y se repinta
    // tras cada swap.

    var ETIQUETA_ESTADO = { EN_PROCESO: 'En marcha', PENDIENTE: 'Por arrancar', COMPLETADO: 'Terminados' };
    var faseActiva = '';
    var estadoActivo = '';

    function pintarFiltros() {
        d.querySelectorAll('#proyectos-kpis-panel [data-estado-proy]').forEach(function (card) {
            var activa = card.dataset.estadoProy === estadoActivo;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        d.querySelectorAll('#filtros-fase-proyectos [data-fase]').forEach(function (b) {
            var activo = b.dataset.fase === faseActiva;
            b.classList.toggle('active', activo);
            b.classList.toggle('btn-dark', activo);
            b.classList.toggle('btn-outline-secondary', !activo);
        });
        var chip = d.getElementById('proyectos-filtro-chip');
        var hint = d.getElementById('proyectos-filtro-hint');
        var texto = d.getElementById('proyectos-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !estadoActivo);
            hint.classList.toggle('d-none', !!estadoActivo);
            if (estadoActivo) texto.textContent = 'Mostrando: ' + ETIQUETA_ESTADO[estadoActivo];
        }
    }

    function aplicarFiltros() {
        var F = w.Sintel.Core.DataTablesFactory;
        F.columnSearch(TABLA_PROYECTOS_SELECTOR, 1, faseActiva);
        F.columnSearch(TABLA_PROYECTOS_SELECTOR, 2, estadoActivo);
        pintarFiltros();
    }

    function initFiltrosFase() {
        const contenedor = d.getElementById('filtros-fase-proyectos');
        if (contenedor) {
            contenedor.addEventListener('click', (e) => {
                const btn = e.target.closest('[data-fase]');
                if (!btn) return;
                faseActiva = btn.getAttribute('data-fase') || '';
                aplicarFiltros();
            });
        }
        const panel = d.getElementById('proyectos-kpis-panel');
        if (panel) {
            panel.addEventListener('click', (e) => {
                const card = e.target.closest('[data-estado-proy]');
                if (!card) return;
                // Un segundo clic en la tarjeta activa quita el filtro.
                estadoActivo = card.dataset.estadoProy === estadoActivo ? '' : card.dataset.estadoProy;
                aplicarFiltros();
            });
        }
        d.body.addEventListener('htmx:afterSwap', (e) => {
            if (e.target && e.target.id === 'proyectos-kpis-panel') pintarFiltros();
        });
        const quitar = d.getElementById('proyectos-filtro-quitar');
        if (quitar) quitar.addEventListener('click', () => { estadoActivo = ''; aplicarFiltros(); });
    }

    // ─── Event Delegation (Editar / Eliminar / Tareas Cortas) ──────────────────

    function initListEvents() {
        d.body.addEventListener('click', async (e) => {
            // Tareas cortas: delegado por proyectos.nueva_tarea.list.js
            // (escucha .btn-tareas-cortas sobre document.body, no se toca aqui)

            // Toda la fila abre el proyecto (los botones siguen ahi para teclado y lectores).
            const fila = e.target.closest('#tabla-proyectos tbody tr');
            if (fila && fila.dataset.uuid && !e.target.closest('button, a')) {
                fila.querySelector('.btn-edit-proyecto')?.click();
                return;
            }

            // Editar
            const btnEdit = e.target.closest('#tabla-proyectos .btn-edit-proyecto');
            if (btnEdit) {
                e.preventDefault();
                e.stopPropagation();
                const uuid = btnEdit.getAttribute('data-uuid');
                if (!uuid) return;
                const orig = btnEdit.innerHTML;
                btnEdit.disabled = true;
                btnEdit.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    await htmx.ajax('GET', `/api/v1/proyectos/gestor-offcanvas/?uuid=${uuid}`, {
                        target: '#offcanvas-container-proyectos', swap: 'innerHTML'
                    });
                } catch (_) {
                    w.SintelFeedback?.error?.('Error al cargar el formulario de proyecto');
                } finally {
                    btnEdit.disabled = false;
                    btnEdit.innerHTML = orig;
                }
                return;
            }

            // Eliminar
            const btnDel = e.target.closest('#tabla-proyectos .btn-delete-proyecto');
            if (btnDel) {
                e.preventDefault();
                e.stopPropagation();
                const uuid = btnDel.getAttribute('data-uuid');
                if (!uuid) return;
                if (!(await w.UIManager?.confirm('¿Eliminar este proyecto? Esta acción no se puede deshacer.'))) return;
                const orig = btnDel.innerHTML;
                btnDel.disabled = true;
                btnDel.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    // T-9: delega a la SSoT de endpoints (proyectos.api.js).
                    const res = await w.proyectosAPI.delete(uuid);
                    if (res.ok) {
                        w.SintelFeedback?.success?.('Proyecto eliminado correctamente');
                        w.refreshProyectosTable?.();
                    } else {
                        w.UIManager?.handleError?.(res, MOD) || w.SintelFeedback?.error?.('Error al eliminar el proyecto');
                    }
                } catch (_) {
                    w.SintelFeedback?.error?.('Error al eliminar el proyecto');
                } finally {
                    btnDel.disabled = false;
                    btnDel.innerHTML = orig;
                }
                return;
            }
        });
    }

    // ─── Evento proyectoGuardado ───────────────────────────────────────────────

    function initEventListeners() {
        d.addEventListener('proyectoGuardado', () => {
            w.refreshProyectosTable?.();
        });
    }

    // Funcion global de refresco: recarga la tabla DataTables + dispara el
    // evento que el panel HTMX de KPIs escucha via
    // hx-trigger="load, proyecto-updated from:body".
    w.refreshProyectosTable = function () {
        if (w.Sintel && w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_PROYECTOS_SELECTOR);
        }
        d.body.dispatchEvent(new CustomEvent('proyecto-updated'));
    };

    function init() {
        initProyectosTabla();
        initListEvents();
        initFiltrosFase();
        initEventListeners();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    // API pública (compatibilidad con codigo existente que llama a estos metodos)
    w.ProyectosListModule = {
        init,
        refresh: () => w.refreshProyectosTable?.()
    };
    w.ProyectosModule = w.ProyectosModule || { refresh: () => w.refreshProyectosTable?.() };

})(window, document);
