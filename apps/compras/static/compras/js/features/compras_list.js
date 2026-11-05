/**
 * Feature: Listado de Ordenes de Compra v5.1.0
 * - Tabla "Ordenes de Compra" es DataTables 3.x (#tabla-ordenes-compra,
 *   mismo patron ya validado en Ventas/Bancos/Facturas/Clientes/Proveedores
 *   -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via
 *   ajax contra POST /api/v1/compras/dt/. OrdenCompraTable/OrdenCompraTableView
 *   (django-tables2) retirados; los KPIs siguen server-rendered via HTMX
 *   (kpis_compras.html).
 * - Tabla "Plantillas de Numeracion" (#tabla-plantillas-compra) tambien
 *   migrada a DataTables 3.x, poblada via ajax contra
 *   POST /api/v1/compras/plantillas/dt/ (PlantillaOrdenCompraViewSet.dt()).
 *   PlantillaOrdenCompraTable/PlantillaOrdenCompraTableView (django-tables2)
 *   retirados.
 * - Este archivo maneja: init de ambas tablas, acciones de fila
 *   (ver/editar/eliminar/cambiar estado, activar/desactivar plantilla), el
 *   formulario de "Nueva Plantilla", y el manejo de offcanvas.
 */
(function(w, d) {
    'use strict';

    // Namespace
    w.Sintel = w.Sintel || {};
    w.Sintel.Compras = w.Sintel.Compras || {};

    // ─── Modulo ComprasList ───────────────────────────────────────────────────

    const ComprasList = {
        refresh: function() {
            if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                w.Sintel.Core.DataTablesFactory.reload('#tabla-ordenes-compra');
            }
            // Los KPIs siguen server-rendered via HTMX (kpis_compras.html).
            d.body.dispatchEvent(new CustomEvent('compra-updated'));
        },

        reload: function() {
            this.refresh();
        },

        verDetalle: function(uuid) {
            const url = w.Sintel.Compras.API.endpoints.renderDetalle(uuid);
            if (w.htmx) {
                w.htmx.ajax('GET', url, { target: '#offcanvas-container-compras', swap: 'innerHTML' });
            } else {
                this.loadAndShowOffcanvas(url);
            }
        },

        editarCompra: function(uuid) {
            const url = w.Sintel.Compras.API.endpoints.renderEditar(uuid);
            if (w.htmx) {
                w.htmx.ajax('GET', url, { target: '#offcanvas-container-compras', swap: 'innerHTML' });
            } else {
                this.loadAndShowOffcanvas(url);
            }
        },

        eliminarCompra: async function(uuid) {
            const confirmed = await w.UIManager?.confirm(
                "¿Está seguro de eliminar esta orden de compra permanentemente? Esta acción solo se permite para órdenes en estado Borrador."
            );
            if (!confirmed) return;

            try {
                const response = await w.Sintel.Compras.API.eliminar(uuid);
                if (response.success || response.ok) {
                    w.UIManager?.notifySuccess("Orden de compra eliminada correctamente");
                    this.refresh();
                } else {
                    const msg = response.message || response.detail || "Error al eliminar la orden";
                    w.UIManager?.notifyError(msg);
                }
            } catch (error) {
                w.UIManager?.handleError(error);
            }
        },

        pagarCompra: async function(uuid) {
            const confirmed = await w.UIManager?.confirm(
                "¿Marcar esta orden como pagada por completo? Queda en $0 en Cuentas por Pagar; si luego llega el extracto del banco no se vuelve a descontar."
            );
            if (!confirmed) return;

            try {
                const response = await w.Sintel.Compras.API.registrarPago(uuid);
                if (response.success || response.ok) {
                    w.UIManager?.notifySuccess("Pago registrado: la orden quedó pagada");
                    this.refresh();
                } else {
                    w.UIManager?.notifyError(response.message || response.detail || "No se pudo registrar el pago");
                }
            } catch (error) {
                w.UIManager?.handleError(error);
            }
        },

        // Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md, opcion C): tarjeta "Pagos"
        // del detalle (#compra-pagos-card) -- Compras es la UNICA duena del pago de sus
        // facturas. La escritura real sigue en PagoFacturaService (sin duplicar esa logica).

        _mostrarErrorPago: function(card, mensaje) {
            const feedback = card && card.querySelector('#compra-pago-feedback');
            if (!feedback) return;
            feedback.textContent = mensaje;
            feedback.classList.remove('d-none');
        },

        abonarCompra: async function(card, boton, monto) {
            const uuid = card.getAttribute('data-compra-uuid');
            const feedback = card.querySelector('#compra-pago-feedback');
            if (feedback) feedback.classList.add('d-none');
            const textoOriginal = boton.innerHTML;
            boton.disabled = true;
            boton.innerHTML = '<i class="bi bi-hourglass-split me-1"></i>Procesando...';
            try {
                await w.Sintel.Compras.API.abonar(uuid, monto, '');
                w.UIManager?.notifySuccess('Pago registrado correctamente.');
                this.refresh();
                this.verDetalle(uuid);
            } catch (error) {
                boton.disabled = false;
                boton.innerHTML = textoOriginal;
                const detalle = error.data && (error.data.detail || error.data.monto || error.data.error);
                this._mostrarErrorPago(card, Array.isArray(detalle) ? detalle.join(' ') : (detalle || 'No se pudo registrar el pago.'));
            }
        },

        pagarCompletoDesdeDetalle: async function(card, boton) {
            const uuid = card.getAttribute('data-compra-uuid');
            const feedback = card.querySelector('#compra-pago-feedback');
            if (feedback) feedback.classList.add('d-none');
            const textoOriginal = boton.innerHTML;
            boton.disabled = true;
            boton.innerHTML = '<i class="bi bi-hourglass-split me-1"></i>Procesando...';
            try {
                await w.Sintel.Compras.API.registrarPago(uuid, '');
                w.UIManager?.notifySuccess('Pago registrado correctamente.');
                this.refresh();
                this.verDetalle(uuid);
            } catch (error) {
                boton.disabled = false;
                boton.innerHTML = textoOriginal;
                const detalle = error.data && (error.data.detail || error.data.error);
                this._mostrarErrorPago(card, Array.isArray(detalle) ? detalle.join(' ') : (detalle || 'No se pudo registrar el pago.'));
            }
        },

        loadAndShowOffcanvas: async function(url) {
            const container = d.querySelector("#offcanvas-container-compras");
            if (!container) return;

            try {
                const response = await fetch(url, {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' }
                });
                const html = await response.text();

                const existingOffcanvas = container.querySelector('.offcanvas');
                if (existingOffcanvas && w.bootstrap?.Offcanvas) {
                    const instance = w.bootstrap.Offcanvas.getInstance(existingOffcanvas);
                    if (instance) instance.hide();
                }

                container.innerHTML = html;

                setTimeout(() => {
                    const offcanvasEl = container.querySelector('.offcanvas');
                    if (!offcanvasEl) return;

                    try {
                        w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);

                        const formCompra = offcanvasEl.querySelector('#compra-crear-form') || offcanvasEl.querySelector('#compra-editar-form');
                        if (formCompra) {
                            d.body.dispatchEvent(new CustomEvent('compra-editor-init', { detail: { form: formCompra } }));
                        }
                    } catch (bootstrapError) {
                        console.error("[ComprasList] Error al inicializar Bootstrap Offcanvas:", bootstrapError);
                    }
                }, 10);
            } catch (error) {
                console.error("[ComprasList] Error cargando offcanvas:", error);
            }
        }
    };

    // ─── DataTables (tabla "Ordenes de Compra") ────────────────────────────

    var TABLA_ORDENES_SELECTOR = '#tabla-ordenes-compra';
    var TABLA_ORDENES_URL = '/api/v1/compras/dt/';
    var _ordenesTablaInicializada = false;

    // Un lenguaje por estado: color + icono + frase corta (igual en todos los modulos, ver erp-ui.css).
    var ESTADO_ORDEN = {
        BORRADOR: { clase: '', icono: 'bi-pencil-square', label: 'Borrador', ayuda: 'Aun no se envia a aprobacion' },
        PENDIENTE: { clase: 'erp-badge--pending', icono: 'bi-hourglass-split', label: 'Por aprobar', ayuda: 'Espera el visto bueno' },
        APROBADA: { clase: 'erp-badge--info', icono: 'bi-truck', label: 'Por recibir', ayuda: 'Aprobada: falta que llegue la mercancia' },
        PARCIAL: { clase: 'erp-badge--info', icono: 'bi-box-arrow-in-down', label: 'Recibida parcial', ayuda: 'Llego una parte de la mercancia' },
        RECIBIDA: { clase: 'erp-badge--ok', icono: 'bi-check-circle-fill', label: 'Recibida', ayuda: 'Toda la mercancia ya llego' },
        ANULADA: { clase: 'erp-badge--danger', icono: 'bi-x-circle-fill', label: 'Anulada', ayuda: 'No suma en los totales' },
    };
    var AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];

    function escapeHtmlOrden(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function inicialesOrden(nombre) {
        var partes = String(nombre || '?').split(/\s+/).filter(function (p) {
            return /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0));
        });
        return ((partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '')).toUpperCase();
    }

    function colorAvatarOrden(nombre) {
        var h = 0;
        String(nombre || '').split('').forEach(function (c) { h = (h * 31 + c.charCodeAt(0)) >>> 0; });
        return AVATAR_COLORES[h % AVATAR_COLORES.length];
    }

    function diasDesdeHoy(iso) {
        var f = new Date(iso + 'T00:00:00');
        if (isNaN(f.getTime())) return null;
        var hoy = new Date();
        hoy.setHours(0, 0, 0, 0);
        return Math.round((hoy - f) / 86400000);
    }

    function formatFechaOrden(iso) {
        if (!iso) return null;
        var parsed = new Date(iso + 'T00:00:00');
        if (isNaN(parsed.getTime())) return escapeHtmlOrden(iso);
        return parsed.toLocaleDateString('es-CO', { day: 'numeric', month: 'short', year: 'numeric' }).replace(/\./g, '');
    }

    function textoRelativoOrden(dias) {
        if (dias === null) return '';
        if (dias === 0) return 'hoy';
        if (dias === 1) return 'ayer';
        if (dias > 1 && dias < 30) return 'hace ' + dias + ' días';
        if (dias >= 30 && dias < 365) {
            var m = Math.floor(dias / 30);
            return 'hace ' + m + (m === 1 ? ' mes' : ' meses');
        }
        return '';
    }

    // La sede va bajo el numero de orden (la columna "Sede" queda oculta para dar aire a la tabla).
    function renderConsecutivo(value, type, row) {
        var sede = row && row.sede_nombre ? '<div class="erp-party__meta">' + escapeHtmlOrden(row.sede_nombre) + '</div>' : '';
        return '<div class="erp-date"><div class="fw-semibold erp-num">' + escapeHtmlOrden(value || '—') + '</div>' + sede + '</div>';
    }

    function renderFecha(value) {
        var f = formatFechaOrden(value);
        if (!f) return '<span class="text-muted">—</span>';
        var rel = textoRelativoOrden(diasDesdeHoy(value));
        return '<div class="erp-date"><div class="erp-date__main">' + f + '</div>' +
            (rel ? '<div class="erp-date__rel">' + escapeHtmlOrden(rel) + '</div>' : '') + '</div>';
    }

    // La entrega importa mientras la mercancia no ha llegado: si ya paso la fecha se avisa en rojo.
    function renderFechaEntrega(value, type, row) {
        if (!value) return '<span class="text-muted small" title="No se definio fecha de entrega">Sin fecha</span>';
        var f = formatFechaOrden(value);
        var abierta = row && (row.estado === 'APROBADA' || row.estado === 'PARCIAL');
        var dias = diasDesdeHoy(value);
        var nota = '';
        if (abierta && dias !== null) {
            if (dias > 0) nota = '<div class="erp-date__rel" style="color:var(--erp-danger);font-weight:600">atrasada ' + dias + (dias === 1 ? ' día' : ' días') + '</div>';
            else if (dias === 0) nota = '<div class="erp-date__rel" style="color:var(--erp-pending);font-weight:600">llega hoy</div>';
            else nota = '<div class="erp-date__rel">en ' + Math.abs(dias) + (dias === -1 ? ' día' : ' días') + '</div>';
        }
        return '<div class="erp-date"><div class="erp-date__main">' + f + '</div>' + nota + '</div>';
    }

    function renderProveedorOrden(data, type, row) {
        var nombre = row.proveedor_nombre || '—';
        var nit = row.proveedor_nit ? '<div class="erp-party__meta">NIT ' + escapeHtmlOrden(row.proveedor_nit) +
            (row.proyecto_nombre ? ' · <i class="bi bi-folder"></i> ' + escapeHtmlOrden(row.proyecto_nombre) : '') + '</div>' : '';
        return '<div class="erp-party">' +
            '<span class="erp-avatar" style="--avatar-bg:' + colorAvatarOrden(nombre) + '" aria-hidden="true">' + escapeHtmlOrden(inicialesOrden(nombre)) + '</span>' +
            '<div class="min-w-0" style="max-width:210px"><div class="erp-party__name text-truncate" title="' + escapeHtmlOrden(nombre) + '">' + escapeHtmlOrden(nombre) + '</div>' + nit + '</div></div>';
    }

    function renderProyectoOrden(data, type, row) {
        if (!row.proyecto_nombre) return '<span class="text-muted small" title="No esta asociada a un proyecto">—</span>';
        return '<span class="erp-badge"><i class="bi bi-folder"></i>' + escapeHtmlOrden(row.proyecto_nombre) + '</span>';
    }

    function renderTotalOrden(value) {
        var formatted = (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(value) : value;
        return '<div class="erp-money erp-num">' + formatted + '</div>';
    }

    function renderEstadoOrden(value) {
        var e = ESTADO_ORDEN[value] || { clase: '', icono: 'bi-dot', label: value, ayuda: '' };
        return '<span class="erp-badge ' + e.clase + '" title="' + escapeHtmlOrden(e.ayuda) + '"><i class="bi ' + e.icono + '"></i>' + escapeHtmlOrden(e.label) + '</span>';
    }

    function renderAccionesOrden(data, type, row) {
        var canEdit = row.estado === 'BORRADOR' || row.estado === 'PENDIENTE';
        var canDelete = row.estado === 'BORRADOR';
        var editCls = canEdit ? 'btn-outline-secondary' : 'btn-light disabled';
        var deleteCls = canDelete ? 'btn-outline-danger' : 'btn-light disabled';
        var editTitle = canEdit ? 'Editar' : 'Solo se edita en borrador o pendiente';
        var deleteTitle = canDelete ? 'Eliminar' : 'Solo se elimina un borrador';
        // Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md, opcion A): el
        // boton "Pagar" de aqui duplicaba Abonar/Pagar completamente, que ya vive
        // en Facturas -- se quita de la lista; el detalle de la orden (ver
        // offcanvas_detalle_compras.html) ya muestra el estado de pago de solo
        // lectura con un enlace a gestionarlo desde Facturas.
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-view-compra" data-uuid="' + escapeHtmlOrden(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
            '<button type="button" class="btn ' + editCls + ' btn-edit-compra" data-uuid="' + escapeHtmlOrden(row.uuid) + '" title="' + editTitle + '" aria-label="Editar"><i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn ' + deleteCls + ' btn-delete-compra" data-uuid="' + escapeHtmlOrden(row.uuid) + '" title="' + deleteTitle + '" aria-label="Eliminar"><i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    var ORDENES_COLUMNS = [
        { data: 'consecutivo', title: 'Orden', className: 'text-start', render: renderConsecutivo },
        { data: 'fecha', title: 'Fecha', className: 'text-nowrap', render: renderFecha },
        { data: 'fecha_entrega', title: 'Entrega', className: 'text-nowrap', render: renderFechaEntrega },
        { data: null, title: 'Proveedor', render: renderProveedorOrden },
        { data: null, title: 'Proyecto', orderable: false, searchable: false, visible: false, render: renderProyectoOrden },
        { data: 'sede_nombre', title: 'Sede', visible: false },
        { data: 'total', title: 'Total', className: 'text-end', render: function (v) { return renderTotalOrden(v); } },
        { data: 'estado', title: 'Estado', render: renderEstadoOrden },
        { data: 'requisiciones_origen', title: 'Requisiciones', orderable: false, searchable: false, className: 'small text-nowrap', render: function (v) { return v ? escapeHtmlOrden(v) : '<span class="text-muted">—</span>'; } },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAccionesOrden },
    ];

    // Filtro por estado desde las tarjetas (columna 7 = estado, ver OrdenCompraViewSet.dt()).
    // Las tarjetas se re-renderizan por HTMX: el estado activo vive aqui y se repinta tras cada swap.
    var estadoActivoOrden = '';

    function pintarFiltroOrden() {
        d.querySelectorAll('#compras-kpis-panel [data-estado]').forEach(function (card) {
            var activa = card.dataset.estado === estadoActivoOrden;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        var chip = d.getElementById('compras-filtro-chip');
        var hint = d.getElementById('compras-filtro-hint');
        var texto = d.getElementById('compras-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !estadoActivoOrden);
            hint.classList.toggle('d-none', !!estadoActivoOrden);
            if (estadoActivoOrden) texto.textContent = 'Mostrando: ' + (ESTADO_ORDEN[estadoActivoOrden] || {}).label;
        }
    }

    function filtrarOrdenesPorEstado(estado) {
        estadoActivoOrden = estado || '';
        w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_ORDENES_SELECTOR, 7, estadoActivoOrden);
        pintarFiltroOrden();
    }

    function bindFiltroEstadoOrden() {
        var panel = d.getElementById('compras-kpis-panel');
        if (panel) {
            panel.addEventListener('click', function (ev) {
                var card = ev.target.closest('[data-estado]');
                if (!card) return;
                // Un segundo clic en la tarjeta activa quita el filtro.
                filtrarOrdenesPorEstado(card.dataset.estado === estadoActivoOrden ? '' : card.dataset.estado);
            });
        }
        d.body.addEventListener('htmx:afterSwap', function (ev) {
            if (ev.target && ev.target.id === 'compras-kpis-panel') pintarFiltroOrden();
        });
        var quitar = d.getElementById('compras-filtro-quitar');
        if (quitar) quitar.addEventListener('click', function () { filtrarOrdenesPorEstado(''); });
    }

    function initOrdenesTabla() {
        if (_ordenesTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_ORDENES_SELECTOR, TABLA_ORDENES_URL, ORDENES_COLUMNS, {
            pageLength: 20,
            order: [[1, 'desc']],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-bag-plus"></i>' +
                '<strong>Aún no hay órdenes de compra</strong>' +
                'Crea la primera con el botón «Nueva orden».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos órdenes con ese filtro</strong>' +
                'Prueba otra búsqueda o quita el filtro activo.</div>',
        });
        bindFiltroEstadoOrden();
        _ordenesTablaInicializada = true;
    }

    // ─── DataTables (tabla "Plantillas de Numeracion") ──────────────────────

    var TABLA_PLANTILLAS_SELECTOR = '#tabla-plantillas-compra';
    var TABLA_PLANTILLAS_URL = '/api/v1/compras/plantillas/dt/';
    var _plantillasTablaInicializada = false;

    function renderPrefijoPlantilla(value) {
        return value ? '<span class="font-monospace">' + escapeHtmlOrden(value) + '</span>' : '<span class="text-muted small">Sin prefijo</span>';
    }

    function renderNombrePlantilla(value) {
        return '<span class="fw-semibold">' + escapeHtmlOrden(value || '—') + '</span>';
    }

    function renderRangoPlantilla(data, type, row) {
        return '<span class="erp-num small">' + escapeHtmlOrden(row.rango_desde) + ' a ' + escapeHtmlOrden(row.rango_hasta) + '</span>';
    }

    function renderSiguientePlantilla(data, type, row) {
        var pref = row.prefijo ? escapeHtmlOrden(row.prefijo) + '-' : '';
        return '<span class="font-monospace fw-semibold">' + pref + escapeHtmlOrden(row.consecutivo_actual) + '</span>';
    }

    var TIPO_DOCUMENTO_LABELS_PLANTILLA = {
        ORDEN_COMPRA: 'Órdenes de compra',
        REQUISICION: 'Requisiciones',
    };

    function renderTipoDocumentoPlantilla(value) {
        var label = TIPO_DOCUMENTO_LABELS_PLANTILLA[value] || value;
        return '<span class="erp-badge erp-badge--info"><i class="bi bi-journals"></i>' + escapeHtmlOrden(label) + '</span>';
    }

    function renderVigentePlantilla(value) {
        if (value) {
            return '<span class="erp-badge erp-badge--ok" title="Es la que se usa al crear documentos nuevos"><i class="bi bi-check-circle-fill"></i>Vigente</span>';
        }
        return '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactiva</span>';
    }

    function renderAccionesPlantilla(data, type, row) {
        var toggleLabel = row.vigente ? 'Desactivar' : 'Activar';
        var toggleIcon = row.vigente ? 'bi-toggle2-off' : 'bi-toggle2-on';
        var toggleCls = row.vigente ? 'btn-outline-secondary' : 'btn-outline-success';
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-editar-plantilla" data-uuid="' + escapeHtmlOrden(row.uuid) + '" title="Editar" aria-label="Editar plantilla">' +
            '<i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn ' + toggleCls + ' btn-toggle-plantilla" data-uuid="' + escapeHtmlOrden(row.uuid) +
            '" data-vigente="' + (row.vigente ? 'true' : 'false') + '" title="' + toggleLabel + '" aria-label="' + toggleLabel + ' plantilla"><i class="bi ' + toggleIcon + '"></i></button>' +
            '</div>';
    }

    var PLANTILLAS_COLUMNS = [
        { data: 'nombre', title: 'Nombre', render: function (v) { return renderNombrePlantilla(v); } },
        { data: 'tipo_documento', title: 'Para', render: function (v) { return renderTipoDocumentoPlantilla(v); } },
        { data: 'prefijo', title: 'Prefijo', render: function (v) { return renderPrefijoPlantilla(v); } },
        { data: null, title: 'Rango', orderable: false, render: renderRangoPlantilla },
        { data: 'consecutivo_actual', title: 'Siguiente número', render: renderSiguientePlantilla },
        { data: 'vigente', title: 'Estado', render: function (v) { return renderVigentePlantilla(v); } },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAccionesPlantilla },
    ];

    function initPlantillasTabla() {
        if (_plantillasTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_PLANTILLAS_SELECTOR, TABLA_PLANTILLAS_URL, PLANTILLAS_COLUMNS, {
            pageLength: 20,
            order: [[5, 'desc']],
            emptyTable: '<div class="erp-empty"><i class="bi bi-journals"></i>' +
                '<strong>Aún no hay plantillas de numeración</strong>' +
                'Crea la primera con «Nueva plantilla».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos plantillas con esa búsqueda</strong>' +
                'Prueba otro nombre.</div>',
        });
        _plantillasTablaInicializada = true;
    }

    // ─── Event Delegation (Acciones de la Grilla y Acciones de Estado en Detalle) ────
    // Los botones son render-eados por compras_list.js (renderAccionesOrden,
    // ver DataTables abajo) y conservan las mismas clases/data-uuid que
    // antes. Se ancla a document.body (persistente, la tabla DataTables se
    // recrea via ajax.reload(), nunca via innerHTML swap del contenedor).

    function initListEvents() {
        {
            d.body.addEventListener('click', async (e) => {
                const btnView = e.target.closest('.btn-view-compra');
                const btnEdit = e.target.closest('.btn-edit-compra');
                const btnDel = e.target.closest('.btn-delete-compra');

                if (btnView) {
                    e.preventDefault();
                    e.stopPropagation();
                    const uuid = btnView.getAttribute('data-uuid');
                    if (uuid) ComprasList.verDetalle(uuid);
                    return;
                }

                if (btnEdit) {
                    e.preventDefault();
                    e.stopPropagation();
                    if (btnEdit.classList.contains('disabled')) return;
                    const uuid = btnEdit.getAttribute('data-uuid');
                    if (uuid) ComprasList.editarCompra(uuid);
                    return;
                }

                const btnPagar = e.target.closest('.btn-pagar-compra');
                if (btnPagar) {
                    e.preventDefault();
                    e.stopPropagation();
                    const uuid = btnPagar.getAttribute('data-uuid');
                    if (uuid) ComprasList.pagarCompra(uuid);
                    return;
                }

                // Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md, opcion C): tarjeta
                // "Pagos" del detalle (#compra-pagos-card, ver offcanvas_detalle_compras.html) --
                // Compras es la UNICA duena del pago de sus facturas (antes vivia en Facturas).
                const btnAbonar = e.target.closest('#btn-compra-abonar');
                if (btnAbonar) {
                    e.preventDefault();
                    e.stopPropagation();
                    const card = btnAbonar.closest('#compra-pagos-card');
                    const montoInput = card && card.querySelector('#compra-pago-monto');
                    const monto = montoInput ? montoInput.value : '';
                    if (!monto || parseFloat(monto) <= 0) {
                        ComprasList._mostrarErrorPago(card, 'Indique un monto mayor a cero.');
                        return;
                    }
                    ComprasList.abonarCompra(card, btnAbonar, monto);
                    return;
                }

                const btnPagarCompleto = e.target.closest('#btn-compra-pagar-completo');
                if (btnPagarCompleto) {
                    e.preventDefault();
                    e.stopPropagation();
                    const card = btnPagarCompleto.closest('#compra-pagos-card');
                    const confirmed = await w.UIManager?.confirm(
                        '¿Liquidar el saldo pendiente de esta factura por completo?'
                    );
                    if (!confirmed) return;
                    ComprasList.pagarCompletoDesdeDetalle(card, btnPagarCompleto);
                    return;
                }

                if (btnDel) {
                    e.preventDefault();
                    e.stopPropagation();
                    if (btnDel.classList.contains('disabled')) return;
                    const uuid = btnDel.getAttribute('data-uuid');
                    if (uuid) ComprasList.eliminarCompra(uuid);
                    return;
                }

                // Toda la fila abre el detalle (los botones siguen ahi para teclado y lectores).
                const fila = e.target.closest('#tabla-ordenes-compra tbody tr');
                if (fila && fila.dataset.uuid && !e.target.closest('button, a')) {
                    ComprasList.verDetalle(fila.dataset.uuid);
                }
            });
        }

        // CO-1 (2026-09-12): editar/activar/desactivar plantilla desde la
        // fila. DataTables no pasa por HTMX en el swap de <tbody> -- el
        // boton "Editar" ya no puede ser un hx-get declarativo (tables.py
        // lo tenia asi, htmx.process() nunca corre sobre filas inyectadas
        // por ajax.reload()), se dispara con htmx.ajax() manual. Delegado
        // sobre document.body (persistente -- la tabla se recrea via
        // ajax.reload(), nunca via innerHTML swap de un contenedor).
        d.body.addEventListener('click', async (e) => {
            if (!e.target.closest(TABLA_PLANTILLAS_SELECTOR)) return;

            const btnEditar = e.target.closest('.btn-editar-plantilla');
            if (btnEditar) {
                e.preventDefault();
                e.stopPropagation();
                const uuid = btnEditar.getAttribute('data-uuid');
                if (uuid && w.htmx) {
                    w.htmx.ajax('GET', `/api/v1/compras/plantillas/render-offcanvas/editar/?uuid=${uuid}`, {
                        target: '#offcanvas-container-plantillas', swap: 'innerHTML',
                    });
                }
                return;
            }

            const btnToggle = e.target.closest('.btn-toggle-plantilla');
            if (btnToggle) {
                e.preventDefault();
                e.stopPropagation();

                const uuid = btnToggle.getAttribute('data-uuid');
                const vigenteActual = btnToggle.getAttribute('data-vigente') === 'true';
                const nuevoVigente = !vigenteActual;
                const accionLabel = nuevoVigente ? 'activar' : 'desactivar';
                if (!uuid) return;

                const confirmed = await w.UIManager?.confirm(`¿Está seguro de ${accionLabel} esta plantilla?`);
                if (!confirmed) return;

                btnToggle.disabled = true;
                try {
                    await w.Sintel.Compras.API.plantillas.update(uuid, { vigente: nuevoVigente });
                    w.UIManager?.notifySuccess(`Plantilla ${nuevoVigente ? 'activada' : 'desactivada'} correctamente`);
                    d.body.dispatchEvent(new CustomEvent('plantilla-changed'));
                } catch (error) {
                    btnToggle.disabled = false;
                    w.UIManager?.handleError(error);
                }
            }
        });

        // 'plantilla-changed' lo dispara tanto el toggle de arriba como el
        // formulario de creacion/edicion (mas abajo) -- antes disparaba el
        // hx-trigger del panel HTMX retirado; ahora recarga la tabla directo.
        // El detalle de items cambio (cantidad, valor, filas sincronizadas): el monto que
        // consume cada requisicion de una orden nueva se recalcula en vivo.
        d.body.addEventListener('compras:totales', function (ev) {
            const widget = ev.target.querySelector && ev.target.querySelector('#compra-requisicion-widget');
            if (widget && !widget.getAttribute('data-compra-uuid')) renderRequisicionesPendientes(widget);
        });

        d.body.addEventListener('plantilla-changed', function () {
            if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                w.Sintel.Core.DataTablesFactory.reload(TABLA_PLANTILLAS_SELECTOR);
            }
        });

        // Delegacion para los botones de cambiar de estado en el Offcanvas de Detalle
        const container = d.querySelector('#offcanvas-container-compras');
        if (container) {
            container.addEventListener('click', async (e) => {
                const btnEstado = e.target.closest('.btn-cambiar-estado');
                if (btnEstado) {
                    e.preventDefault();
                    e.stopPropagation();
                    const uuid = btnEstado.getAttribute('data-uuid');
                    const nuevoEstado = btnEstado.getAttribute('data-estado');
                    if (!uuid || !nuevoEstado) return;

                    const confirmed = await w.UIManager?.confirm(`¿Está seguro de cambiar el estado de esta orden a ${nuevoEstado}?`);
                    if (!confirmed) return;

                    try {
                        const response = await w.Sintel.Compras.API.cambiarEstado(uuid, nuevoEstado);
                        if (response.uuid) {
                            w.UIManager?.notifySuccess(`Estado cambiado a ${nuevoEstado} correctamente`);

                            const offcanvasEl = container.querySelector('.offcanvas');
                            if (offcanvasEl && w.bootstrap?.Offcanvas) {
                                const instance = w.bootstrap.Offcanvas.getInstance(offcanvasEl);
                                if (instance) instance.hide();
                            }

                            ComprasList.refresh();
                        } else {
                            w.UIManager?.notifyError("Error al cambiar el estado");
                        }
                    } catch (error) {
                        w.UIManager?.handleError(error);
                    }
                    return;
                }

                // ── Vincular Requisicion existente (adicional a las ya    ──
                // exigidas al crear la Orden). Busqueda client-side sobre el
                // listado de "disponibles-para-orden" (con saldo real via
                // ProcurementBudgetControlService) -- mismo criterio de
                // seleccion EXPLICITA (nunca auto-match) que Facturas.
                const reqWidget = e.target.closest('#compra-requisicion-widget');
                if (reqWidget) {
                    if (e.target.closest('[data-compra-requisicion-action="mostrar-buscador"]')) {
                        mostrarBuscadorRequisicion(reqWidget);
                        return;
                    }

                    // Quitar una requisicion PENDIENTE (modo creacion, aun sin
                    // guardar la Orden) -- solo local, nunca llama al backend.
                    const btnQuitarPendienteReq = e.target.closest('[data-compra-requisicion-action="quitar-pendiente"]');
                    if (btnQuitarPendienteReq) {
                        const requisicionUuid = btnQuitarPendienteReq.getAttribute('data-requisicion-uuid');
                        reqWidget._requisicionesPendientes = (reqWidget._requisicionesPendientes || [])
                            .filter((r) => r.uuid !== requisicionUuid);
                        renderRequisicionesPendientes(reqWidget);
                        // Contraparte de la sincronizacion automatica: quita del
                        // Detalle de Items solo las filas que vinieron de esta
                        // requisicion (nunca las cargadas a mano).
                        const formReq = reqWidget.closest('form');
                        if (formReq) w.Sintel.Compras.Editor?.quitarItemsDeRequisicion(formReq, requisicionUuid);
                        return;
                    }

                    const btnQuitarReq = e.target.closest('[data-compra-requisicion-action="quitar"]');
                    if (btnQuitarReq) {
                        const requisicionUuid = btnQuitarReq.getAttribute('data-requisicion-uuid');
                        const requisicionNumero = btnQuitarReq.getAttribute('data-requisicion-numero') || '';
                        if (!w.confirm('Quitar la requisicion ' + requisicionNumero + ' de esta Orden de Compra?')) return;
                        const compraUuidReq = reqWidget.getAttribute('data-compra-uuid');
                        btnQuitarReq.disabled = true;
                        w.Sintel.Compras.API.desvincularRequisicion(compraUuidReq, requisicionUuid).then(() => {
                            w.UIManager?.notifySuccess('Requisicion desvinculada.');
                            _cerrarOffcanvasCompraDesde(reqWidget);
                            ComprasList.refresh();
                        }).catch((err) => {
                            btnQuitarReq.disabled = false;
                            const msg = (err.data && (err.data.message || err.data.detail)) || 'No se pudo quitar la requisicion.';
                            w.UIManager?.notifyError(msg);
                        });
                        return;
                    }

                    if (e.target.closest('#compra-requisicion-cancelar-confirm')) {
                        renderResultadosRequisicion(reqWidget, reqWidget.querySelector('#compra-requisicion-buscar-input')?.value || '');
                        return;
                    }

                    if (e.target.closest('#compra-requisicion-confirmar')) {
                        guardarVinculoRequisicion(reqWidget);
                        return;
                    }

                    const btnSeleccionarReq = e.target.closest('[data-requisicion-uuid]:not([data-compra-requisicion-action])');
                    if (btnSeleccionarReq) {
                        seleccionarRequisicionCompra(
                            reqWidget,
                            btnSeleccionarReq.getAttribute('data-requisicion-uuid'),
                            btnSeleccionarReq.getAttribute('data-requisicion-numero'),
                            btnSeleccionarReq.getAttribute('data-requisicion-saldo'),
                        );
                        return;
                    }
                    return;
                }

                // ── Vincular Factura existente (FACTURAS-VENTAS-COMPRAS-01) ──
                // Busqueda + seleccion EXPLICITA (nunca auto-match/auto-assign).
                const widget = e.target.closest('#compra-factura-widget');
                if (!widget) return;

                if (e.target.closest('[data-compra-factura-action="mostrar-buscador"]')) {
                    mostrarBuscadorCompra(widget);
                    return;
                }

                // Quitar la factura pendiente (modo creacion, aun sin
                // guardar) -- ver guardarAsociacionCompra().
                if (e.target.closest('[data-compra-factura-action="quitar-pendiente"]')) {
                    delete widget.dataset.facturaPendienteUuid;
                    delete widget.dataset.facturaPendienteNumero;
                    const asociadaDiv = widget.querySelector('#compra-factura-asociada');
                    if (asociadaDiv) { asociadaDiv.classList.add('d-none'); asociadaDiv.innerHTML = ''; }
                    mostrarBuscadorCompra(widget);
                    return;
                }

                // "Cambiar factura": PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS Fase
                // 16 -- flujo explicito Desvincular -> seleccionar nueva ->
                // vincular, nunca un PATCH silencioso sobre factura_asociada.
                // Se desvincula primero (el backend bloquea con 409 si ya hay
                // pagos aplicados) y solo si eso funciona se abre el buscador.
                const btnCambiar = e.target.closest('[data-compra-factura-action="cambiar"]');
                if (btnCambiar) {
                    if (!w.confirm('Esto quitara el vinculo con la factura actual. Deseas continuar?')) return;
                    btnCambiar.disabled = true;
                    const compraUuid = widget.getAttribute('data-compra-uuid');
                    w.Sintel.Compras.API.desvincularFactura(compraUuid).then(() => {
                        w.UIManager?.notifySuccess('Factura desvinculada.');
                        mostrarBuscadorCompra(widget);
                        ComprasList.refresh();
                    }).catch((err) => {
                        btnCambiar.disabled = false;
                        const msg = (err.data && (err.data.message || err.data.detail)) || 'No se pudo desvincular la factura.';
                        w.UIManager?.notifyError(msg);
                    });
                    return;
                }

                const btnSeleccionar = e.target.closest('[data-factura-uuid]');
                if (btnSeleccionar) {
                    seleccionarFacturaCompra(
                        widget,
                        btnSeleccionar.getAttribute('data-factura-uuid'),
                        btnSeleccionar.getAttribute('data-factura-numero'),
                    );
                    return;
                }

                if (e.target.closest('#compra-factura-cancelar-confirm')) {
                    buscarFacturasCompra(widget, widget.querySelector('#compra-factura-buscar-input')?.value || '');
                    return;
                }

                if (e.target.closest('#compra-factura-confirmar')) {
                    guardarAsociacionCompra(widget, container);
                }
            });

            container.addEventListener('input', (e) => {
                const reqInput = e.target.closest('#compra-requisicion-buscar-input');
                if (reqInput) {
                    // Filtro client-side sobre el cache ya cargado -- sin
                    // round-trip por tecla, el dataset es chico (requisiciones
                    // con saldo disponible de la empresa).
                    const reqWidget = reqInput.closest('#compra-requisicion-widget');
                    renderResultadosRequisicion(reqWidget, reqInput.value);
                }
            });

            let debounceIdCompraFactura = null;
            container.addEventListener('input', (e) => {
                const input = e.target.closest('#compra-factura-buscar-input');
                if (!input) return;
                const widget = input.closest('#compra-factura-widget');
                clearTimeout(debounceIdCompraFactura);
                debounceIdCompraFactura = setTimeout(() => buscarFacturasCompra(widget, input.value), 350);
            });
        }
    }

    // ─── Vincular Requisicion existente ────────────────────────────────────

    function mostrarBuscadorRequisicion(widget) {
        const panel = widget.querySelector('#compra-requisicion-buscador-panel');
        if (panel) panel.classList.remove('d-none');
        const input = widget.querySelector('#compra-requisicion-buscar-input');
        if (input) input.focus();
        if (!widget._requisicionesDisponiblesCache) {
            cargarRequisicionesDisponibles(widget);
        }
    }

    function cargarRequisicionesDisponibles(widget) {
        const resultados = widget.querySelector('#compra-requisicion-buscar-resultados');
        if (resultados) resultados.innerHTML = '<div class="text-muted p-2"><i class="bi bi-arrow-repeat"></i> Cargando requisiciones disponibles...</div>';
        w.Sintel.Compras.API.requisiciones.disponiblesParaOrden().then((items) => {
            widget._requisicionesDisponiblesCache = items || [];
            renderResultadosRequisicion(widget, widget.querySelector('#compra-requisicion-buscar-input')?.value || '');
        }).catch(() => {
            if (resultados) resultados.innerHTML = '<div class="text-danger p-2">Error al cargar requisiciones disponibles.</div>';
        });
    }

    function renderResultadosRequisicion(widget, q) {
        const resultados = widget.querySelector('#compra-requisicion-buscar-resultados');
        if (!resultados) return;
        const cache = widget._requisicionesDisponiblesCache;
        if (!cache) {
            // Todavia no ha terminado la primera carga.
            return;
        }
        // Modo creacion (pendientes locales): nunca ofrecer de nuevo una
        // requisicion ya agregada -- evita duplicarla en la misma Orden
        // antes incluso de guardarla.
        const pendientesUuids = (widget._requisicionesPendientes || []).map((r) => r.uuid);
        let items = cache.filter((r) => pendientesUuids.indexOf(r.uuid) === -1);

        q = (q || '').trim().toLowerCase();
        if (q) items = items.filter((r) => (r.numero_documento || '').toLowerCase().includes(q));

        if (!items.length) {
            resultados.innerHTML = '<div class="text-muted p-2">' +
                (cache.length ? 'Sin resultados.' : 'No hay requisiciones disponibles con saldo.') +
                '</div>';
            return;
        }
        resultados.innerHTML = items.map((r) => `
            <div class="d-flex align-items-center justify-content-between border-bottom py-2 px-1">
              <div>
                <div class="fw-semibold">${r.numero_documento}</div>
                <div class="text-muted" style="font-size:0.78rem;">Saldo disponible: ${_fmtMoneyCompra(r.saldo)}</div>
              </div>
              <button type="button" class="btn btn-sm btn-primary flex-shrink-0"
                      data-requisicion-uuid="${r.uuid}" data-requisicion-numero="${r.numero_documento}" data-requisicion-saldo="${r.saldo}">
                Seleccionar
              </button>
            </div>
        `).join('');
    }

    function seleccionarRequisicionCompra(widget, requisicionUuid, requisicionNumero, requisicionSaldo) {
        const resultados = widget.querySelector('#compra-requisicion-buscar-resultados');
        if (!resultados) return;
        resultados.innerHTML = `
            <div class="alert alert-warning p-2 small mb-0">
              Vincular la requisicion <strong>${requisicionNumero}</strong> a esta Orden de Compra?
              <div class="mt-2 d-flex gap-2">
                <button type="button" class="btn btn-success btn-sm" id="compra-requisicion-confirmar"
                        data-requisicion-uuid-confirm="${requisicionUuid}"
                        data-requisicion-numero-confirm="${requisicionNumero}"
                        data-requisicion-saldo-confirm="${requisicionSaldo || 0}">Vincular</button>
                <button type="button" class="btn btn-secondary btn-sm" id="compra-requisicion-cancelar-confirm">Cancelar</button>
              </div>
            </div>
        `;
    }

    function _fmtMoneyCompra(value) {
        const n = parseFloat(value) || 0;
        return (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(n) : ('$' + n.toLocaleString('es-CO'));
    }

    // Monto que el backend asignara a cada requisicion pendiente: el total de las lineas del
    // detalle que vienen de ella (data-requisicion-uuid); lo que la orden agrega sin requisicion
    // de origen se reparte en proporcion a los saldos (mismo criterio que RequisicionConsumoService).
    function _montosAsignadosPendientes(widget, pendientes) {
        const form = widget.closest('form');
        const montos = {};
        pendientes.forEach((r) => { montos[r.uuid] = 0; });
        let sinOrigen = 0;
        if (form) {
            form.querySelectorAll('.item-row').forEach((row) => {
                const total = parseFloat(row.querySelector('.item-total')?.value) || 0;
                const origen = row.dataset.requisicionUuid;
                if (origen && origen in montos) montos[origen] += total;
                else sinOrigen += total;
            });
        }
        const base = pendientes.reduce((acc, r) => acc + (parseFloat(r.saldo) || 0), 0);
        if (sinOrigen > 0 && pendientes.length) {
            pendientes.forEach((r) => {
                montos[r.uuid] += base > 0 ? sinOrigen * (parseFloat(r.saldo) || 0) / base : sinOrigen / pendientes.length;
            });
        }
        return montos;
    }

    // Modo creacion: renderiza la lista de requisiciones PENDIENTES (aun no
    // guardadas) -- mismo widget que usa la Orden ya existente, pero sin
    // tocar el backend hasta handleFormSubmit() (compras_editor.js).
    function renderRequisicionesPendientes(widget) {
        const lista = widget.querySelector('#compra-requisicion-lista');
        const totalEl = widget.querySelector('#compra-requisicion-total-seleccionado');
        if (!lista) return;
        const pendientes = widget._requisicionesPendientes || [];
        const montos = _montosAsignadosPendientes(widget, pendientes);

        if (!pendientes.length) {
            lista.innerHTML = '<div class="text-muted small mb-2">Sin requisiciones agregadas.</div>';
        } else {
            lista.innerHTML = pendientes.map((r) => `
                <div class="d-flex align-items-center justify-content-between border rounded p-2 mb-2">
                  <div>
                    <div class="fw-semibold">${r.numero}</div>
                    <div class="text-muted small">Monto asignado: ${_fmtMoneyCompra(montos[r.uuid])} de ${_fmtMoneyCompra(r.saldo)} disponibles</div>
                    ${montos[r.uuid] > (parseFloat(r.saldo) || 0) + 0.005
                        ? '<div class="text-danger small">Excede el saldo de la requisicion: baja la cantidad o el valor de sus lineas.</div>' : ''}
                  </div>
                  <button type="button" class="btn btn-outline-danger btn-sm" data-compra-requisicion-action="quitar-pendiente" data-requisicion-uuid="${r.uuid}">
                    <i class="bi bi-x-lg"></i>
                  </button>
                </div>
            `).join('');
        }

        if (totalEl) {
            const total = pendientes.reduce((acc, r) => acc + (montos[r.uuid] || 0), 0);
            totalEl.textContent = 'Total asignado a las requisiciones: ' + _fmtMoneyCompra(total);
        }
    }

    function _cerrarOffcanvasCompraDesde(el) {
        // No re-renderizar el offcanvas ABIERTO in-place (via htmx swap):
        // Bootstrap mantiene su propia instancia (backdrop, focus trap)
        // sobre el nodo .offcanvas actual -- reemplazar ese DOM mientras
        // sigue "shown" deja handlers internos de Bootstrap apuntando a
        // nodos ya removidos (bug real encontrado en vivo: TypeError
        // "Cannot read properties of null (reading 'classList')" dentro de
        // bootstrap.bundle.min.js). Mismo patron ya usado por
        // guardarAsociacionCompra() para Facturas: cerrar limpio via la
        // API de Bootstrap y refrescar solo la grilla.
        const offcanvasEl = el.closest('.offcanvas');
        if (offcanvasEl && w.bootstrap?.Offcanvas) {
            const instance = w.bootstrap.Offcanvas.getInstance(offcanvasEl);
            if (instance) instance.hide();
        }
    }

    function guardarVinculoRequisicion(widget) {
        const btn = widget.querySelector('#compra-requisicion-confirmar');
        if (!btn) return;
        const requisicionUuid = btn.getAttribute('data-requisicion-uuid-confirm');
        const requisicionNumero = btn.getAttribute('data-requisicion-numero-confirm') || '';
        const requisicionSaldo = btn.getAttribute('data-requisicion-saldo-confirm') || '0';
        const compraUuid = widget.getAttribute('data-compra-uuid');

        // Formulario "Nueva Orden de Compra": la Orden aun no existe --
        // se acumula localmente (nunca duplicada, ya excluida de la
        // busqueda en renderResultadosRequisicion) y se envia junto con el
        // resto del formulario al crear (handleFormSubmit en
        // compras_editor.js).
        if (!compraUuid) {
            widget._requisicionesPendientes = widget._requisicionesPendientes || [];
            widget._requisicionesPendientes.push({ uuid: requisicionUuid, numero: requisicionNumero, saldo: requisicionSaldo });
            renderRequisicionesPendientes(widget);
            mostrarBuscadorRequisicion(widget);
            renderResultadosRequisicion(widget, widget.querySelector('#compra-requisicion-buscar-input')?.value || '');

            // Sincroniza automaticamente el Detalle de Items con los items de
            // la requisicion recien vinculada (Val. Unitario <-
            // valor_unitario_estimado) -- complementa "Agregar Item" manual,
            // nunca lo reemplaza. Best effort: si falla, la requisicion ya
            // quedo agregada igual, el usuario puede cargar el detalle a mano.
            const formReq = widget.closest('form');
            if (formReq && w.Sintel.Compras.API.requisiciones.get) {
                w.Sintel.Compras.API.requisiciones.get(requisicionUuid).then((detalle) => {
                    const items = (detalle && detalle.items) || [];
                    w.Sintel.Compras.Editor?.agregarItemsDesdeRequisicion(formReq, requisicionUuid, items);
                }).catch((err) => {
                    console.warn('[compras.list] No se pudo sincronizar el Detalle de Items desde la requisicion:', err);
                });
            }
            return;
        }

        btn.disabled = true;
        w.Sintel.Compras.API.vincularRequisicion(compraUuid, requisicionUuid).then(() => {
            w.UIManager?.notifySuccess('Requisicion vinculada correctamente.');
            _cerrarOffcanvasCompraDesde(widget);
            ComprasList.refresh();
        }).catch((err) => {
            btn.disabled = false;
            const msg = (err.data && (err.data.message || err.data.detail)) || 'Error al vincular la requisicion.';
            w.UIManager?.notifyError(msg);
        });
    }

    function mostrarBuscadorCompra(widget) {
        const asociadaDiv = widget.querySelector('#compra-factura-asociada');
        const buscadorDiv = widget.querySelector('#compra-factura-buscador');
        const panel = widget.querySelector('#compra-factura-buscador-panel');
        if (asociadaDiv) asociadaDiv.classList.add('d-none');
        if (buscadorDiv) buscadorDiv.classList.remove('d-none');
        if (panel) panel.classList.remove('d-none');
        const input = widget.querySelector('#compra-factura-buscar-input');
        if (input) input.focus();
    }

    function buscarFacturasCompra(widget, q) {
        const resultados = widget.querySelector('#compra-factura-buscar-resultados');
        if (!resultados) return;
        q = (q || '').trim();
        if (q.length < 2) {
            resultados.innerHTML = '<div class="text-muted p-2">Escribe al menos 2 caracteres...</div>';
            return;
        }
        resultados.innerHTML = '<div class="text-muted p-2"><i class="bi bi-arrow-repeat"></i> Buscando...</div>';
        w.Sintel.Compras.API.buscarFacturasCompra(q).then((items) => {
            if (!items || !items.length) {
                resultados.innerHTML = '<div class="text-muted p-2">Sin resultados.</div>';
                return;
            }
            resultados.innerHTML = items.map((f) => `
                <div class="d-flex align-items-center justify-content-between border-bottom py-2 px-1">
                  <div>
                    <div class="fw-semibold">${f.numero}</div>
                    <div class="text-muted" style="font-size:0.78rem;">${f.fecha} &middot; ${f.tercero || f.cliente || 'N/A'} &middot; $${f.total}</div>
                  </div>
                  <button type="button" class="btn btn-sm btn-primary flex-shrink-0"
                          data-factura-uuid="${f.uuid}" data-factura-numero="${f.numero}">
                    Seleccionar
                  </button>
                </div>
            `).join('');
        }).catch(() => {
            resultados.innerHTML = '<div class="text-danger p-2">Error al buscar facturas.</div>';
        });
    }

    function seleccionarFacturaCompra(widget, facturaUuid, facturaNumero) {
        const resultados = widget.querySelector('#compra-factura-buscar-resultados');
        if (!resultados) return;
        resultados.innerHTML = `
            <div class="alert alert-warning p-2 small mb-0">
              Asociar la factura <strong>${facturaNumero}</strong> a esta Orden de Compra?
              <div class="mt-2 d-flex gap-2">
                <button type="button" class="btn btn-success btn-sm" id="compra-factura-confirmar"
                        data-factura-uuid-confirm="${facturaUuid}" data-factura-numero-confirm="${facturaNumero}">Guardar asociacion</button>
                <button type="button" class="btn btn-secondary btn-sm" id="compra-factura-cancelar-confirm">Cancelar</button>
              </div>
            </div>
        `;
    }

    function guardarAsociacionCompra(widget, container) {
        const btn = widget.querySelector('#compra-factura-confirmar');
        if (!btn) return;
        const facturaUuid = btn.getAttribute('data-factura-uuid-confirm');
        const facturaNumero = btn.getAttribute('data-factura-numero-confirm') || '';
        const compraUuid = widget.getAttribute('data-compra-uuid');

        // PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS Fase 28: formulario "Nueva
        // Orden de Compra" -- la Orden aun no existe (sin data-compra-uuid).
        // Se DIFIERE la vinculacion real hasta que compras_editor.js cree la
        // Orden (handleFormSubmit) -- nunca se llama vincular-factura con un
        // uuid inexistente. Mismo patron que Ventas (facturaPendienteUuid).
        if (!compraUuid) {
            widget.dataset.facturaPendienteUuid = facturaUuid;
            widget.dataset.facturaPendienteNumero = facturaNumero;
            const asociadaDiv = widget.querySelector('#compra-factura-asociada');
            const buscadorDiv = widget.querySelector('#compra-factura-buscador');
            if (asociadaDiv) {
                asociadaDiv.classList.remove('d-none');
                asociadaDiv.innerHTML =
                    '<div class="alert alert-info p-2 small mb-0">' +
                    '  <i class="bi bi-link-45deg me-1"></i>' +
                    '  Se vinculará <strong>' + facturaNumero + '</strong> al crear esta orden.' +
                    '  <button type="button" class="btn btn-sm btn-outline-secondary ms-2" data-compra-factura-action="quitar-pendiente">Quitar</button>' +
                    '</div>';
            }
            if (buscadorDiv) buscadorDiv.classList.add('d-none');
            return;
        }

        btn.disabled = true;
        w.Sintel.Compras.API.vincularFactura(compraUuid, facturaUuid).then(() => {
            w.UIManager?.notifySuccess('Factura asociada correctamente.');
            const offcanvasEl = container.querySelector('.offcanvas');
            if (offcanvasEl && w.bootstrap?.Offcanvas) {
                const instance = w.bootstrap.Offcanvas.getInstance(offcanvasEl);
                if (instance) instance.hide();
            }
            ComprasList.refresh();
        }).catch((err) => {
            btn.disabled = false;
            const msg = (err.data && (err.data.message || err.data.detail)) || 'Error al asociar la factura.';
            w.UIManager?.notifyError(msg);
        });
    }

    // ─── Plantilla Form ───────────────────────────────────────────────────────

    function initPlantillaForm(offcanvasEl) {
        const API = w.Sintel?.Compras?.API;
        if (!API) {
            console.error('[ComprasList] API no disponible para plantilla form');
            return;
        }

        const form = offcanvasEl.querySelector('#plantilla-crear-form');
        const modo = form ? form.getAttribute('data-mode') : 'create';
        const plantillaUuid = form ? form.getAttribute('data-plantilla-uuid') : null;
        const feedbackEl = offcanvasEl.querySelector('#form-plantilla-crear-feedback');
        const previewNum = offcanvasEl.querySelector('#plt-preview-num');
        const previewRango = offcanvasEl.querySelector('#plt-preview-rango');
        const tipoDocumentoEl = offcanvasEl.querySelector('#plt-tipo-documento');
        const nombreEl = offcanvasEl.querySelector('#plt-nombre');
        const prefijoEl = offcanvasEl.querySelector('#plt-prefijo');
        const vigente = offcanvasEl.querySelector('#plt-vigente');
        const rangoDesde = offcanvasEl.querySelector('#plt-rango-desde');
        const rangoHasta = offcanvasEl.querySelector('#plt-rango-hasta');
        const btnGuardar = offcanvasEl.querySelector('#btn-guardar-plantilla');
        const sufijoEl = offcanvasEl.querySelector('#plt-sufijo');
        const rellenoEl = offcanvasEl.querySelector('#plt-relleno');
        const descripcionEl = offcanvasEl.querySelector('#plt-descripcion');
        const porDefectoEl = offcanvasEl.querySelector('#plt-por-defecto');
        const gobernanzaEl = offcanvasEl.querySelector('#plt-gobernanza');

        if (!form) return;

        // ── Reglas de gobernanza: formulario generado desde el esquema de la API ──
        const valoresIniciales = (function () {
            try { return JSON.parse(offcanvasEl.querySelector('#plt-parametros-data').textContent); } catch (e) { return {}; }
        })();
        const UNIDAD = { pct: '%', pesos: '$' };

        function crear(tag, clase, texto) {
            const e = d.createElement(tag);
            if (clase) e.className = clase;
            if (texto != null) e.textContent = texto;
            return e;
        }

        async function armarGobernanza() {
            if (!gobernanzaEl) return;
            const res = await w.Sintel.Core.Http.request('GET', '/api/v1/compras/plantillas/esquema/');
            if (!res.ok) { gobernanzaEl.textContent = 'No se pudo cargar el esquema de reglas.'; return; }
            gobernanzaEl.textContent = '';
            res.data.esquema.forEach((sec, i) => {
                const det = crear('details', 'border rounded mb-2');
                det.open = i === 0;
                det.appendChild(crear('summary', 'px-3 py-2 fw-semibold small', sec.titulo));
                const fila = crear('div', 'row g-3 px-3 pb-3 pt-1');
                sec.campos.forEach((campo) => {
                    const valor = (valoresIniciales[sec.seccion] || {})[campo.clave];
                    const id = 'plt-p-' + sec.seccion + '-' + campo.clave;
                    const col = crear('div', 'col-sm-6');
                    if (campo.tipo === 'bool') {
                        const sw = crear('div', 'form-check form-switch pt-3');
                        const inp = crear('input', 'form-check-input');
                        inp.type = 'checkbox'; inp.id = id; inp.checked = !!valor;
                        inp.dataset.seccion = sec.seccion; inp.dataset.clave = campo.clave; inp.dataset.tipo = 'bool';
                        const lab = crear('label', 'form-check-label', campo.etiqueta);
                        lab.htmlFor = id;
                        sw.append(inp, lab);
                        col.appendChild(sw);
                    } else {
                        const lab = crear('label', 'form-label small mb-1', campo.etiqueta);
                        lab.htmlFor = id;
                        const grupo = crear('div', 'input-group input-group-sm');
                        const inp = crear('input', 'form-control');
                        inp.type = 'number'; inp.id = id; inp.step = 'any'; inp.min = 0;
                        inp.value = valor == null ? '' : valor;
                        inp.dataset.seccion = sec.seccion; inp.dataset.clave = campo.clave; inp.dataset.tipo = campo.tipo;
                        grupo.appendChild(inp);
                        if (UNIDAD[campo.tipo]) grupo.appendChild(crear('span', 'input-group-text', UNIDAD[campo.tipo]));
                        col.append(lab, grupo);
                    }
                    if (campo.ayuda) col.appendChild(crear('div', 'form-text', campo.ayuda));
                    fila.appendChild(col);
                });
                det.appendChild(fila);
                gobernanzaEl.appendChild(det);
            });
        }

        function leerParametros() {
            const out = {};
            offcanvasEl.querySelectorAll('#plt-gobernanza [data-seccion]').forEach((inp) => {
                const sec = inp.dataset.seccion;
                out[sec] = out[sec] || {};
                if (inp.dataset.tipo === 'bool') out[sec][inp.dataset.clave] = inp.checked;
                else if (inp.value !== '') out[sec][inp.dataset.clave] = Number(inp.value);
            });
            return out;
        }
        armarGobernanza();

        function updatePreview() {
            const prefijo = prefijoEl?.value?.trim() || '';
            const desde = parseInt(rangoDesde?.value, 10) || 1;
            const hasta = parseInt(rangoHasta?.value, 10) || 9999;
            const relleno = parseInt(rellenoEl?.value, 10) || 0;
            const consecutivo = String(desde).padStart(relleno, '0');
            const sufijo = sufijoEl?.value?.trim() || '';
            const primerNum = (prefijo ? `${prefijo}-${consecutivo}` : consecutivo) + sufijo;
            if (previewNum) previewNum.textContent = primerNum;
            if (previewRango) previewRango.textContent = `${desde} – ${hasta}`;
        }

        [prefijoEl, rangoDesde, rangoHasta, sufijoEl, rellenoEl].forEach((el) => {
            if (el) el.addEventListener('input', updatePreview);
        });
        updatePreview();

        function showError(msg) {
            if (!feedbackEl) return;
            feedbackEl.textContent = msg;
            feedbackEl.classList.remove('d-none');
        }

        function hideError() {
            if (!feedbackEl) return;
            feedbackEl.classList.add('d-none');
            feedbackEl.textContent = '';
        }

        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            hideError();

            const nombre = nombreEl?.value?.trim() || '';
            const prefijo = prefijoEl?.value?.trim() || '';
            const desde = parseInt(rangoDesde?.value, 10);
            const hasta = parseInt(rangoHasta?.value, 10);
            const esVigente = vigente ? vigente.checked : true;

            if (!nombre) { showError('El nombre es obligatorio.'); return; }
            if (!desde || !hasta) { showError('Ingrese un rango valido.'); return; }
            if (hasta < desde) { showError('El rango hasta debe ser mayor o igual al rango desde.'); return; }

            const esEdicion = (modo === 'edit');
            if (btnGuardar) { btnGuardar.disabled = true; btnGuardar.textContent = esEdicion ? 'Guardando...' : 'Creando...'; }

            try {
                const payload = {
                    nombre,
                    rango_desde: desde,
                    rango_hasta: hasta,
                    vigente: esVigente,
                    sufijo: sufijoEl?.value?.trim() || '',
                    relleno_ceros: parseInt(rellenoEl?.value, 10) || 0,
                    descripcion: descripcionEl?.value?.trim() || '',
                    por_defecto: porDefectoEl ? porDefectoEl.checked : false,
                    parametros: leerParametros(),
                };
                if (prefijo) payload.prefijo = prefijo;
                // El tipo de documento se fija solo al crear -- en edicion el
                // <select> queda disabled (nunca se puede reasignar una
                // plantilla ya en uso a otro tipo de documento).
                if (!esEdicion && tipoDocumentoEl) payload.tipo_documento = tipoDocumentoEl.value;

                if (esEdicion) {
                    await API.plantillas.update(plantillaUuid, payload);
                } else {
                    await API.plantillas.create(payload);
                }

                const bsInstance = w.bootstrap?.Offcanvas?.getInstance(offcanvasEl);
                if (bsInstance) bsInstance.hide();

                // CO-1/CO-8 (2026-09-12): evento unico para crear/editar --
                // refresca el panel de gestion de plantillas (antes
                // 'plantilla-created' no tenia ningun listener real).
                d.body.dispatchEvent(new CustomEvent('plantilla-changed', { detail: payload }));
                w.UIManager?.showNotification?.(
                    esEdicion ? 'Plantilla actualizada correctamente' : 'Plantilla creada correctamente', 'success'
                );
            } catch (err) {
                const data = err.data || {};
                const msgs = Object.values(data).flat().join(' ') || `Error ${err.status || ''}`;
                showError(msgs);
                console.error('[ComprasList] Error guardando plantilla:', err);
            } finally {
                if (btnGuardar) {
                    btnGuardar.disabled = false;
                    btnGuardar.textContent = esEdicion ? 'Guardar Cambios' : 'Crear Plantilla';
                }
            }
        });
    }

    // ─── Setup ─────────────────────────────────────────────────────────────

    // Bug real (2026-11-05): la deteccion automatica de "tabla oculta" de
    // DataTablesFactory (ver datatables.factory.js::observarVisibilidad) no es
    // confiable con 2 niveles de pestana anidada (pestana del workspace +
    // sub-pestana de Bootstrap de este modulo) -- una sub-pestana que arranca
    // inactiva puede quedar marcada como "ya solicitada" con 0 resultados
    // (el estado real al momento de esa 1a carga) y nunca se vuelve a pedir
    // al mostrarla despues, aunque ya haya datos. Mismo patron ya usado en
    // bancos.main.js/clientes.list.js: recargar cada tabla al mostrar su
    // sub-pestana, sin depender de esa deteccion automatica.
    function bindSubTabsReload() {
        var mapa = [
            ['subtab-ordenes-btn', TABLA_ORDENES_SELECTOR],
            ['subtab-plantillas-btn', TABLA_PLANTILLAS_SELECTOR],
            ['subtab-requisiciones-btn', '#tabla-requisiciones-compra'],
            ['subtab-facturas-compra-btn', '#tabla-facturas-compra-modulo-compras'],
        ];
        mapa.forEach(function (par) {
            var btn = d.getElementById(par[0]);
            if (btn) {
                btn.addEventListener('shown.bs.tab', function () {
                    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                        w.Sintel.Core.DataTablesFactory.reload(par[1]);
                    }
                });
            }
        });
    }

    function setup() {
        initOrdenesTabla();
        initPlantillasTabla();
        initListEvents();
        bindSubTabsReload();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', setup);
    } else {
        setup();
    }

    // Manejo de Offcanvas con HTMX — Ordenes de Compra
    d.body.addEventListener('htmx:afterSettle', (evt) => {
        const target = evt.detail.target;

        if (target && target.id === 'offcanvas-container-compras') {
            setTimeout(() => {
                const offcanvasEl = target.querySelector('.offcanvas');
                if (offcanvasEl && w.bootstrap?.Offcanvas) {
                    try {
                        w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
                        const formCompra = offcanvasEl.querySelector('#compra-crear-form') || offcanvasEl.querySelector('#compra-editar-form');
                        if (formCompra) {
                            d.body.dispatchEvent(new CustomEvent('compra-editor-init', { detail: { form: formCompra } }));
                        }
                    } catch (error) {
                        console.error('[ComprasList] Error abriendo offcanvas HTMX:', error);
                    }
                }
            }, 10);
        }

        if (target && target.id === 'offcanvas-container-plantillas') {
            setTimeout(() => {
                const offcanvasEl = target.querySelector('.offcanvas');
                if (offcanvasEl && w.bootstrap?.Offcanvas) {
                    try {
                        w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
                        initPlantillaForm(offcanvasEl);
                    } catch (error) {
                        console.error('[ComprasList] Error abriendo offcanvas plantilla HTMX:', error);
                    }
                }
            }, 10);
        }
    });

    d.body.addEventListener('htmx:beforeCleanupElement', (evt) => {
        const el = evt?.detail?.elt;
        if (el && el.classList && el.classList.contains('offcanvas')) {
            try {
                if (w.bootstrap?.Offcanvas) {
                    const instance = w.bootstrap.Offcanvas.getInstance(el);
                    if (instance) instance.dispose();
                }
            } catch (e) {
                console.warn('[ComprasList] Error limpiando offcanvas:', e);
            }
        }
    });

    // ─── Gestion de pago de una Factura de Compra (2026-11-05) ─────────────
    // Decision del usuario: dentro de "Facturas de Compra" el boton Editar NO
    // toca el documento fiscal (NIT/totales/items siguen inmutables, igual
    // que siempre) -- se reutiliza para Abonar/Pagar completamente, que es la
    // unica cosa que de verdad hace falta "editar" en una factura ya
    // importada. Mismo SSoT que usa Ventas (FacturaBusinessService.
    // registrar_abono(), via FacturaViewSet.abonar()/pagar-completamente()),
    // llamado directo por uuid de Factura -- sin pasar por una OrdenCompra.
    function formatoCop(valor) {
        return (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(valor) : valor;
    }

    async function gestionarPagoFactura(uuid, onDone) {
        if (typeof Swal === 'undefined' || !w.facturasAPI) {
            console.error('[ComprasList] SweetAlert2 o facturasAPI no disponibles para gestionar el pago');
            return;
        }
        const resp = await w.facturasAPI.getFactura(uuid);
        if (!resp.ok) {
            w.showError && w.showError('No fue posible cargar la factura.');
            return;
        }
        const f = resp.data;
        const saldo = Number(f.saldo || 0);
        const estadoTxt = f.estado_pago === 'PAGADA' ? 'Pagada'
            : f.estado_pago === 'PAGO_PARCIAL' ? 'Pago parcial' : 'Sin pago';

        const result = await Swal.fire({
            title: 'Gestionar pago',
            html:
                '<p class="text-start small mb-3"><strong>' + (f.numero || '') + '</strong><br>' +
                estadoTxt + ' · Pagado ' + formatoCop(f.valor_pagado) + ' · Saldo ' + formatoCop(saldo) + '</p>' +
                (saldo > 0
                    ? '<input id="swal-monto-abono" type="number" step="0.01" min="0.01" max="' + saldo + '" ' +
                      'class="swal2-input" placeholder="Monto a abonar">'
                    : '<p class="text-muted small mb-0">Esta factura no tiene saldo pendiente.</p>'),
            showDenyButton: saldo > 0,
            showCancelButton: true,
            confirmButtonText: 'Abonar',
            denyButtonText: 'Pagar completamente',
            cancelButtonText: 'Cerrar',
            focusConfirm: false,
            showConfirmButton: saldo > 0,
            preConfirm: function () {
                var input = d.getElementById('swal-monto-abono');
                var monto = input ? Number(input.value) : 0;
                if (!monto || monto <= 0) {
                    Swal.showValidationMessage('Ingresa un monto valido.');
                    return false;
                }
                if (monto > saldo) {
                    Swal.showValidationMessage('El monto supera el saldo (' + formatoCop(saldo) + ').');
                    return false;
                }
                return monto;
            },
        });

        if (result.isConfirmed) {
            var abono = await w.facturasAPI.abonarFactura(uuid, result.value);
            if (abono.ok) {
                w.showSuccess && w.showSuccess('Abono registrado.');
                if (typeof onDone === 'function') onDone();
            } else {
                w.showError && w.showError(abono.data?.detail || 'No fue posible registrar el abono.');
            }
        } else if (result.isDenied) {
            var completo = await w.facturasAPI.pagarCompletamenteFactura(uuid);
            if (completo.ok) {
                w.showSuccess && w.showSuccess('Factura pagada completamente.');
                if (typeof onDone === 'function') onDone();
            } else {
                w.showError && w.showError(completo.data?.detail || 'No fue posible registrar el pago.');
            }
        }
    }

    // API Publica
    w.Sintel.Compras.ComprasList = ComprasList;
    w.Sintel.Compras.List = ComprasList; // Alias
    w.Sintel.Compras.gestionarPagoFactura = gestionarPagoFactura;

})(window, document);
