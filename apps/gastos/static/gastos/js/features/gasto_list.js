/**
 * Feature: Listado de Gastos y Resoluciones v5.1.0
 * - Tabla "Gastos" (Documentos Soporte) es DataTables 3.x (#tabla-gastos,
 *   mismo patron ya validado en Ventas/Bancos/Facturas/Clientes/Proveedores/
 *   Compras -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md),
 *   poblada via ajax contra POST /api/v1/gastos/dt/. DocumentoSoporteTable/
 *   DocumentoSoporteTableView (django-tables2) retirados.
 * - Tabla "Resoluciones DIAN" (#tabla-resoluciones) tambien migrada a
 *   DataTables 3.x, poblada via ajax contra
 *   POST /api/v1/gastos/resoluciones/dt/ (ResolucionDIANViewSet.dt()).
 *   ResolucionDIANTable/ResolucionDIANTableView (django-tables2) retirados.
 * - Este archivo maneja: init de ambas tablas, acciones de fila
 *   (ver/editar/anular/eliminar/desactivar), y apertura de offcanvas.
 */
(function(w, d) {
    'use strict';

    // Namespace
    w.Sintel = w.Sintel || {};
    w.Sintel.Gastos = w.Sintel.Gastos || {};

    // ─── Modulo GastoList ─────────────────────────────────────────────────────

    const GastoList = {
        refresh: function() {
            if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                w.Sintel.Core.DataTablesFactory.reload('#tabla-gastos');
            }
            // Los KPIs siguen server-rendered via HTMX (kpis_gastos.html).
            d.body.dispatchEvent(new CustomEvent('gasto-updated'));
        },

        reload: function() {
            this.refresh();
        },

        verDetalle: function(uuid) {
            const url = w.Sintel.Gastos.API.endpoints.renderDetalle(uuid);
            if (w.htmx) {
                w.htmx.ajax('GET', url, { target: '#offcanvas-container-gastos', swap: 'innerHTML' });
            } else {
                this.loadAndShowOffcanvas(url);
            }
        },

        editarGasto: function(uuid) {
            const url = w.Sintel.Gastos.API.endpoints.renderEditar(uuid);
            if (w.htmx) {
                w.htmx.ajax('GET', url, { target: '#offcanvas-container-gastos', swap: 'innerHTML' });
            } else {
                this.loadAndShowOffcanvas(url);
            }
        },

        anularGasto: async function(uuid) {
            const confirmed = await w.UIManager?.confirm("¿Está seguro de anular este gasto? Esta acción es irreversible.");
            if (!confirmed) return;

            try {
                const response = await w.Sintel.Gastos.API.anular(uuid);
                if (response.id || response.message) {
                    w.UIManager?.notifySuccess("Gasto anulado correctamente");
                    this.refresh();
                } else {
                    w.UIManager?.notifyError("Error al anular el gasto");
                }
            } catch (error) {
                w.UIManager?.handleError(error);
            }
        },

        eliminarGasto: async function(uuid, isAnulado) {
            if (!isAnulado) {
                w.UIManager?.notifyError("El gasto está activo. Debe anularlo antes de poder eliminarlo permanentemente.");
                return;
            }

            const confirmed = await w.UIManager?.confirm("¿Está seguro de eliminar este gasto de forma PERMANENTE? Esta acción no se puede deshacer.");
            if (!confirmed) return;

            try {
                const response = await w.Sintel.Gastos.API.eliminar(uuid);
                if (response.ok || response.success || response.status === 204 || response.message) {
                    w.UIManager?.notifySuccess("Gasto eliminado permanentemente");
                    this.refresh();
                } else {
                    const msg = response.data?.detail || response.data?.message || "Error al eliminar el gasto";
                    w.UIManager?.notifyError(msg);
                }
            } catch (error) {
                w.UIManager?.handleError(error);
            }
        },

        loadAndShowOffcanvas: async function(url) {
            const container = d.querySelector("#offcanvas-container-gastos");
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

                        const formGasto = offcanvasEl.querySelector('#gasto-form');
                        if (formGasto) {
                            d.body.dispatchEvent(new CustomEvent('gasto-editor-init', { detail: { form: formGasto } }));
                        }

                        const formRes = offcanvasEl.querySelector('#resolucion-form');
                        if (formRes) {
                            d.body.dispatchEvent(new CustomEvent('resolucion-editor-init', { detail: { form: formRes } }));
                        }
                    } catch (bootstrapError) {
                        console.error("[GastoList] Error al inicializar Bootstrap Offcanvas:", bootstrapError);
                    }
                }, 10);
            } catch (error) {
                console.error("[GastoList] Error cargando offcanvas:", error);
            }
        }
    };

    // ─── Modulo ResolucionList ────────────────────────────────────────────────

    const ResolucionList = {
        reload: function() {
            if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                w.Sintel.Core.DataTablesFactory.reload(TABLA_RESOLUCIONES_SELECTOR);
            }
        },

        desactivar: async function(uuid) {
            try {
                const response = await fetch(`/api/v1/gastos/resoluciones/${uuid}/desactivar/`, {
                    method: 'POST',
                    headers: w.Sintel.Gastos.getHeaders()
                });

                if (response.ok) {
                    w.UIManager?.notifySuccess('Resolución desactivada');
                    this.reload();
                } else {
                    const data = await response.json();
                    w.UIManager?.handleError({error: data.detail || 'Error al desactivar'});
                }
            } catch (e) {
                console.error('[ResolucionList] Error:', e);
                w.UIManager?.notifyError('Error de conexión');
            }
        }
    };

    // ─── DataTables (tabla "Gastos" / Documentos Soporte) ──────────────────

    var TABLA_GASTOS_SELECTOR = '#tabla-gastos';
    var TABLA_GASTOS_URL = '/api/v1/gastos/dt/';
    var _gastosTablaInicializada = false;

    function escapeHtmlGasto(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    var AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];

    function inicialesGasto(nombre) {
        var partes = String(nombre || '?').split(/\s+/).filter(function (p) {
            return /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0));
        });
        return ((partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '')).toUpperCase();
    }

    function colorAvatarGasto(nombre) {
        var h = 0;
        String(nombre || '').split('').forEach(function (c) { h = (h * 31 + c.charCodeAt(0)) >>> 0; });
        return AVATAR_COLORES[h % AVATAR_COLORES.length];
    }

    function textoRelativoGasto(iso) {
        var f = new Date(iso + 'T00:00:00');
        if (isNaN(f.getTime())) return '';
        var hoy = new Date();
        hoy.setHours(0, 0, 0, 0);
        var dias = Math.round((hoy - f) / 86400000);
        if (dias === 0) return 'hoy';
        if (dias === 1) return 'ayer';
        if (dias > 1 && dias < 30) return 'hace ' + dias + ' días';
        if (dias >= 30 && dias < 365) {
            var m = Math.floor(dias / 30);
            return 'hace ' + m + (m === 1 ? ' mes' : ' meses');
        }
        return '';
    }

    // Factura del proveedor arriba; nuestro documento soporte (el que genera el ERP) como detalle.
    function renderDocumentoGasto(data, type, row) {
        var propio = row.ds_numero_documento;
        var proveedor = row.ds_numero_documento_proveedor;
        var principal = proveedor || propio;
        var meta = proveedor && propio ? '<div class="erp-party__meta" title="Documento soporte que genera el ERP">Soporte ' + escapeHtmlGasto(propio) + '</div>' : '';
        return '<div class="erp-date"><div class="fw-semibold erp-num">' + escapeHtmlGasto(principal || '—') + '</div>' + meta + '</div>';
    }

    function renderFechaGasto(data, type, row) {
        var iso = row.ds_fecha;
        if (!iso) return '<span class="text-muted">—</span>';
        var parsed = new Date(iso + 'T00:00:00');
        var texto = isNaN(parsed.getTime()) ? escapeHtmlGasto(iso)
            : parsed.toLocaleDateString('es-CO', { day: 'numeric', month: 'short', year: 'numeric' }).replace(/\./g, '');
        var rel = textoRelativoGasto(iso);
        return '<div class="erp-date"><div class="erp-date__main">' + texto + '</div>' +
            (rel ? '<div class="erp-date__rel">' + escapeHtmlGasto(rel) + '</div>' : '') + '</div>';
    }

    // Proveedor con iniciales; sede y proyecto (si los hay) como detalle.
    function renderProveedorGasto(value, type, row) {
        var nombre = value || '—';
        var extra = [];
        if (row.proyecto_codigo) extra.push('<i class="bi bi-folder"></i> ' + escapeHtmlGasto(row.proyecto_codigo));
        if (row.sede_nombre) extra.push(escapeHtmlGasto(row.sede_nombre));
        var meta = extra.length ? '<div class="erp-party__meta text-truncate">' + extra.join(' · ') + '</div>' : '';
        return '<div class="erp-party">' +
            '<span class="erp-avatar" style="--avatar-bg:' + colorAvatarGasto(nombre) + '" aria-hidden="true">' + escapeHtmlGasto(inicialesGasto(nombre)) + '</span>' +
            '<div class="min-w-0" style="max-width:230px"><div class="erp-party__name text-truncate" title="' + escapeHtmlGasto(nombre) + '">' + escapeHtmlGasto(nombre) + '</div>' + meta + '</div></div>';
    }

    function renderCategoriaGasto(value) {
        if (!value) return '<span class="text-muted small" title="Sin clasificar">—</span>';
        return '<span class="erp-badge"><i class="bi bi-tag"></i>' + escapeHtmlGasto(value) + '</span>';
    }

    function renderTotalGasto(data, type, row) {
        var formatted = (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(row.ds_total) : row.ds_total;
        return '<div class="erp-money erp-num' + (row.ds_anulado ? ' text-decoration-line-through erp-money--soft' : '') + '">' + formatted + '</div>';
    }

    function renderEstadoGasto(data, type, row) {
        if (row.ds_anulado) {
            return '<span class="erp-badge erp-badge--danger" title="Anulado: ya no suma en los totales"><i class="bi bi-x-circle-fill"></i>Anulado</span>';
        }
        return '<span class="erp-badge erp-badge--ok" title="Suma en tus totales"><i class="bi bi-check-circle-fill"></i>Vigente</span>';
    }

    function renderAccionesGasto(data, type, row) {
        var anulado = row.ds_anulado;
        var editCls = anulado ? 'btn-light disabled' : 'btn-outline-secondary';
        var cancelCls = anulado ? 'btn-light disabled' : 'btn-outline-secondary';
        var editTitle = anulado ? 'Un gasto anulado no se edita' : 'Editar';
        var cancelTitle = anulado ? 'Ya está anulado' : 'Anular (no se puede deshacer)';
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-view-gasto" data-uuid="' + escapeHtmlGasto(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
            '<button type="button" class="btn ' + editCls + ' btn-edit-gasto solo-admin" data-uuid="' + escapeHtmlGasto(row.uuid) + '" title="' + editTitle + '" aria-label="Editar"><i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn ' + cancelCls + ' btn-cancel-gasto solo-admin" data-uuid="' + escapeHtmlGasto(row.uuid) + '" title="' + cancelTitle + '" aria-label="Anular"><i class="bi bi-x-circle"></i></button>' +
            '<button type="button" class="btn btn-outline-danger btn-delete-gasto solo-admin" data-uuid="' + escapeHtmlGasto(row.uuid) + '" data-anulado="' + (anulado ? 'true' : 'false') + '" title="Eliminar" aria-label="Eliminar"><i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    var GASTOS_COLUMNS = [
        { data: null, title: 'Documento', className: 'text-start', render: renderDocumentoGasto },
        { data: null, title: 'Fecha', className: 'text-nowrap', render: renderFechaGasto },
        { data: 'ds_vendedor', title: 'Proveedor', render: renderProveedorGasto },
        { data: 'categoria_contable_display', title: 'En qué se gastó', render: renderCategoriaGasto },
        { data: null, title: 'Total', className: 'text-end', render: renderTotalGasto },
        { data: null, title: 'Estado', orderable: false, render: renderEstadoGasto },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAccionesGasto },
    ];

    // Filtro por estado desde las tarjetas (columna 5 = anulado, ver GastoViewSet.dt()).
    // Las tarjetas se re-renderizan por HTMX: el filtro activo vive aqui y se repinta tras cada swap.
    var ETIQUETA_FILTRO_GASTO = { VIGENTE: 'Vigentes', ANULADO: 'Anulados' };
    var filtroActivoGasto = '';

    function pintarFiltroGasto() {
        d.querySelectorAll('#gastos-kpis-panel [data-filtro-gasto]').forEach(function (card) {
            var activa = card.dataset.filtroGasto === filtroActivoGasto;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        var chip = d.getElementById('gastos-filtro-chip');
        var hint = d.getElementById('gastos-filtro-hint');
        var texto = d.getElementById('gastos-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !filtroActivoGasto);
            hint.classList.toggle('d-none', !!filtroActivoGasto);
            if (filtroActivoGasto) texto.textContent = 'Mostrando: ' + ETIQUETA_FILTRO_GASTO[filtroActivoGasto];
        }
    }

    function filtrarGastos(filtro) {
        filtroActivoGasto = filtro || '';
        var valor = filtroActivoGasto === 'VIGENTE' ? 'false' : filtroActivoGasto === 'ANULADO' ? 'true' : '';
        w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_GASTOS_SELECTOR, 5, valor);
        pintarFiltroGasto();
    }

    var _filtroGastoEnlazado = false;
    function bindFiltroGastos() {
        if (_filtroGastoEnlazado) return;
        _filtroGastoEnlazado = true;
        var panel = d.getElementById('gastos-kpis-panel');
        if (panel) {
            panel.addEventListener('click', function (ev) {
                var card = ev.target.closest('[data-filtro-gasto]');
                if (!card) return;
                // Un segundo clic en la tarjeta activa quita el filtro.
                filtrarGastos(card.dataset.filtroGasto === filtroActivoGasto ? '' : card.dataset.filtroGasto);
            });
        }
        d.body.addEventListener('htmx:afterSwap', function (ev) {
            if (ev.target && ev.target.id === 'gastos-kpis-panel') pintarFiltroGasto();
        });
        var quitar = d.getElementById('gastos-filtro-quitar');
        if (quitar) quitar.addEventListener('click', function () { filtrarGastos(''); });
    }

    function initGastosTabla() {
        if (_gastosTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_GASTOS_SELECTOR, TABLA_GASTOS_URL, GASTOS_COLUMNS, {
            pageLength: 20,
            order: [[1, 'desc']],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-receipt"></i>' +
                '<strong>Aún no hay gastos registrados</strong>' +
                'Crea el primero con el botón «Nuevo gasto».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos gastos con ese filtro</strong>' +
                'Prueba otra búsqueda o quita el filtro activo.</div>',
        });
        bindFiltroGastos();
        _gastosTablaInicializada = true;
    }

    // ─── DataTables (tabla "Resoluciones DIAN") ─────────────────────────────

    var TABLA_RESOLUCIONES_SELECTOR = '#tabla-resoluciones';
    var TABLA_RESOLUCIONES_URL = '/api/v1/gastos/resoluciones/dt/';
    var _resolucionesTablaInicializada = false;

    function relativoResolucion(iso) {
        var hoy = new Date(); hoy.setHours(0, 0, 0, 0);
        var dias = Math.round((new Date(iso + 'T00:00:00') - hoy) / 86400000);
        if (dias === 0) return 'vence hoy';
        if (dias === 1) return 'vence mañana';
        if (dias === -1) return 'venció ayer';
        return dias > 0 ? 'en ' + dias + ' días' : 'venció hace ' + (-dias) + ' días';
    }

    function renderResolucion(data, type, row) {
        return '<div class="lh-sm">' +
            '<div class="fw-semibold">' + escapeHtmlGasto(row.numero_resolucion || '—') + '</div>' +
            '<div class="erp-party__meta mt-1">Prefijo <span class="font-monospace">' + escapeHtmlGasto(row.prefijo || '—') + '</span></div>' +
            '</div>';
    }

    // Cuanto del rango autorizado ya se uso (conteo_documentos): avisa cuando se esta acabando.
    function renderRango(data, type, row) {
        var desde = parseInt(row.rango_desde, 10) || 0;
        var hasta = parseInt(row.rango_hasta, 10) || 0;
        var total = Math.max(0, hasta - desde + 1);
        var usados = parseInt(row.conteo_documentos, 10) || 0;
        var pct = total > 0 ? Math.min(100, Math.round((usados / total) * 100)) : 0;
        var restantes = Math.max(0, total - usados);
        var color = pct >= 90 ? 'var(--erp-danger)' : pct >= 70 ? '#d97706' : 'var(--erp-ok)';
        return '<div style="min-width:170px;line-height:1.2;">' +
            '<div class="small"><span class="fw-semibold erp-num">' + usados + '</span> de <span class="erp-num">' + total + '</span> usados' +
            ' <span class="text-muted">· del ' + desde + ' al ' + hasta + '</span></div>' +
            '<div class="progress mt-1" style="height:6px;border-radius:3px;" role="progressbar" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100" aria-label="Numeración usada">' +
            '<div class="progress-bar" style="width:' + pct + '%;background:' + color + ';"></div></div>' +
            '<div class="erp-party__meta mt-1">' + (restantes > 0 ? 'Quedan ' + restantes + ' números' : 'Se agotó el rango') + '</div></div>';
    }

    function renderVenceResolucion(value) {
        if (!value) return '<span class="text-muted">—</span>';
        var f = new Date(value + 'T00:00:00');
        var txt = isNaN(f.getTime()) ? escapeHtmlGasto(value) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
        return '<div class="erp-date lh-sm"><div class="erp-date__main">' + txt + '</div><div class="erp-date__rel">' + relativoResolucion(value) + '</div></div>';
    }

    function renderEstadoResolucion(data, type, row) {
        var vencida = row.fecha_fin && new Date(row.fecha_fin + 'T00:00:00') < new Date(new Date().setHours(0, 0, 0, 0));
        if (row.vigente && !vencida) {
            return '<span class="erp-badge erp-badge--ok" title="Es la resolución que usan los documentos nuevos"><i class="bi bi-check-circle-fill"></i>Vigente</span>';
        }
        if (vencida) {
            return '<span class="erp-badge erp-badge--danger" title="Su plazo ya terminó: pide una nueva a la DIAN"><i class="bi bi-calendar-x"></i>Vencida</span>';
        }
        return '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactiva</span>';
    }

    function renderAccionesResolucion(data, type, row) {
        var desactivarBtn = '';
        if (row.vigente) {
            desactivarBtn = '<button type="button" class="btn btn-outline-warning btn-deactivate-resolucion" data-uuid="' +
                escapeHtmlGasto(row.uuid) + '" title="Desactivar: deja de usarse para numerar" aria-label="Desactivar resolución"><i class="bi bi-slash-circle"></i></button>';
        }
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-edit-resolucion solo-admin" data-uuid="' + escapeHtmlGasto(row.uuid) +
            '" title="Editar" aria-label="Editar resolución"><i class="bi bi-pencil"></i></button>' + desactivarBtn + '</div>';
    }

    var RESOLUCIONES_COLUMNS = [
        { data: null, title: 'Resolución', render: renderResolucion },
        { data: null, title: 'Numeración usada', orderable: false, render: renderRango },
        { data: 'fecha_fin', title: 'Vence', render: function (v) { return renderVenceResolucion(v); } },
        { data: null, title: 'Estado', render: renderEstadoResolucion },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAccionesResolucion },
    ];

    function initResolucionesTabla() {
        if (_resolucionesTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_RESOLUCIONES_SELECTOR, TABLA_RESOLUCIONES_URL, RESOLUCIONES_COLUMNS, {
            pageLength: 20,
            order: [[2, 'desc']],
            emptyTable: '<div class="erp-empty"><i class="bi bi-file-earmark-lock2"></i>' +
                '<strong>Aún no tienes resoluciones</strong>' +
                'Registra la que te dio la DIAN con «Nueva resolución»: sin ella no puedes emitir documentos soporte.</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos resoluciones con ese filtro</strong>' +
                'Prueba otra búsqueda.</div>',
        });
        insertarFilaFiltrosResoluciones();
        bindFiltrosResoluciones();
        _resolucionesTablaInicializada = true;
    }

    // DataTables reescribe el <thead> completo al inicializarse -- la fila de
    // filtros se construye e inserta en JS DESPUES de crear el DataTable (ver
    // el mismo patron ya documentado en venta_list.js/insertarFilaFiltros()).

    function filaFiltrosResolucionesHtml() {
        return '<tr id="fila-filtros-resoluciones" class="table-light">' +
            '<th><input type="text" class="form-control form-control-sm" id="filtro-resolucion-numero" placeholder="Filtrar resolución..."></th>' +
            '<th></th>' +
            '<th><div class="d-flex gap-1">' +
            '<input type="date" class="form-control form-control-sm" id="filtro-resolucion-fecha-desde" title="Desde">' +
            '<input type="date" class="form-control form-control-sm" id="filtro-resolucion-fecha-hasta" title="Hasta">' +
            '</div></th>' +
            '<th><select class="form-select form-select-sm" id="filtro-resolucion-estado">' +
            '<option value="">Todas</option>' +
            '<option value="true">Vigente</option>' +
            '<option value="false">Vencida/Inactiva</option>' +
            '</select></th>' +
            '<th></th>' +
            '</tr>';
    }

    function insertarFilaFiltrosResoluciones() {
        var thead = d.querySelector(TABLA_RESOLUCIONES_SELECTOR + ' thead');
        if (!thead || d.getElementById('filtro-resolucion-numero')) return;
        thead.insertAdjacentHTML('beforeend', filaFiltrosResolucionesHtml());
    }

    function debounceResoluciones(fn, delay) {
        var timer = null;
        return function () {
            var args = arguments;
            clearTimeout(timer);
            timer = setTimeout(function () { fn.apply(null, args); }, delay);
        };
    }

    function bindFiltrosResoluciones() {
        var Factory = w.Sintel.Core.DataTablesFactory;

        var inputNumero = d.getElementById('filtro-resolucion-numero');
        if (inputNumero) {
            inputNumero.addEventListener('keyup', debounceResoluciones(function () {
                Factory.columnSearch(TABLA_RESOLUCIONES_SELECTOR, 0, inputNumero.value);
            }, 400));
        }

        var fechaDesde = d.getElementById('filtro-resolucion-fecha-desde');
        var fechaHasta = d.getElementById('filtro-resolucion-fecha-hasta');
        function aplicarRangoFecha() {
            Factory.columnRangeSearch(TABLA_RESOLUCIONES_SELECTOR, 2, fechaDesde.value, fechaHasta.value);
        }
        if (fechaDesde) fechaDesde.addEventListener('change', aplicarRangoFecha);
        if (fechaHasta) fechaHasta.addEventListener('change', aplicarRangoFecha);

        var selectEstado = d.getElementById('filtro-resolucion-estado');
        if (selectEstado) {
            selectEstado.addEventListener('change', function () {
                Factory.columnSearch(TABLA_RESOLUCIONES_SELECTOR, 3, selectEstado.value);
            });
        }
    }

    // ─── Event Delegation (Acciones de la Grilla) ─────────────────────────────
    // Los botones son server-rendered por tables.py (render_acciones) y conservan
    // las mismas clases/data-uuid que antes, por eso esta delegacion no cambia.

    function initListEvents() {
        // Gastos: acciones de fila de la tabla DataTables (#tabla-gastos).
        // Delegado sobre document.body (persistente -- la tabla se recrea
        // via ajax.reload(), nunca via innerHTML swap de un contenedor).
        {
            d.body.addEventListener('click', async (e) => {
                if (!e.target.closest('#tabla-gastos')) return;
                const btnView = e.target.closest('.btn-view-gasto');
                const btnEdit = e.target.closest('.btn-edit-gasto');
                const btnCancel = e.target.closest('.btn-cancel-gasto');
                const btnDel = e.target.closest('.btn-delete-gasto');

                if (btnView) {
                    e.preventDefault();
                    e.stopPropagation();
                    const uuid = btnView.getAttribute('data-uuid');
                    if (uuid) GastoList.verDetalle(uuid);
                    return;
                }

                if (btnEdit) {
                    e.preventDefault();
                    e.stopPropagation();
                    if (btnEdit.classList.contains('disabled')) return;
                    const uuid = btnEdit.getAttribute('data-uuid');
                    if (uuid) GastoList.editarGasto(uuid);
                    return;
                }

                if (btnCancel) {
                    e.preventDefault();
                    e.stopPropagation();
                    if (btnCancel.classList.contains('disabled')) return;
                    const uuid = btnCancel.getAttribute('data-uuid');
                    if (uuid) GastoList.anularGasto(uuid);
                    return;
                }

                if (btnDel) {
                    e.preventDefault();
                    e.stopPropagation();
                    const uuid = btnDel.getAttribute('data-uuid');
                    const anulado = btnDel.getAttribute('data-anulado') === 'true';
                    if (uuid) GastoList.eliminarGasto(uuid, anulado);
                    return;
                }

                // Toda la fila abre el detalle (los botones siguen ahi para teclado y lectores).
                const fila = e.target.closest('#tabla-gastos tbody tr');
                if (fila && fila.dataset.uuid && !e.target.closest('button, a')) {
                    GastoList.verDetalle(fila.dataset.uuid);
                }
            });
        }

        // Resoluciones: acciones de fila de la tabla DataTables (#tabla-resoluciones).
        // Delegado sobre document.body (persistente -- la tabla se recrea via
        // ajax.reload(), nunca via innerHTML swap de un contenedor).
        {
            d.body.addEventListener('click', async (e) => {
                if (!e.target.closest('#tabla-resoluciones')) return;
                const btnEdit = e.target.closest('.btn-edit-resolucion');
                const btnDeactivate = e.target.closest('.btn-deactivate-resolucion');

                if (btnEdit) {
                    e.preventDefault();
                    e.stopPropagation();
                    const uuid = btnEdit.getAttribute('data-uuid');
                    if (uuid) {
                        const url = w.Sintel.Gastos.API.endpoints.renderResolucion(uuid);
                        if (w.htmx) {
                            w.htmx.ajax('GET', url, { target: '#offcanvas-container-gastos', swap: 'innerHTML' });
                        } else {
                            GastoList.loadAndShowOffcanvas(url);
                        }
                    }
                    return;
                }

                if (btnDeactivate) {
                    e.preventDefault();
                    e.stopPropagation();
                    const uuid = btnDeactivate.getAttribute('data-uuid');
                    if (uuid) {
                        const confirmed = await w.UIManager?.confirm("¿Desea desactivar esta resolución? Esta acción no se puede deshacer.");
                        if (confirmed) ResolucionList.desactivar(uuid);
                    }
                    return;
                }
            });
        }

        // 'resolucion-created' lo dispara resolucion_editor.js tras crear/editar
        // (ver document.body.dispatchEvent en handleSubmit) -- antes disparaba
        // el hx-trigger del panel HTMX retirado; ahora recarga la tabla directo.
        d.body.addEventListener('resolucion-created', function () {
            ResolucionList.reload();
        });
    }

    // ─── Setup e Inicializacion Segura ────────────────────────────────────────
    // #tabla-gastos y #tabla-resoluciones son esqueletos estaticos que no se
    // reinsertan via HTMX -- initGastosTabla()/initResolucionesTabla() tienen
    // su propio guard (_gastosTablaInicializada/_resolucionesTablaInicializada)
    // por eso, y este script no se re-ejecuta completo como antes.

    function setup() {
        initGastosTabla();
        initResolucionesTabla();
        initListEvents();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', setup);
    } else {
        setup();
    }

    // Manejo de Offcanvas con HTMX
    d.body.addEventListener('htmx:afterSettle', (evt) => {
        const target = evt.detail.target;
        if (target && target.id === 'offcanvas-container-gastos') {
            setTimeout(() => {
                const offcanvasEl = target.querySelector('.offcanvas');
                if (offcanvasEl && w.bootstrap?.Offcanvas) {
                    try {
                        w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);

                        const formGasto = offcanvasEl.querySelector('#gasto-form');
                        if (formGasto) {
                            d.body.dispatchEvent(new CustomEvent('gasto-editor-init', { detail: { form: formGasto } }));
                        }
                    } catch (error) {
                        console.error('[GastoList] Error abriendo offcanvas HTMX:', error);
                    }
                }
            }, 10);
        }
    });

    d.body.addEventListener('htmx:beforeCleanupElement', (evt) => {
        const el = evt?.detail?.elt;
        // Solo los paneles de Gastos: el workspace carga todos los modulos en la misma pagina.
        if (el?.classList?.contains('offcanvas') && el.closest('#offcanvas-container-gastos')) {
            try {
                if (w.bootstrap?.Offcanvas) {
                    const instance = w.bootstrap.Offcanvas.getInstance(el);
                    if (instance) instance.hide();
                }
            } catch (e) {
                console.warn('[GastoList] Error limpiando offcanvas:', e);
            }
        }
    });

    // API Publica
    w.Sintel.Gastos.GastoList = GastoList;
    w.Sintel.Gastos.ResolucionList = ResolucionList;
    w.Sintel.Gastos.List = GastoList; // Legacy alias

})(window, document);
