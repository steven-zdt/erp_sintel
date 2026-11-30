// @ts-nocheck
/**
 * cotizaciones.table.js — Tabla "Cotizaciones" es DataTables 3.x
 * (#tabla-cotizaciones-principal, mismo patron ya validado en Ventas/
 * Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/
 * Proyectos/Inventario/Contabilidad -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/cotizaciones/dt/ (CotizacionViewSet.dt()). Tabulator
 * retirado. Los KPIs (Total/Borrador/Enviada/Aceptada/Vencidas/Monto)
 * siguen server-rendered via HTMX (kpis_cotizaciones.html,
 * CotizacionKpisView) -- antes se computaban client-side sobre TODAS las
 * filas ya cargadas por Tabulator, incompatible con paginacion server-side.
 *
 * Namespace: window.Sintel.Cotizaciones.table
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Cotizaciones = w.Sintel.Cotizaciones || {};

  var MOD = '[cotizaciones.table]';
  var TABLA_SELECTOR = '#tabla-cotizaciones-principal';
  var DT_URL = '/api/v1/cotizaciones/dt/';
  var _inicializada = false;

  // ── Formatters ──────────────────────────────────────────────────────────────

  function escapeHtml(str) {
    var div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    // innerHTML no escapa comillas y el resultado tambien va dentro de atributos (title="...").
    return div.innerHTML.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function fmtMoneda(v) {
    var n = parseFloat(v);
    if (isNaN(n)) return '—';
    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
      return w.DOMUtils.formatCurrency(n, { minimumFractionDigits: 0, maximumFractionDigits: 0 });
    }
    return new Intl.NumberFormat('es-CO', {
      style: 'currency', currency: 'COP',
      minimumFractionDigits: 0, maximumFractionDigits: 0
    }).format(n);
  }

  // Fecha con su cercania ("hoy", "en 3 días", "hace 5 días") para leer los plazos de un vistazo.
  function relativo(v) {
    var hoy = new Date(); hoy.setHours(0, 0, 0, 0);
    var dias = Math.round((new Date(v + 'T00:00:00') - hoy) / 86400000);
    if (dias === 0) return 'hoy';
    if (dias === 1) return 'mañana';
    if (dias === -1) return 'ayer';
    return dias > 0 ? 'en ' + dias + ' días' : 'hace ' + (-dias) + ' días';
  }

  function fmtFecha(v) {
    if (!v) return '<span class="text-muted">—</span>';
    try {
      var fecha = new Date(v + 'T00:00:00');
      return fecha.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
    } catch (_) { return escapeHtml(v); }
  }

  // Los codigos de estado (BORRADOR, ENVIADA, APROBADA, RECHAZADA, ARCHIVADA) los fija el modelo; la etiqueta
  // visible viene del servidor (configurable) y, si falta, la de aqui.
  var BADGE_ESTADO = {
    BORRADOR: ['', 'bi-pencil-square', 'Por enviar'],
    ENVIADA: ['erp-badge--pending', 'bi-send', 'Esperando respuesta'],
    APROBADA: ['erp-badge--ok', 'bi-check-circle-fill', 'Aprobada'],
    RECHAZADA: ['erp-badge--danger', 'bi-x-octagon-fill', 'Rechazada'],
    ARCHIVADA: ['', 'bi-archive', 'Archivada'],
  };

  function renderEstado(data, type, row) {
    var cfg = BADGE_ESTADO[row.estado] || ['', 'bi-question-circle', row.estado || '—'];
    var display = row.estado_display || cfg[2];
    return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(display) + '</span>';
  }

  var TIPO_MAP = { PRODUCTOS: 'Productos', SERVICIOS: 'Servicios', MIXTO: 'Mixto' };

  function renderNumero(data, type, row) {
    // Las creadas en el ERP guardan como numero solo el consecutivo («1»): se muestra su codigo (STS…).
    // Las importadas conservan su numero original.
    var num = row.numero_cotizacion || '—';
    if (/^\d+$/.test(num) && row.codigo_unico) num = row.codigo_unico;
    var tipoLabel = TIPO_MAP[row.tipo_cotizacion] || row.tipo_cotizacion;
    var tipoHtml = tipoLabel ? '<span class="erp-badge"><i class="bi bi-tag"></i>' + escapeHtml(tipoLabel) + '</span>' : '';
    return '<div class="lh-sm"><div class="fw-semibold">' + escapeHtml(num) + '</div>' +
      '<div class="mt-1">' + tipoHtml + '</div></div>';
  }

  function iniciales(nombre) {
    var partes = String(nombre || '?').trim().split(/\s+/);
    return ((partes[0] || '?')[0] + (partes.length > 1 ? partes[1][0] : '')).toUpperCase();
  }

  function renderCliente(data, type, row) {
    var nombre = row.cliente_razon_social || row.cliente_nombre || '—';
    return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#6366f1" aria-hidden="true">' + escapeHtml(iniciales(nombre)) + '</span>' +
      '<div class="erp-party__name text-truncate" style="max-width:220px" title="' + escapeHtml(nombre) + '">' + escapeHtml(nombre) + '</div></div>';
  }

  function renderEmision(v) {
    if (!v) return '<span class="text-muted">—</span>';
    return '<div class="erp-date lh-sm"><div class="erp-date__main">' + fmtFecha(v) + '</div><div class="erp-date__rel">' + relativo(v) + '</div></div>';
  }

  function renderVencimiento(data, type, row) {
    var v = row.fecha_vencimiento;
    if (!v) return '<span class="text-muted">Sin vencimiento</span>';
    var hoy = new Date();
    hoy.setHours(0, 0, 0, 0);
    var fecha = new Date(v + 'T00:00:00');
    var abierto = row.estado === 'BORRADOR' || row.estado === 'ENVIADA';
    if (abierto && fecha < hoy) {
      return '<div class="erp-date lh-sm"><div class="erp-date__main text-danger fw-semibold"><i class="bi bi-exclamation-triangle-fill me-1"></i>' + fmtFecha(v) + '</div>' +
        '<div class="erp-date__rel text-danger">Vencida ' + relativo(v) + '</div></div>';
    }
    return '<div class="erp-date lh-sm"><div class="erp-date__main">' + fmtFecha(v) + '</div>' +
      (abierto ? '<div class="erp-date__rel">' + relativo(v) + '</div>' : '') + '</div>';
  }

  function renderTotal(value) {
    return '<span class="erp-money erp-num">' + fmtMoneda(value) + '</span>';
  }

  // Maquina de estados real (Cotizacion.Estado.TRANSICIONES_VALIDAS,
  // business_service.py): BORRADOR->ENVIADA (gated por PDF, endpoint
  // generar-pdf/), BORRADOR|ENVIADA->APROBADA por decision del cliente
  // (aprobar-cliente/, formulario en el panel de detalle) y ENVIADA->RECHAZADA.
  // volver-a-borrador/archivar quedan disponibles por API.
  function renderAcciones(data, type, row) {
    var uuid = row.uuid || '';
    if (!uuid) return '<span class="text-muted small">—</span>';
    var estado = row.estado;
    var u = escapeHtml(uuid);
    var html = '<div class="btn-group btn-group-sm" role="group">';

    // Editar: solo BORRADOR admite edicion de cabecera/items
    // (CotizacionService.actualizar_cotizacion() rechaza cualquier otro estado).
    if (estado === 'BORRADOR') {
      html += '<button class="btn btn-outline-secondary btn-edit-cotizacion solo-admin" data-uuid="' + u + '" title="Editar" aria-label="Editar cotización"><i class="bi bi-pencil"></i></button>';
    }
    html += '<button class="btn btn-outline-secondary btn-detail-cotizacion" data-uuid="' + u + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>';
    html += '<button class="btn btn-outline-secondary btn-pdf-cotizacion" data-uuid="' + u + '" title="Descargar PDF" aria-label="Descargar PDF"><i class="bi bi-file-pdf"></i></button>';

    if (estado === 'BORRADOR') {
      html += '<button class="btn btn-outline-primary btn-send-cotizacion" data-uuid="' + u + '" title="Enviar al cliente (genera el PDF)" aria-label="Enviar al cliente"><i class="bi bi-send"></i></button>';
    }
    if (estado === 'BORRADOR' || estado === 'ENVIADA') {
      html += '<button class="btn btn-outline-success btn-approve-cotizacion solo-admin" data-uuid="' + u + '" title="Marcar como aprobada por el cliente" aria-label="Marcar como aprobada por el cliente"><i class="bi bi-check-circle"></i></button>';
    }
    if (estado === 'ENVIADA') {
      html += '<button class="btn btn-outline-danger btn-reject-cotizacion" data-uuid="' + u + '" title="El cliente la rechazó" aria-label="Marcar como rechazada"><i class="bi bi-x-circle"></i></button>';
    }

    // G8-01: una cotizacion APROBADA con servicios se convierte en proyecto desde la pantalla.
    if (estado === 'APROBADA') {
      html += '<button class="btn btn-outline-success btn-soporte-cotizacion solo-admin" data-uuid="' + u + '" title="Aprobación u orden de compra del cliente" aria-label="Anexar aprobación u orden de compra"><i class="bi bi-paperclip"></i></button>';
      if (!row.factura_numero) {
        html += '<button class="btn btn-outline-primary btn-factura-cotizacion solo-admin" data-uuid="' + u + '" title="Asociar factura de venta" aria-label="Asociar factura de venta"><i class="bi bi-receipt"></i></button>';
      }
      if (!row.requisicion_numero) {
        html += '<button class="btn btn-outline-secondary btn-requisicion-cotizacion solo-escritura" data-uuid="' + u + '" title="Generar requisición de compra (opcional)" aria-label="Generar requisición de compra"><i class="bi bi-clipboard-plus"></i></button>';
      }
      if (!row.proyecto_codigo) {
        html += '<button class="btn btn-outline-primary btn-proyecto-cotizacion solo-admin" data-uuid="' + u + '" title="Crear proyecto con los servicios" aria-label="Crear proyecto"><i class="bi bi-kanban"></i></button>';
      }
    }

    // Eliminar: solo BORRADOR/ENVIADA (APROBADA/RECHAZADA/ARCHIVADA nunca admiten hard delete).
    if (estado === 'BORRADOR' || estado === 'ENVIADA') {
      html += '<button class="btn btn-outline-danger btn-delete-cotizacion solo-admin" data-uuid="' + u + '" title="Eliminar" aria-label="Eliminar cotización"><i class="bi bi-trash"></i></button>';
    }

    html += '</div>';
    return html;
  }

  // Lo que cada cotizacion ha abierto: factura, requisicion de compra y proyecto.
  function renderProcesos(data, type, row) {
    var items = [
      [row.factura_numero, 'bi-receipt', 'Factura'],
      [row.requisicion_numero, 'bi-clipboard-check', 'Requisición'],
      [row.proyecto_codigo, 'bi-kanban', 'Proyecto'],
    ].filter(function (p) { return p[0]; });
    if (!items.length) return '<span class="text-muted">—</span>';
    return '<div class="d-flex flex-column align-items-start gap-1">' + items.map(function (p) {
      return '<span class="erp-badge erp-badge--ok" title="' + p[2] + '"><i class="bi ' + p[1] + '"></i>' + escapeHtml(p[0]) + '</span>';
    }).join('') + '</div>';
  }

  var COLUMNS = [
    { data: null, title: 'Cotizacion', render: renderNumero },
    { data: null, title: 'Cliente', render: renderCliente },
    { data: 'fecha_emision', title: 'Emitida', render: function (v) { return renderEmision(v); } },
    { data: null, title: 'Vence', render: renderVencimiento },
    { data: null, title: 'Estado', render: renderEstado },
    { data: 'total_con_impuestos', title: 'Total', className: 'text-end', render: function (v) { return renderTotal(v); } },
    { data: 'factura_numero', title: 'Procesos', render: renderProcesos },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
  ];

  // ── Busqueda global (input ya existente en el toolbar, redirigido a
  // Factory.search() -- antes lo manejaba Tabulator via searchInputSelector) ──

  function initSearchInput() {
    var input = d.getElementById('search-cotizacion');
    if (!input || input.dataset.bound === 'true') return;
    input.dataset.bound = 'true';
    var timer = null;
    input.addEventListener('keyup', function () {
      clearTimeout(timer);
      var value = this.value;
      timer = setTimeout(function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.search(TABLA_SELECTOR, value);
        }
      }, 400);
    });
  }

  // ── Filtro desde las tarjetas ────────────────────────────────────────────
  // Filtra por la columna Estado (4). Las tarjetas se re-renderizan por HTMX: el filtro activo vive aqui y
  // se repinta tras cada swap.

  var ETIQUETA_FILTRO = { BORRADOR: 'Por enviar', ENVIADA: 'Esperando respuesta', APROBADA: 'Aprobadas', RECHAZADA: 'Rechazadas' };
  var filtroActivo = '';

  function pintarFiltro() {
    d.querySelectorAll('#cotizaciones-kpis-panel [data-estado]').forEach(function (card) {
      var activa = card.dataset.estado === filtroActivo;
      card.classList.toggle('is-active', activa);
      card.setAttribute('aria-pressed', activa ? 'true' : 'false');
    });
    var chip = d.getElementById('cotizaciones-filtro-chip');
    var hint = d.getElementById('cotizaciones-filtro-hint');
    var texto = d.getElementById('cotizaciones-filtro-chip-texto');
    if (chip && hint && texto) {
      chip.classList.toggle('d-none', !filtroActivo);
      hint.classList.toggle('d-none', !!filtroActivo);
      if (filtroActivo) texto.textContent = 'Mostrando: ' + ETIQUETA_FILTRO[filtroActivo];
    }
  }

  function filtrarPorEstado(estado) {
    filtroActivo = estado || '';
    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 4, filtroActivo);
    }
    pintarFiltro();
  }

  function initFiltrosEstado() {
    var panel = d.getElementById('cotizaciones-kpis-panel');
    if (!panel || panel.dataset.bound === 'true') return;
    panel.dataset.bound = 'true';
    panel.addEventListener('click', function (e) {
      var card = e.target.closest('[data-estado]');
      if (!card) return;
      // Un segundo clic en la tarjeta activa quita el filtro.
      filtrarPorEstado(card.dataset.estado === filtroActivo ? '' : card.dataset.estado);
    });
    d.body.addEventListener('htmx:afterSwap', function (e) {
      if (e.target && e.target.id === 'cotizaciones-kpis-panel') pintarFiltro();
    });
    var quitar = d.getElementById('cotizaciones-filtro-quitar');
    if (quitar) quitar.addEventListener('click', function () { filtrarPorEstado(''); });
  }

  // ── Inicializar Tabla ─────────────────────────────────────────────────────

  function initTable() {
    if (_inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
      pageLength: 20,
      order: [[2, 'desc']],
      createdRow: function (row, data) { row.dataset.uuid = data.uuid || ''; row.dataset.estado = data.estado || ''; },
      emptyTable: '<div class="erp-empty"><i class="bi bi-file-earmark-text"></i>' +
        '<strong>Aún no tienes cotizaciones</strong>' +
        'Crea la primera con el botón «Nueva cotización».</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos cotizaciones con ese filtro</strong>' +
        'Prueba otra búsqueda o quita el filtro activo.</div>',
    });
    initGridEvents();
    initFiltrosEstado();
    initSearchInput();
    _inicializada = true;
    console.log(MOD + ' Tabla inicializada');
  }

  // ── Event Delegation ──────────────────────────────────────────────────────
  // Delegado sobre document.body (persistente -- la tabla se recrea via
  // ajax.reload(), nunca via innerHTML swap de un contenedor).

  function initGridEvents() {
    d.body.addEventListener('click', function (e) {
      if (!e.target.closest(TABLA_SELECTOR)) return;
      // Toda la fila abre el detalle (los botones siguen ahi para teclado y lectores).
      var fila = e.target.closest('tbody tr');
      if (fila && fila.dataset.uuid && !e.target.closest('button, a')) {
        var ver = fila.querySelector('.btn-detail-cotizacion');
        if (ver) ver.click();
        return;
      }
      var btn = e.target.closest('button[data-uuid]');
      if (!btn) return;
      e.stopPropagation();
      var uuid = btn.getAttribute('data-uuid');
      if (!uuid) return;

      var api = w.Sintel.Cotizaciones.api;
      if (!api) return;

      var htmxUrl = null;
      if (btn.classList.contains('btn-edit-cotizacion')) {
        htmxUrl = api.offcanvasEditarUrl(uuid);
      } else if (btn.classList.contains('btn-detail-cotizacion')) {
        htmxUrl = api.offcanvasDetalleUrl(uuid);
      } else if (btn.classList.contains('btn-pdf-cotizacion')) {
        window.open(api.exportarPdfUrl(uuid), '_blank');
        return;
      } else if (btn.classList.contains('btn-delete-cotizacion')) {
        w.Sintel.Cotizaciones.ui.confirmarEliminar(uuid);
        return;
      } else if (btn.classList.contains('btn-send-cotizacion')) {
        w.Sintel.Cotizaciones.ui.confirmarEnviar(uuid);
        return;
      } else if (btn.classList.contains('btn-approve-cotizacion')) {
        htmxUrl = api.offcanvasDetalleUrl(uuid) + '?aprobar=1';
      } else if (btn.classList.contains('btn-soporte-cotizacion')) {
        htmxUrl = api.offcanvasDetalleUrl(uuid);
      } else if (btn.classList.contains('btn-factura-cotizacion')) {
        htmxUrl = api.offcanvasDetalleUrl(uuid) + '?facturar=1';
      } else if (btn.classList.contains('btn-reject-cotizacion')) {
        w.Sintel.Cotizaciones.ui.confirmarRechazar(uuid);
        return;
      } else if (btn.classList.contains('btn-requisicion-cotizacion')) {
        w.Sintel.Cotizaciones.ui.generarRequisicion(uuid);
        return;
      } else if (btn.classList.contains('btn-proyecto-cotizacion')) {
        w.Sintel.Cotizaciones.ui.confirmarCrearProyecto(uuid);
        return;
      }

      if (htmxUrl) {
        var trigger = d.createElement('button');
        trigger.setAttribute('hx-get', htmxUrl);
        trigger.setAttribute('hx-target', '#offcanvas-container');
        d.body.appendChild(trigger);
        if (w.htmx) w.htmx.process(trigger);
        trigger.click();
        trigger.remove();
      }
    });
  }

  // ── Export ────────────────────────────────────────────────────────────────

  w.Sintel.Cotizaciones.table = {
    init: initTable,
    refresh: function () {
      if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
        w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
      }
      // Los KPIs siguen server-rendered via HTMX (kpis_cotizaciones.html).
      d.body.dispatchEvent(new CustomEvent('cotizacion-updated'));
    },
    redraw: function () {
      var dt = w.Sintel.Core && w.Sintel.Core.DataTablesFactory && w.Sintel.Core.DataTablesFactory.get(TABLA_SELECTOR);
      if (dt) dt.columns.adjust();
    },
    getInstance: function () {
      return w.Sintel.Core && w.Sintel.Core.DataTablesFactory && w.Sintel.Core.DataTablesFactory.get(TABLA_SELECTOR);
    }
  };

})(window, document);
