/**
 * Feature: Listado y maquina de estados de Solicitudes de Compra
 * DataTables 3.x (#tabla-requisiciones-compra), mismo patron que
 * compras_list.js (ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md).
 */
(function(w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Compras = w.Sintel.Compras || {};

    const RequisicionesList = {
        refresh: function() {
            if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                w.Sintel.Core.DataTablesFactory.reload('#tabla-requisiciones-compra');
            }
            d.body.dispatchEvent(new CustomEvent('requisicion-updated'));
        },

        verDetalle: function(uuid) {
            const url = w.Sintel.Compras.API.requisiciones.renderDetalle(uuid);
            if (w.htmx) {
                w.htmx.ajax('GET', url, { target: '#offcanvas-container-requisiciones', swap: 'innerHTML' });
            }
        },

        editar: function(uuid) {
            const url = w.Sintel.Compras.API.requisiciones.renderEditar(uuid);
            if (w.htmx) {
                w.htmx.ajax('GET', url, { target: '#offcanvas-container-requisiciones', swap: 'innerHTML' });
            }
        },

        // Borra la solicitud de compra; sus ordenes de compra se conservan.
        eliminar: async function(uuid) {
            const url = w.Sintel.Compras.API.requisiciones.detail(uuid);
            if (await w.Sintel.Core.Eliminacion.confirmar(url, 'la solicitud de compra')) this.refresh();
        }
    };

    // ─── DataTables ──────────────────────────────────────────────────────

    var TABLA_SELECTOR = '#tabla-requisiciones-compra';
    var TABLA_URL = '/api/v1/compras/requisiciones/dt/';
    var _tablaInicializada = false;

    // Un lenguaje por estado: color + icono + frase corta (igual en todos los modulos, ver erp-ui.css).
    var ESTADO_REQ = {
        BORRADOR: { clase: '', icono: 'bi-pencil-square', label: 'Borrador', ayuda: 'Aun no se envia a aprobacion' },
        PENDIENTE_APROBACION: { clase: 'erp-badge--pending', icono: 'bi-hourglass-split', label: 'Por aprobar', ayuda: 'Espera el visto bueno' },
        APROBADA: { clase: 'erp-badge--info', icono: 'bi-check2-circle', label: 'Lista para ordenar', ayuda: 'Aprobada: ya se puede generar su orden de compra' },
        RECHAZADA: { clase: 'erp-badge--danger', icono: 'bi-x-circle-fill', label: 'Rechazada', ayuda: 'No fue aprobada' },
        CANCELADA: { clase: 'erp-badge--danger', icono: 'bi-slash-circle', label: 'Cancelada', ayuda: 'Se cancelo' },
        EN_PROCESO_COMPRA: { clase: 'erp-badge--info', icono: 'bi-truck', label: 'En compra', ayuda: 'Ya tiene una orden de compra en curso' },
        PARCIALMENTE_ATENDIDA: { clase: 'erp-badge--info', icono: 'bi-box-arrow-in-down', label: 'Atendida parcial', ayuda: 'Se ordeno una parte de lo pedido' },
        ATENDIDA: { clase: 'erp-badge--ok', icono: 'bi-check-circle-fill', label: 'Atendida', ayuda: 'Todo lo pedido ya tiene orden de compra' },
    };
    var ESTADOS_ABIERTOS = ['BORRADOR', 'PENDIENTE_APROBACION', 'APROBADA', 'EN_PROCESO_COMPRA', 'PARCIALMENTE_ATENDIDA'];
    var PRIORIDAD_REQ = {
        URGENTE: { clase: 'erp-badge--danger', icono: 'bi-lightning-charge-fill', label: 'Urgente' },
        ALTA: { clase: 'erp-badge--pending', icono: 'bi-arrow-up-circle-fill', label: 'Alta' },
    };
    var AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];

    function escapeHtmlReq(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function inicialesReq(nombre) {
        var partes = String(nombre || '?').split(/\s+/).filter(function (p) {
            return /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0));
        });
        return ((partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '')).toUpperCase();
    }

    function colorAvatarReq(nombre) {
        var h = 0;
        String(nombre || '').split('').forEach(function (c) { h = (h * 31 + c.charCodeAt(0)) >>> 0; });
        return AVATAR_COLORES[h % AVATAR_COLORES.length];
    }

    function diasDesdeHoyReq(iso) {
        var f = new Date(iso + 'T00:00:00');
        if (isNaN(f.getTime())) return null;
        var hoy = new Date();
        hoy.setHours(0, 0, 0, 0);
        return Math.round((hoy - f) / 86400000);
    }

    function formatFechaReq(iso) {
        if (!iso) return null;
        var parsed = new Date(iso + 'T00:00:00');
        if (isNaN(parsed.getTime())) return escapeHtmlReq(iso);
        return parsed.toLocaleDateString('es-CO', { day: 'numeric', month: 'short', year: 'numeric' }).replace(/\./g, '');
    }

    function textoRelativoReq(dias) {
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

    // El numero lleva la prioridad cuando importa: asi lo urgente se ve sin abrir nada.
    function renderNumero(value, type, row) {
        var p = PRIORIDAD_REQ[row && row.prioridad];
        var prioridad = p ? '<div class="mt-1"><span class="erp-badge ' + p.clase + '"><i class="bi ' + p.icono + '"></i>' + p.label + '</span></div>' : '';
        return '<div class="erp-date"><div class="fw-semibold erp-num">' + escapeHtmlReq(value || '—') + '</div>' + prioridad + '</div>';
    }

    function renderFechaSolicitud(value) {
        var f = formatFechaReq(value);
        if (!f) return '<span class="text-muted">—</span>';
        var rel = textoRelativoReq(diasDesdeHoyReq(value));
        return '<div class="erp-date"><div class="erp-date__main">' + f + '</div>' +
            (rel ? '<div class="erp-date__rel">' + escapeHtmlReq(rel) + '</div>' : '') + '</div>';
    }

    // La fecha de necesidad solo preocupa mientras la solicitud de compra sigue abierta.
    function renderFechaNecesidad(value, type, row) {
        if (!value) return '<span class="text-muted small" title="No se definio fecha de necesidad">Sin fecha</span>';
        var f = formatFechaReq(value);
        var dias = diasDesdeHoyReq(value);
        var nota = '';
        if (row && ESTADOS_ABIERTOS.indexOf(row.estado) !== -1 && dias !== null) {
            if (dias > 0) nota = '<div class="erp-date__rel" style="color:var(--erp-danger);font-weight:600">vencida hace ' + dias + (dias === 1 ? ' día' : ' días') + '</div>';
            else if (dias === 0) nota = '<div class="erp-date__rel" style="color:var(--erp-pending);font-weight:600">se necesita hoy</div>';
            else nota = '<div class="erp-date__rel">en ' + Math.abs(dias) + (dias === -1 ? ' día' : ' días') + '</div>';
        }
        return '<div class="erp-date"><div class="erp-date__main">' + f + '</div>' + nota + '</div>';
    }

    // Cotizacion de origen y proyecto van bajo el solicitante (sus columnas quedan ocultas).
    function renderSolicitante(data, type, row) {
        var nombre = row.solicitante_nombre || '—';
        var extra = [];
        if (row.cotizacion_origen_numero) extra.push('<i class="bi bi-file-earmark-text"></i> ' + escapeHtmlReq(row.cotizacion_origen_numero));
        if (row.proyecto_nombre) extra.push('<i class="bi bi-folder"></i> ' + escapeHtmlReq(row.proyecto_nombre));
        var meta = extra.length ? '<div class="erp-party__meta text-truncate">' + extra.join(' · ') + '</div>' : '';
        return '<div class="erp-party">' +
            '<span class="erp-avatar" style="--avatar-bg:' + colorAvatarReq(nombre) + '" aria-hidden="true">' + escapeHtmlReq(inicialesReq(nombre)) + '</span>' +
            '<div class="min-w-0" style="max-width:210px"><div class="erp-party__name text-truncate" title="' + escapeHtmlReq(nombre) + '">' + escapeHtmlReq(nombre) + '</div>' + meta + '</div></div>';
    }

    function renderProyectoReq() { return ''; }
    function renderCotizacionOrigenReq() { return ''; }

    function renderTotalReq(value) {
        var formatted = (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(value) : value;
        return '<div class="erp-money erp-num">' + formatted + '</div>';
    }

    function renderEstadoReq(value) {
        var e = ESTADO_REQ[value] || { clase: '', icono: 'bi-dot', label: value, ayuda: '' };
        return '<span class="erp-badge ' + e.clase + '" title="' + escapeHtmlReq(e.ayuda) + '"><i class="bi ' + e.icono + '"></i>' + escapeHtmlReq(e.label) + '</span>';
    }

    function renderAccionesReq(data, type, row) {
        var canEdit = row.estado === 'BORRADOR';
        var editCls = canEdit ? 'btn-outline-secondary' : 'btn-light disabled';
        var editTitle = canEdit ? 'Editar' : 'Solo se edita en borrador';
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-view-req" data-uuid="' + escapeHtmlReq(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
            '<button type="button" class="btn ' + editCls + ' btn-edit-req" data-uuid="' + escapeHtmlReq(row.uuid) + '" title="' + editTitle + '" aria-label="Editar"><i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn btn-outline-danger btn-delete-req solo-admin" data-uuid="' + escapeHtmlReq(row.uuid) + '" title="Eliminar" aria-label="Eliminar"><i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    var REQ_COLUMNS = [
        { data: 'numero_documento', title: 'Solicitud de Compra', className: 'text-start', render: renderNumero },
        { data: 'fecha_solicitud', title: 'Solicitada', className: 'text-nowrap', render: renderFechaSolicitud },
        { data: 'fecha_necesidad', title: 'Se necesita', className: 'text-nowrap', render: renderFechaNecesidad },
        { data: null, title: 'Solicitante', orderable: false, render: renderSolicitante },
        { data: null, title: 'Cotización Origen', orderable: false, searchable: false, visible: false, render: renderCotizacionOrigenReq },
        { data: null, title: 'Proyecto', orderable: false, searchable: false, visible: false, render: renderProyectoReq },
        { data: 'total_estimado', title: 'Estimado', className: 'text-end', render: function(v) { return renderTotalReq(v); } },
        { data: 'estado', title: 'Estado', render: renderEstadoReq },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAccionesReq },
    ];

    // Filtro por estado desde las tarjetas (columna 7 = estado, ver RequisicionCompraViewSet.dt()).
    // Las tarjetas se re-renderizan por HTMX: el estado activo vive aqui y se repinta tras cada swap.
    var estadoActivoReq = '';

    function pintarFiltroReq() {
        d.querySelectorAll('#requisiciones-kpis-panel [data-estado]').forEach(function (card) {
            var activa = card.dataset.estado === estadoActivoReq;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        var chip = d.getElementById('requisiciones-filtro-chip');
        var hint = d.getElementById('requisiciones-filtro-hint');
        var texto = d.getElementById('requisiciones-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !estadoActivoReq);
            hint.classList.toggle('d-none', !!estadoActivoReq);
            if (estadoActivoReq) texto.textContent = 'Mostrando: ' + (ESTADO_REQ[estadoActivoReq] || {}).label;
        }
    }

    function filtrarReqPorEstado(estado) {
        estadoActivoReq = estado || '';
        w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 7, estadoActivoReq);
        pintarFiltroReq();
    }

    var _filtroReqEnlazado = false;
    function bindFiltroEstadoReq() {
        if (_filtroReqEnlazado) return;
        _filtroReqEnlazado = true;
        var panel = d.getElementById('requisiciones-kpis-panel');
        if (panel) {
            panel.addEventListener('click', function (ev) {
                var card = ev.target.closest('[data-estado]');
                if (!card) return;
                // Un segundo clic en la tarjeta activa quita el filtro.
                filtrarReqPorEstado(card.dataset.estado === estadoActivoReq ? '' : card.dataset.estado);
            });
        }
        d.body.addEventListener('htmx:afterSwap', function (ev) {
            if (ev.target && ev.target.id === 'requisiciones-kpis-panel') pintarFiltroReq();
        });
        var quitar = d.getElementById('requisiciones-filtro-quitar');
        if (quitar) quitar.addEventListener('click', function () { filtrarReqPorEstado(''); });
    }

    function initTabla() {
        if (_tablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        if (!d.querySelector(TABLA_SELECTOR)) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, TABLA_URL, REQ_COLUMNS, {
            pageLength: 20,
            order: [[1, 'desc']],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-clipboard-check"></i>' +
                '<strong>Aún no hay solicitudes de compra</strong>' +
                'Crea la primera con el botón «Nueva solicitud de compra».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos solicitudes de compra con ese filtro</strong>' +
                'Prueba otra búsqueda o quita el filtro activo.</div>',
        });
        bindFiltroEstadoReq();
        _tablaInicializada = true;
    }

    // ─── Panel "Generar Orden de Compra" ────────────────────────────────

    var _plantillasCache = null;

    // Fase 5 (PLAN_OPTIMIZACION_COMPRAS...): unico transporte oficial
    // (Sintel.Core.Http, mismo motor que compras.api.js::_fetch) -- antes
    // era el ultimo consumidor interno de getHeaders()+fetch() directo.
    async function fetchJson(url) {
        var res = await w.Sintel.Core.Http.request('GET', url);
        if (!res.ok) throw new Error('HTTP ' + res.status);
        var data = res.data;
        return (data && data.results) || data;
    }

    // Aplana errores {campo: [msgs]} (y anidados) a "campo: msg"; showError usa textContent.
    function mensajeErrorOrden(data) {
        var defecto = 'Error al generar la orden de compra.';
        if (!data || typeof data !== 'object') return defecto;
        if (data.message || data.detail) return data.message || data.detail;
        var partes = [];
        (function recorrer(valor, campo) {
            if (Array.isArray(valor)) {
                valor.forEach(function(v) { recorrer(v, campo); });
            } else if (valor && typeof valor === 'object') {
                Object.keys(valor).forEach(function(k) { recorrer(valor[k], k); });
            } else if (valor) {
                partes.push(campo ? campo + ': ' + valor : String(valor));
            }
        })(data, '');
        return partes.join(' ') || defecto;
    }

    async function poblarSelectPlantillas(select) {
        if (!_plantillasCache) {
            try { _plantillasCache = await fetchJson('/api/v1/compras/plantillas/?vigente=true'); }
            catch (e) { _plantillasCache = []; }
        }
        select.innerHTML = '<option value="">Seleccione plantilla...</option>' +
            _plantillasCache.filter(function(p) {
                return p.tipo_documento === 'ORDEN_COMPRA';
            }).map(function(p) {
                return '<option value="' + p.uuid + '">' + escapeHtmlReq(p.nombre) + (p.prefijo ? ' (' + p.prefijo + ')' : '') + '</option>';
            }).join('');
    }

    // Fase 4 (PLAN_OPTIMIZACION_COMPRAS...): buscador bajo demanda -- antes
    // precargaba `/api/v1/proveedores/` UNA vez sin `?search=` (paginado 20
    // por defecto), asi que un proveedor fuera de los primeros 20 de la
    // empresa era imposible de seleccionar para "Generar Orden de Compra".
    function initBuscadorProveedorOrden(offcanvasEl) {
        var inputBuscar = offcanvasEl.querySelector('#req-orden-proveedor-buscar');
        if (!inputBuscar || inputBuscar.dataset.buscadorInitialized) return;
        inputBuscar.dataset.buscadorInitialized = 'true';
        w.Sintel.Compras.Utils.initBuscadorAsync(offcanvasEl, {
            inputSelector: '#req-orden-proveedor-buscar',
            hiddenSelector: '#req-orden-proveedor',
            resultsSelector: '#req-orden-proveedor-resultados',
            fetchFn: function(q) { return w.Sintel.Compras.Utils.fetchProveedores(q); },
            getValue: function(p) { return p.uuid || p.id; },
            getLabel: function(p) { return (p.razon_social || p.nombre || '') + ' (' + (p.numero_documento || p.nit || '') + ')'; },
        });
    }

    // Fase 4 (PLAN_OPTIMIZACION_COMPRAS...): buscador bajo demanda -- antes
    // precargaba `/api/v1/cotizaciones/` UNA vez sin `?search=` (paginado 20
    // por defecto). `_cotizacionVincYaVinculadas` se actualiza en cada
    // apertura del panel (ver click de `.btn-req-mostrar-vincular-cotizacion`
    // mas abajo) y se aplica como filtro sobre cada pagina de resultados.
    var _cotizacionVincYaVinculadas = [];
    function initBuscadorCotizacionVinc(offcanvasEl) {
        var inputBuscar = offcanvasEl.querySelector('#req-cotizacion-buscar');
        if (!inputBuscar || inputBuscar.dataset.buscadorInitialized) return;
        inputBuscar.dataset.buscadorInitialized = 'true';
        w.Sintel.Compras.Utils.initBuscadorAsync(offcanvasEl, {
            inputSelector: '#req-cotizacion-buscar',
            hiddenSelector: '#req-cotizacion-select',
            resultsSelector: '#req-cotizacion-resultados',
            minChars: 2,
            fetchFn: function(q) {
                return w.Sintel.Compras.Utils.fetchCotizaciones(q).then(function(items) {
                    return items.filter(function(c) { return _cotizacionVincYaVinculadas.indexOf(c.uuid) === -1; });
                });
            },
            getValue: function(c) { return c.uuid || c.id; },
            getLabel: function(c) { return (c.numero_cotizacion || '') + ' — ' + (c.cliente_nombre || c.cliente_razon_social || 'Sin cliente'); },
        });
    }

    function mostrarPanelGenerarOrden(offcanvasEl) {
        var panel = offcanvasEl.querySelector('#req-generar-orden-panel');
        var tbody = offcanvasEl.querySelector('#req-orden-items-tbody');
        if (!panel || !tbody) return;

        var filasItems = offcanvasEl.querySelectorAll('.table-items tbody tr[data-item-uuid]');
        tbody.innerHTML = '';
        var hayPendientes = false;
        filasItems.forEach(function(tr) {
            var pendiente = parseFloat(tr.getAttribute('data-item-pendiente')) || 0;
            if (pendiente <= 0) return;
            hayPendientes = true;
            var itemUuid = tr.getAttribute('data-item-uuid');
            var desc = tr.getAttribute('data-item-descripcion');
            var row = d.createElement('tr');
            row.setAttribute('data-item-uuid', itemUuid);
            row.innerHTML =
                '<td><input type="checkbox" class="req-orden-item-check" checked></td>' +
                '<td>' + escapeHtmlReq(desc) + '</td>' +
                '<td class="text-end">' + pendiente + '</td>' +
                '<td><input type="number" step="0.01" min="0.01" max="' + pendiente + '" value="' + pendiente + '" class="form-control form-control-sm text-end req-orden-item-cantidad"></td>';
            tbody.appendChild(row);
        });

        if (!hayPendientes) {
            w.UIManager?.notifyError?.('No hay items pendientes por ordenar en esta solicitud de compra.');
            return;
        }

        panel.classList.remove('d-none');
        poblarSelectPlantillas(offcanvasEl.querySelector('#req-orden-plantilla'));
        initBuscadorProveedorOrden(offcanvasEl);
        panel.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }

    async function confirmarGenerarOrden(offcanvasEl) {
        var uuid = offcanvasEl.getAttribute('data-requisicion-uuid');
        var plantilla = offcanvasEl.querySelector('#req-orden-plantilla')?.value;
        var proveedor = offcanvasEl.querySelector('#req-orden-proveedor')?.value;
        var feedbackEl = offcanvasEl.querySelector('#req-generar-orden-feedback');
        var ahora = new Date();
        var hoy = ahora.getFullYear() + '-' + String(ahora.getMonth() + 1).padStart(2, '0') + '-' + String(ahora.getDate()).padStart(2, '0');

        function showError(msg) {
            if (feedbackEl) { feedbackEl.textContent = msg; feedbackEl.classList.remove('d-none'); }
        }

        if (!plantilla || !proveedor) {
            showError('Debe seleccionar plantilla y proveedor.');
            return;
        }

        var items = [];
        offcanvasEl.querySelectorAll('#req-orden-items-tbody tr').forEach(function(tr) {
            var check = tr.querySelector('.req-orden-item-check');
            if (!check || !check.checked) return;
            var cantidad = parseFloat(tr.querySelector('.req-orden-item-cantidad')?.value) || 0;
            if (cantidad <= 0) return;
            items.push({ requisicion_item_uuid: tr.getAttribute('data-item-uuid'), cantidad: cantidad });
        });

        if (!items.length) {
            showError('Debe seleccionar al menos un item con cantidad mayor a cero.');
            return;
        }

        var btn = offcanvasEl.querySelector('#btn-confirmar-generar-orden');
        if (btn) { btn.disabled = true; btn.textContent = 'Generando...'; }

        var orden = { plantilla: plantilla, proveedor: proveedor, fecha: hoy };
        try {
            try {
                await w.Sintel.Compras.API.requisiciones.crearOrden(uuid, orden, items);
            } catch (err) {
                if (err.data?.error !== 'costo_excede_centro' || !w.Swal) throw err;
                var nota = await w.Sintel.Compras.Utils.pedirNotaSobrecosto(err.data.message, offcanvasEl);
                if (!nota) return;
                orden.nota_sobrecosto = nota;
                await w.Sintel.Compras.API.requisiciones.crearOrden(uuid, orden, items);
            }
            w.UIManager?.notifySuccess?.('Orden de compra generada correctamente.');
            var bsInstance = w.bootstrap?.Offcanvas?.getInstance(offcanvasEl);
            if (bsInstance) bsInstance.hide();
            RequisicionesList.refresh();
            d.body.dispatchEvent(new CustomEvent('compra-updated'));
        } catch (err) {
            var ayuda = err.data?.error === 'origen_requerido'
                ? ' Vincule una cotización a esta solicitud de compra, o créela desde «Nueva orden» en Órdenes de Compra.' : '';
            showError(mensajeErrorOrden(err.data) + ayuda);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = 'Generar Orden de Compra'; }
        }
    }

    // ─── Event Delegation ────────────────────────────────────────────────

    function initListEvents() {
        d.body.addEventListener('click', async function(e) {
            var btnView = e.target.closest('.btn-view-req');
            var btnEdit = e.target.closest('.btn-edit-req');
            var btnDel = e.target.closest('.btn-delete-req');

            if (btnView) {
                e.preventDefault(); e.stopPropagation();
                var uuid = btnView.getAttribute('data-uuid');
                if (uuid) RequisicionesList.verDetalle(uuid);
                return;
            }
            if (btnEdit) {
                e.preventDefault(); e.stopPropagation();
                if (btnEdit.classList.contains('disabled')) return;
                var uuid2 = btnEdit.getAttribute('data-uuid');
                if (uuid2) RequisicionesList.editar(uuid2);
                return;
            }
            if (btnDel) {
                e.preventDefault(); e.stopPropagation();
                var uuid3 = btnDel.getAttribute('data-uuid');
                if (uuid3) RequisicionesList.eliminar(uuid3);
                return;
            }

            // Toda la fila abre el detalle (los botones siguen ahi para teclado y lectores).
            var fila = e.target.closest('#tabla-requisiciones-compra tbody tr');
            if (fila && fila.dataset.uuid && !e.target.closest('button, a')) {
                RequisicionesList.verDetalle(fila.dataset.uuid);
            }
        });

        d.body.addEventListener('requisicion-changed', function() { RequisicionesList.refresh(); });

        var container = d.querySelector('#offcanvas-container-requisiciones');
        if (!container) return;

        container.addEventListener('click', async function(e) {
            var offcanvasEl = container.querySelector('.offcanvas');
            if (!offcanvasEl) return;
            var uuid = offcanvasEl.getAttribute('data-requisicion-uuid');

            function cerrarYRefrescar(msg) {
                w.UIManager?.notifySuccess?.(msg);
                var bsInstance = w.bootstrap?.Offcanvas?.getInstance(offcanvasEl);
                if (bsInstance) bsInstance.hide();
                RequisicionesList.refresh();
            }

            if (e.target.closest('.btn-req-enviar-aprobacion')) {
                e.preventDefault();
                var confirmed = await w.UIManager?.confirm('¿Enviar esta solicitud de compra a aprobación?');
                if (!confirmed) return;
                try {
                    await w.Sintel.Compras.API.requisiciones.enviarAprobacion(uuid);
                    cerrarYRefrescar('Solicitud de Compra enviada a aprobación.');
                } catch (err) {
                    w.UIManager?.notifyError?.((err.data && err.data.message) || 'Error al enviar a aprobación.');
                }
                return;
            }

            if (e.target.closest('.btn-req-aprobar')) {
                e.preventDefault();
                var confirmedA = await w.UIManager?.confirm('¿Aprobar esta solicitud de compra?');
                if (!confirmedA) return;
                try {
                    await w.Sintel.Compras.API.requisiciones.aprobar(uuid);
                    cerrarYRefrescar('Solicitud de Compra aprobada.');
                } catch (err) {
                    w.UIManager?.notifyError?.((err.data && err.data.message) || 'Error al aprobar.');
                }
                return;
            }

            if (e.target.closest('.btn-req-cancelar')) {
                e.preventDefault();
                var confirmedC = await w.UIManager?.confirm('¿Cancelar esta solicitud de compra? Esta accion no se puede revertir.');
                if (!confirmedC) return;
                try {
                    await w.Sintel.Compras.API.requisiciones.cancelar(uuid);
                    cerrarYRefrescar('Solicitud de Compra cancelada.');
                } catch (err) {
                    w.UIManager?.notifyError?.((err.data && err.data.message) || 'Error al cancelar.');
                }
                return;
            }

            if (e.target.closest('.btn-req-mostrar-rechazar')) {
                e.preventDefault();
                offcanvasEl.querySelector('#req-rechazar-panel')?.classList.remove('d-none');
                offcanvasEl.querySelector('#req-rechazar-panel')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
                return;
            }

            if (e.target.closest('#btn-cancelar-rechazo')) {
                e.preventDefault();
                offcanvasEl.querySelector('#req-rechazar-panel')?.classList.add('d-none');
                return;
            }

            if (e.target.closest('#btn-confirmar-rechazo')) {
                e.preventDefault();
                var motivo = offcanvasEl.querySelector('#req-motivo-rechazo')?.value?.trim();
                if (!motivo) {
                    w.UIManager?.notifyError?.('Debe indicar el motivo del rechazo.');
                    return;
                }
                try {
                    await w.Sintel.Compras.API.requisiciones.rechazar(uuid, motivo);
                    cerrarYRefrescar('Solicitud de Compra rechazada.');
                } catch (err) {
                    w.UIManager?.notifyError?.((err.data && err.data.message) || 'Error al rechazar.');
                }
                return;
            }

            if (e.target.closest('.btn-req-mostrar-generar-orden')) {
                e.preventDefault();
                mostrarPanelGenerarOrden(offcanvasEl);
                return;
            }

            if (e.target.closest('.btn-req-mostrar-vincular-cotizacion')) {
                e.preventDefault();
                var panelVinc = offcanvasEl.querySelector('#req-vincular-cotizacion-panel');
                var selectVinc = offcanvasEl.querySelector('#req-cotizacion-select');
                if (!panelVinc || !selectVinc) return;
                var yaVinculadas = Array.prototype.map.call(
                    offcanvasEl.querySelectorAll('[data-cotizacion-vinculada-uuid]'),
                    function(el) { return el.getAttribute('data-cotizacion-vinculada-uuid'); }
                );
                panelVinc.classList.remove('d-none');
                _cotizacionVincYaVinculadas = yaVinculadas;
                initBuscadorCotizacionVinc(offcanvasEl);
                panelVinc.scrollIntoView({ behavior: 'smooth', block: 'center' });
                return;
            }

            if (e.target.closest('#btn-cancelar-vincular-cotizacion')) {
                e.preventDefault();
                offcanvasEl.querySelector('#req-vincular-cotizacion-panel')?.classList.add('d-none');
                return;
            }

            if (e.target.closest('#btn-confirmar-vincular-cotizacion')) {
                e.preventDefault();
                var cotizacionUuid = offcanvasEl.querySelector('#req-cotizacion-select')?.value;
                var feedbackVinc = offcanvasEl.querySelector('#req-vincular-cotizacion-feedback');
                function showErrorVinc(msg) {
                    if (feedbackVinc) { feedbackVinc.textContent = msg; feedbackVinc.classList.remove('d-none'); }
                }
                if (!cotizacionUuid) { showErrorVinc('Debe seleccionar una cotización.'); return; }
                var btnVinc = offcanvasEl.querySelector('#btn-confirmar-vincular-cotizacion');
                if (btnVinc) { btnVinc.disabled = true; btnVinc.textContent = 'Vinculando...'; }
                try {
                    await w.Sintel.Compras.API.requisiciones.vincularCotizacion(uuid, cotizacionUuid);
                    w.UIManager?.notifySuccess?.('Cotización vinculada correctamente.');
                    RequisicionesList.verDetalle(uuid);
                } catch (err) {
                    showErrorVinc((err.data && err.data.message) || 'Error al vincular la cotización.');
                } finally {
                    if (btnVinc) { btnVinc.disabled = false; btnVinc.textContent = 'Vincular'; }
                }
                return;
            }

            if (e.target.closest('.btn-req-sincronizar-trazabilidad')) {
                e.preventDefault();
                try {
                    const resultado = await w.Sintel.Compras.API.requisiciones.sincronizarTrazabilidad(uuid);
                    if (resultado.cotizacion || resultado.factura) {
                        w.UIManager?.notifySuccess?.('Trazabilidad sincronizada desde el proyecto.');
                    } else {
                        w.UIManager?.notifyInfo?.('No se encontró cotización ni factura asociada al proyecto todavía.')
                            || w.UIManager?.notifySuccess?.('No se encontró cotización ni factura asociada al proyecto todavía.');
                    }
                    RequisicionesList.verDetalle(uuid);
                } catch (err) {
                    w.UIManager?.notifyError?.((err.data && err.data.message) || 'Error al sincronizar trazabilidad.');
                }
                return;
            }

            if (e.target.closest('#btn-cancelar-generar-orden')) {
                e.preventDefault();
                offcanvasEl.querySelector('#req-generar-orden-panel')?.classList.add('d-none');
                return;
            }

            if (e.target.closest('#req-orden-check-all')) {
                var checked = e.target.checked;
                offcanvasEl.querySelectorAll('.req-orden-item-check').forEach(function(cb) { cb.checked = checked; });
                return;
            }

            if (e.target.closest('#btn-confirmar-generar-orden')) {
                e.preventDefault();
                confirmarGenerarOrden(offcanvasEl);
                return;
            }
        });
    }

    // ─── Setup ───────────────────────────────────────────────────────────

    function setup() {
        initTabla();
        initListEvents();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', setup);
    } else {
        setup();
    }

    d.body.addEventListener('tab-activated', function(evt) {
        if (evt?.detail?.tabName !== 'compras') return;
        initTabla();
        if (_tablaInicializada && w.Sintel.Core?.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
        }
    });

    d.body.addEventListener('htmx:afterSettle', function(evt) {
        var target = evt.detail.target;
        if (!target || target.id !== 'offcanvas-container-requisiciones') return;
        setTimeout(function() {
            var offcanvasEl = target.querySelector('.offcanvas');
            if (!offcanvasEl || !w.bootstrap?.Offcanvas) return;
            try {
                w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
                var form = offcanvasEl.querySelector('#requisicion-crear-form');
                if (form) w.Sintel.Compras.initRequisicionForm?.(offcanvasEl);
            } catch (error) {
                console.error('[RequisicionesList] Error abriendo offcanvas HTMX:', error);
            }
        }, 10);
    });

    d.body.addEventListener('htmx:beforeCleanupElement', function(evt) {
        var el = evt?.detail?.elt;
        if (el && el.classList && el.classList.contains('offcanvas') && el.closest('#offcanvas-container-requisiciones')) {
            try {
                if (w.bootstrap?.Offcanvas) {
                    var instance = w.bootstrap.Offcanvas.getInstance(el);
                    if (instance) instance.dispose();
                }
            } catch (e) { console.warn('[RequisicionesList] Error limpiando offcanvas:', e); }
        }
    });

    w.Sintel.Compras.RequisicionesList = RequisicionesList;

})(window, document);
