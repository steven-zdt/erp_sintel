/**
 * venta_list.js — Feature List para Venta
 *
 * Piloto DataTables 3.x + ColumnControl (docs/ux/TABLES_FORMS_RELEASE_GATE.md):
 * la tabla (#tabla-ventas) ahora se puebla via ajax contra
 * POST /api/v1/ventas/dt/ usando Sintel.Core.DataTablesFactory
 * (apps/core/static/core/js/common/datatables.factory.js). Los KPIs
 * (#ventas-panel) siguen siendo un fragmento HTMX server-rendered aparte.
 *
 * Este archivo maneja: init de la tabla, filtros por columna (fila
 * #fila-filtros-ventas), accion de fila (ver detalle, eliminar
 * sincronizada), apertura de offcanvas, y el refresco tras una mutacion
 * (evento 'venta-updated' -- recarga la tabla via ajax.reload y las KPIs
 * via HTMX, sin perder la pagina actual de la tabla).
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Ventas = w.Sintel.Ventas || {};

    var TABLA_SELECTOR = '#tabla-ventas';
    var DT_URL = '/api/v1/ventas/dt/';

    // Un lenguaje por estado: color + icono + frase corta (igual en todos los modulos, ver erp-ui.css).
    var ESTADO = {
        BORRADOR: { clase: 'erp-badge--pending', icono: 'bi-hourglass-split', label: 'Por facturar', ayuda: 'Borrador: aun no se vincula a una factura' },
        FACTURADA_DIAN: { clase: 'erp-badge--ok', icono: 'bi-check-circle-fill', label: 'Facturada', ayuda: 'Vinculada a su factura de venta' },
        ANULADA: { clase: 'erp-badge--danger', icono: 'bi-x-circle-fill', label: 'Anulada', ayuda: 'Anulada: no suma en los totales' },
    };
    var AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function formatMoneda(value) {
        return (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(value)
            : value;
    }

    function iniciales(nombre) {
        var partes = String(nombre || '?').split(/\s+/).filter(function (p) {
            return /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0));
        });
        var texto = (partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '');
        return texto.toUpperCase();
    }

    function colorAvatar(nombre) {
        var h = 0;
        String(nombre || '').split('').forEach(function (c) { h = (h * 31 + c.charCodeAt(0)) >>> 0; });
        return AVATAR_COLORES[h % AVATAR_COLORES.length];
    }

    function diasDesde(iso) {
        var f = new Date(iso + 'T00:00:00');
        if (isNaN(f.getTime())) return null;
        var hoy = new Date();
        hoy.setHours(0, 0, 0, 0);
        return Math.round((hoy - f) / 86400000);
    }

    function textoRelativo(dias) {
        if (dias === null) return '';
        if (dias === 0) return 'hoy';
        if (dias === 1) return 'ayer';
        if (dias > 1 && dias < 30) return 'hace ' + dias + ' días';
        if (dias >= 30 && dias < 365) {
            var m = Math.floor(dias / 30);
            return 'hace ' + m + (m === 1 ? ' mes' : ' meses');
        }
        if (dias < 0) return 'en ' + Math.abs(dias) + (dias === -1 ? ' día' : ' días');
        return '';
    }

    function renderFecha(iso) {
        if (!iso) return '<span class="text-muted">—</span>';
        var parsed = new Date(iso + 'T00:00:00');
        if (isNaN(parsed.getTime())) return escapeHtml(iso);
        var fecha = parsed.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
        var rel = textoRelativo(diasDesde(iso));
        return '<div class="erp-date"><div class="erp-date__main">' + escapeHtml(fecha) + '</div>' +
            (rel ? '<div class="erp-date__rel">' + escapeHtml(rel) + '</div>' : '') + '</div>';
    }

    function renderCliente(data, type, row) {
        var nombre = row.cliente_nombre || '—';
        var nit = row.cliente_documento
            ? '<div class="erp-party__meta">NIT ' + escapeHtml(row.cliente_documento) + '</div>'
            : '';
        return '<div class="erp-party">' +
            '<span class="erp-avatar" style="--avatar-bg:' + colorAvatar(nombre) + '" aria-hidden="true">' + escapeHtml(iniciales(nombre)) + '</span>' +
            '<div class="min-w-0"><div class="erp-party__name text-truncate">' + escapeHtml(nombre) + '</div>' + nit + '</div></div>';
    }

    function renderEstado(value) {
        var e = ESTADO[value] || { clase: '', icono: 'bi-dot', label: value, ayuda: '' };
        return '<span class="erp-badge ' + e.clase + '" title="' + escapeHtml(e.ayuda) + '">' +
            '<i class="bi ' + e.icono + '"></i>' + escapeHtml(e.label) + '</span>';
    }

    // IVA AIU: el IVA va solo sobre la utilidad (la venta lo toma de su cotizacion o de su factura)
    var INSIGNIA_AIU = ' <span class="erp-badge erp-badge--info ms-1" title="IVA AIU: el IVA va solo sobre la utilidad">AIU</span>';

    function renderNumeroFactura(value, type, row) {
        // numero_factura es un campo propio de Venta (referencia de texto,
        // no FK -- clave de matching de la sincronizacion Facturas/Ventas).
        // El boton de eliminar sync sigue usando row.factura_asociada_id (ver renderAcciones).
        var aiu = row && row.aplica_aiu ? INSIGNIA_AIU : '';
        if (!value) return '<span class="text-muted small" title="Aun no tiene factura">Sin factura</span>' + aiu;
        return '<span class="small fw-semibold">' + escapeHtml(value) + '</span>' + aiu;
    }

    function renderTotal(value) {
        return '<div class="erp-money erp-num">' + formatMoneda(value) + '</div>';
    }

    function renderACobrar(value, type, row) {
        // Una venta anulada (p. ej. por la nota credito de su factura) no se cobra.
        if (row.estado === 'ANULADA') {
            return '<div class="erp-money erp-num erp-money--soft" title="Venta anulada: no se cobra">&mdash;</div>';
        }
        // Total menos las retenciones del cliente: si no retiene nada coincide con el total,
        // asi que se atenua para que resalten solo las ventas con retenciones.
        var conRetencion = Number(row.total_retenciones) > 0;
        var titulo = conRetencion
            ? 'Descuenta retenciones por ' + formatMoneda(row.total_retenciones)
            : 'Sin retenciones: se cobra el total';
        return '<div class="erp-money erp-num ' + (conRetencion ? '' : 'erp-money--soft') + '" title="' + escapeHtml(titulo) + '">' + formatMoneda(value) + '</div>';
    }

    function renderAcciones(data, type, row) {
        var verBtn = '<button type="button" class="btn btn-sm btn-outline-secondary btn-ver-venta" ' +
            'data-uuid="' + escapeHtml(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>';
        if (!row.factura_asociada_id) return verBtn;
        var eliminarBtn = '<button type="button" class="btn btn-sm btn-outline-danger ms-1 btn-eliminar-venta-sync solo-admin" ' +
            'data-uuid="' + escapeHtml(row.uuid) + '" data-numero="' + escapeHtml(row.numero_factura || '') + '" ' +
            'title="Eliminar Venta sincronizada (no afecta la Factura)"><i class="bi bi-trash3"></i></button>';
        return verBtn + eliminarBtn;
    }

    var COLUMNS = [
        { data: 'cliente_nombre', title: 'Cliente', render: renderCliente },
        { data: 'fecha_emision', title: 'Fecha', render: function (v) { return renderFecha(v); } },
        { data: 'estado', title: 'Estado', render: function (v) { return renderEstado(v); } },
        { data: 'numero_factura', title: 'Factura', orderable: false, render: renderNumeroFactura },
        { data: 'total_neto', title: 'Total', className: 'text-end', render: function (v) { return renderTotal(v); } },
        { data: 'total_a_cobrar', title: 'A cobrar', className: 'text-end', orderable: false, searchable: false, render: renderACobrar },
        { data: null, title: '', orderable: false, searchable: false, render: renderAcciones },
    ];

    var List = {
        reload: function () {
            d.body.dispatchEvent(new CustomEvent('venta-updated'));
        },

        recargar: function () {
            this.reload();
        },

        abrirDetalle: function (uuid) {
            var url = w.Sintel.Ventas.API.renderDetalle(uuid);
            var container = d.getElementById('offcanvas-container-ventas');
            if (!container) return;
            htmx.ajax('GET', url, { target: '#offcanvas-container-ventas', swap: 'innerHTML' });
        },

        eliminarSincronizada: async function (btn) {
            var uuid = btn.getAttribute('data-uuid');
            var numero = btn.getAttribute('data-numero') || uuid;
            if (!uuid) return;
            var confirmado = await w.UIManager?.confirm(
                'Eliminar la Venta sincronizada de la Factura "' + numero + '"?\n' +
                'La Factura NO se elimina ni se modifica -- solo esta Venta comercial, ' +
                'que volvera a aparecer como pendiente en "Sincronizar y validar facturas".'
            );
            if (!confirmado) return;

            btn.disabled = true;
            w.Sintel.Ventas.API.eliminarSincronizada(uuid)
                .then(function () {
                    List.reload();
                })
                .catch(function (err) {
                    btn.disabled = false;
                    var msg = (err.data && err.data.detail) ? err.data.detail : 'No se pudo eliminar la Venta.';
                    var feedEl = d.getElementById('feedback-ventas-list');
                    if (feedEl) {
                        feedEl.className = 'alert alert-danger mb-2';
                        feedEl.textContent = msg;
                        feedEl.classList.remove('d-none');
                    }
                });
        },
    };

    w.Sintel.Ventas.List = List;

    // ── Acciones de fila (delegado sobre la tabla, sobrevive a cada draw) ──

    function attachTableListeners() {
        var tabla = d.querySelector(TABLA_SELECTOR);
        if (!tabla) return;

        tabla.addEventListener('click', function (ev) {
            var btnVer = ev.target.closest('.btn-ver-venta');
            if (btnVer) {
                ev.preventDefault();
                var uuid = btnVer.dataset.uuid;
                if (uuid) List.abrirDetalle(uuid);
                return;
            }

            var btnEliminar = ev.target.closest('.btn-eliminar-venta-sync');
            if (btnEliminar) {
                ev.preventDefault();
                List.eliminarSincronizada(btnEliminar);
                return;
            }

            // Toda la fila abre el detalle (el boton del ojo sigue ahi para teclado y lectores).
            var fila = ev.target.closest('tbody tr');
            if (fila && fila.dataset.uuid) List.abrirDetalle(fila.dataset.uuid);
        });
    }

    // ── Filtros por columna (fila #fila-filtros-ventas) ─────────────────────
    // DataTables reescribe el <thead> completo al inicializarse (lo trata como
    // fila de cabecera secundaria y sustituye su contenido por titulo+boton de
    // orden) -- cualquier <input>/<select> puesto ahi como HTML estatico queda
    // destruido antes de que este modulo pueda engancharlo. Por eso la fila de
    // filtros se construye e inserta en JS DESPUES de crear el DataTable
    // (que solo reconstruye el thead una vez, al iniciar -- los redraws
    // posteriores por busqueda/orden/paginacion no lo vuelven a tocar).

    function filaFiltrosHtml() {
        return '<tr id="fila-filtros-ventas" class="table-light">' +
            '<th><input type="text" class="form-control form-control-sm" id="filtro-venta-cliente" placeholder="Filtrar cliente..."></th>' +
            '<th><div class="d-flex gap-1">' +
            '<input type="date" class="form-control form-control-sm" id="filtro-venta-fecha-desde" title="Desde">' +
            '<input type="date" class="form-control form-control-sm" id="filtro-venta-fecha-hasta" title="Hasta">' +
            '</div></th>' +
            '<th><select class="form-select form-select-sm" id="filtro-venta-estado">' +
            '<option value="">Todas</option>' +
            '<option value="BORRADOR">Borrador</option>' +
            '<option value="FACTURADA_DIAN">Facturada DIAN</option>' +
            '<option value="ANULADA">Anulada</option>' +
            '</select></th>' +
            '<th><input type="text" class="form-control form-control-sm" id="filtro-venta-numero-factura" placeholder="Filtrar número..."></th>' +
            '<th><div class="d-flex gap-1">' +
            '<input type="number" class="form-control form-control-sm" id="filtro-venta-total-min" placeholder="Min">' +
            '<input type="number" class="form-control form-control-sm" id="filtro-venta-total-max" placeholder="Max">' +
            '</div></th>' +
            '<th></th>' +
            '<th><select class="form-select form-select-sm" id="filtro-venta-iva" title="Modalidad del IVA">' +
            '<option value="">IVA: todas</option>' +
            '<option value="true">IVA AIU</option>' +
            '<option value="false">IVA normal</option>' +
            '</select></th>' +
            '</tr>';
    }

    function insertarFilaFiltros() {
        var thead = d.querySelector(TABLA_SELECTOR + ' thead');
        if (!thead || d.getElementById('filtro-venta-cliente')) return;
        thead.insertAdjacentHTML('beforeend', filaFiltrosHtml());
    }

    function debounce(fn, delay) {
        var timer = null;
        return function () {
            var args = arguments;
            clearTimeout(timer);
            timer = setTimeout(function () { fn.apply(null, args); }, delay);
        };
    }

    function bindFiltrosColumna() {
        var Factory = w.Sintel.Core.DataTablesFactory;

        var inputCliente = d.getElementById('filtro-venta-cliente');
        if (inputCliente) {
            inputCliente.addEventListener('keyup', debounce(function () {
                Factory.columnSearch(TABLA_SELECTOR, 0, inputCliente.value);
            }, 400));
        }

        var fechaDesde = d.getElementById('filtro-venta-fecha-desde');
        var fechaHasta = d.getElementById('filtro-venta-fecha-hasta');
        function aplicarRangoFecha() {
            Factory.columnRangeSearch(TABLA_SELECTOR, 1, fechaDesde.value, fechaHasta.value);
        }
        if (fechaDesde) fechaDesde.addEventListener('change', aplicarRangoFecha);
        if (fechaHasta) fechaHasta.addEventListener('change', aplicarRangoFecha);

        var selectEstado = d.getElementById('filtro-venta-estado');
        if (selectEstado) {
            selectEstado.addEventListener('change', function () {
                Factory.columnSearch(TABLA_SELECTOR, 2, selectEstado.value);
            });
        }

        // Columna 6 (acciones): el servidor la filtra por aplica_aiu (VentaViewSet.dt)
        var selectIva = d.getElementById('filtro-venta-iva');
        if (selectIva) {
            selectIva.addEventListener('change', function () {
                Factory.columnSearch(TABLA_SELECTOR, 6, selectIva.value);
            });
        }

        var inputNumeroFactura = d.getElementById('filtro-venta-numero-factura');
        if (inputNumeroFactura) {
            inputNumeroFactura.addEventListener('keyup', debounce(function () {
                Factory.columnSearch(TABLA_SELECTOR, 3, inputNumeroFactura.value);
            }, 400));
        }

        var totalMin = d.getElementById('filtro-venta-total-min');
        var totalMax = d.getElementById('filtro-venta-total-max');
        function aplicarRangoTotal() {
            Factory.columnRangeSearch(TABLA_SELECTOR, 4, totalMin.value, totalMax.value);
        }
        if (totalMin) totalMin.addEventListener('keyup', debounce(aplicarRangoTotal, 400));
        if (totalMax) totalMax.addEventListener('keyup', debounce(aplicarRangoTotal, 400));
    }

    // ── Filtro por estado desde las tarjetas ────────────────────────────
    // Las tarjetas (#ventas-panel) se re-renderizan por HTMX en cada cambio: el estado activo
    // vive aqui y se vuelve a pintar tras cada swap.

    var estadoActivo = '';

    function pintarTarjetas() {
        d.querySelectorAll('#ventas-panel [data-estado]').forEach(function (card) {
            var activa = card.dataset.estado === estadoActivo;
            card.classList.toggle('is-active', activa);
            card.setAttribute('aria-pressed', activa ? 'true' : 'false');
        });
        var chip = d.getElementById('ventas-filtro-chip');
        var hint = d.getElementById('ventas-filtro-hint');
        var texto = d.getElementById('ventas-filtro-chip-texto');
        if (chip && hint && texto) {
            chip.classList.toggle('d-none', !estadoActivo);
            hint.classList.toggle('d-none', !!estadoActivo);
            if (estadoActivo) texto.textContent = 'Mostrando: ' + (ESTADO[estadoActivo] || {}).label;
        }
    }

    function filtrarPorEstado(estado) {
        estadoActivo = estado || '';
        var select = d.getElementById('filtro-venta-estado');
        if (select) select.value = estadoActivo;
        w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 2, estadoActivo);
        pintarTarjetas();
    }

    function bindFiltroEstado() {
        var panel = d.getElementById('ventas-panel');
        if (panel) {
            panel.addEventListener('click', function (ev) {
                var card = ev.target.closest('[data-estado]');
                if (!card) return;
                // Un segundo clic en la tarjeta activa quita el filtro.
                filtrarPorEstado(card.dataset.estado === estadoActivo ? '' : card.dataset.estado);
            });
        }
        d.body.addEventListener('htmx:afterSwap', function (ev) {
            if (ev.target && ev.target.id === 'ventas-panel') pintarTarjetas();
        });
        var quitar = d.getElementById('ventas-filtro-quitar');
        if (quitar) quitar.addEventListener('click', function () { filtrarPorEstado(''); });

        var select = d.getElementById('filtro-venta-estado');
        if (select) {
            select.addEventListener('change', function () {
                estadoActivo = select.value;
                pintarTarjetas();
            });
        }

        var toggle = d.getElementById('btn-filtros-avanzados');
        var modulo = d.getElementById('tab-ventas-content');
        if (toggle && modulo) {
            toggle.addEventListener('click', function () {
                var abierto = modulo.classList.toggle('filtros-abiertos');
                toggle.setAttribute('aria-expanded', abierto ? 'true' : 'false');
            });
        }
    }

    // ── Init tabla + eventos globales ────────────────────────────────────

    function initTabla() {
        w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
            pageLength: 20,
            order: [[1, 'desc']],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-bag-plus"></i>' +
                '<strong>Aún no hay ventas registradas</strong>' +
                'Crea la primera con el botón «Nueva venta».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos ventas con ese filtro</strong>' +
                'Prueba otra búsqueda o quita el filtro activo.</div>',
        });
        insertarFilaFiltros();
        attachTableListeners();
        bindFiltrosColumna();
        bindFiltroEstado();
    }

    function bindRefresh() {
        var btn = d.getElementById('btn-refresh-ventas');
        if (btn) btn.addEventListener('click', function () { List.reload(); });
    }

    function bindVentaUpdated() {
        d.body.addEventListener('venta-updated', function () {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
        });
    }

    function setup() {
        initTabla();
        bindRefresh();
        bindVentaUpdated();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', setup);
    } else {
        setup();
    }

})(window, document);
