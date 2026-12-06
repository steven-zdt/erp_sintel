// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * cuentas_pagar_list.js - Submodulo Cuentas por Pagar List
 *
 * Tabla "Cuentas por Pagar" (#tabla-cuentas-pagar) es DataTables 3.x, pero
 * poblada via un endpoint MANUAL (POST /api/v1/proveedores/cuentas-pagar/dt/,
 * CuentasPagarViewSet.dt()) que NO pasa por Sintel.Core.DataTablesFactory
 * para su logica server-side -- la fuente (CuentasPagarSelector.
 * qs_list_unificado()) es una lista Python que mezcla Factura(COMPRA) +
 * CuentasPagar, no un QuerySet real (ver docstring del selector), asi que
 * DataTableServer (apps/shared/datatable.py) no aplica sin trabajo aparte.
 * Solo se usa DataTablesFactory.create()/reload() para el lado cliente (la
 * inicializacion de DataTables en si) -- el contrato JSON {draw,
 * recordsTotal, recordsFiltered, data} ya lo arma el ViewSet a mano.
 * CuentasPagarTable/CuentasPagarTableView (django-tables2) retirados.
 *
 * Los chips de estado (Todas/Sin Pago/Pago Parcial/Pagadas/Vencidas) viajan
 * por query string en la URL del ajax (igual que ?naturaleza= en
 * facturas_list.js), no por el body de DataTables -- son filtros top-level,
 * no un filtro por columna.
 *
 * PLAN_SSOT_PAGOS_FACTURACION.md, Fase 3b: pantalla de solo lectura -- toda
 * obligacion nace de una Factura y se abona desde ahi (Facturas, Fase 3a).
 * Acciones: "Registrar pago" (ADMIN/OPERADOR, con saldo; Entrega 1 de CxP, paridad con Cartera) y "Ver detalle"
 * cuentas_pagar_editor.js ya abre en modo=ver); Abonar/Pagar/Eliminar se
 * retiraron de esta lista.
 */
(function (w, d) {
  'use strict';

  const MOD = '[proveedores:cuentas-pagar]';
  const TABLA_SELECTOR = '#tabla-cuentas-pagar';
  const DT_URL_BASE = '/api/v1/proveedores/cuentas-pagar/dt/';
  const KPI_URL = '/api/v1/proveedores/cuentas-pagar/dashboard-kpis/';
  let kpiBound = false;
  let _tablaInicializada = false;
  let _filtroActivo = { estado: '', vencidas: false };

  function escapeHtml(str) {
    var div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function _fmtCop(v) {
    const n = parseFloat(v) || 0;
    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
      return '$' + w.DOMUtils.formatCurrency(Math.round(n), { minimumFractionDigits: 0, maximumFractionDigits: 0, showSymbol: false });
    }
    return '$' + Math.round(n).toLocaleString('es-CO');
  }

  // ── DataTables (tabla "Cuentas por Pagar") ──────────────────────────────

  var AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];

  function iniciales(nombre) {
    var partes = String(nombre || '?').split(/\s+/).filter(function (p) {
      return /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0));
    });
    return ((partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '')).toUpperCase();
  }

  function colorAvatar(nombre) {
    var h = 0;
    String(nombre || '').split('').forEach(function (ch) { h = (h * 31 + ch.charCodeAt(0)) >>> 0; });
    return AVATAR_COLORES[h % AVATAR_COLORES.length];
  }

  function renderNumeroFactura(value, type, row) {
    var etiqueta = row && row.tipo_deuda === 'PRESTAMO_SOCIO'
      ? '<div><span class="erp-badge erp-badge--info" title="Préstamo de un socio a la empresa (entró por el banco)">' +
        '<i class="bi bi-person-heart"></i>Préstamo de socio</span></div>'
      : '';
    return '<span class="fw-semibold erp-num">' + escapeHtml(value || 'S/N') + '</span>' + etiqueta;
  }

  function renderProveedorNombre(data, type, row) {
    if (!row.proveedor_nombre) return '<span class="text-muted small">—</span>';
    var nit = row.proveedor_nit ? '<div class="erp-party__meta">NIT ' + escapeHtml(row.proveedor_nit) + '</div>' : '';
    return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:' + colorAvatar(row.proveedor_nombre) + '" aria-hidden="true">' +
      escapeHtml(iniciales(row.proveedor_nombre)) + '</span><div class="min-w-0" style="max-width:230px">' +
      '<div class="erp-party__name text-truncate" title="' + escapeHtml(row.proveedor_nombre) + '">' + escapeHtml(row.proveedor_nombre) + '</div>' + nit + '</div></div>';
  }

  // "Vence" dice lo importante: cuanto falta o cuanto lleva vencida.
  function renderFechaVencimiento(data, type, row) {
    if (!row.fecha_vencimiento) return '<span class="text-muted small">—</span>';
    var fecha = new Date(row.fecha_vencimiento + 'T00:00:00');
    var texto = isNaN(fecha.getTime()) ? escapeHtml(row.fecha_vencimiento)
      : fecha.toLocaleDateString('es-CO', { day: 'numeric', month: 'short', year: 'numeric' }).replace(/\./g, '');
    var nota = '';
    if (row.estado_pago !== 'PAGADA' && !row.pago_no_gestionado && !isNaN(fecha.getTime())) {
      var hoy = new Date(); hoy.setHours(0, 0, 0, 0);
      var dias = Math.round((hoy - fecha) / 86400000);
      if (dias > 0) nota = '<div class="erp-date__rel" style="color:var(--erp-danger);font-weight:600">vencida hace ' + dias + (dias === 1 ? ' día' : ' días') + '</div>';
      else if (dias === 0) nota = '<div class="erp-date__rel" style="color:var(--erp-pending);font-weight:600">vence hoy</div>';
      else nota = '<div class="erp-date__rel">en ' + Math.abs(dias) + (dias === -1 ? ' día' : ' días') + '</div>';
    }
    return '<div class="erp-date"><div class="erp-date__main">' + texto + '</div>' + nota + '</div>';
  }

  // "Emitida": la fecha de la factura tal como la da el servidor (hora de Colombia), sin correrla de dia.
  function renderFechaEmision(data) {
    if (!data) return '<span class="text-muted small">—</span>';
    var iso = String(data).slice(0, 10);
    var fecha = new Date(iso + 'T00:00:00');
    var texto = isNaN(fecha.getTime()) ? iso
      : fecha.toLocaleDateString('es-CO', { day: 'numeric', month: 'short', year: 'numeric' }).replace(/\./g, '');
    return '<div class="erp-date"><div class="erp-date__main">' + escapeHtml(texto) + '</div></div>';
  }

  function renderTotal(v) {
    return '<span class="erp-num">' + _fmtCop(v) + '</span>';
  }

  function renderSaldo(data, type, row) {
    if (row.pago_no_gestionado) return '<span class="erp-num text-muted">—</span>';
    var monto = _fmtCop(data);
    if (row.estado_pago === 'PAGADA' || parseFloat(data) <= 0) {
      return '<span class="erp-num text-muted">' + monto + '</span>';
    }
    return '<span class="erp-num fw-bold" style="color:var(--erp-pending)">' + monto + '</span>';
  }

  function renderEstadoPago(data, type, row) {
    if (row.pago_no_gestionado) return '<span class="erp-badge" title="Periodo histórico: el ERP no gestiona el pago de este documento"><i class="bi bi-archive"></i>No gestionado</span>';
    if (row.estado_pago === 'PAGADA') return '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Pagada</span>';
    if (row.estado_pago === 'PARCIAL') return '<span class="erp-badge erp-badge--info"><i class="bi bi-pie-chart"></i>Pago parcial</span>';
    return '<span class="erp-badge erp-badge--pending"><i class="bi bi-hourglass-split"></i>Sin pago</span>';
  }

  function renderAcciones(data, type, row) {
    var botones = '<button type="button" class="btn btn-outline-secondary btn-ver-cuentas-pagar" ' +
      'data-uuid="' + escapeHtml(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>';
    // Registrar pago (paridad con Cartera): solo ADMIN/OPERADOR, con saldo y en un periodo gestionado.
    var rol = (d.querySelector('.ui-cuentas-pagar') || {}).dataset ? d.querySelector('.ui-cuentas-pagar').dataset.rol : '';
    if (rol !== 'VISOR' && row.estado_pago !== 'PAGADA' && !row.pago_no_gestionado && parseFloat(row.saldo) > 0) {
      botones = '<button type="button" class="btn btn-outline-primary btn-pagar-cuentas-pagar" ' +
        'data-uuid="' + escapeHtml(row.uuid) + '" title="Registrar pago" aria-label="Registrar pago"><i class="bi bi-cash-coin"></i></button>' + botones;
    }
    if (row.puede_eliminar) {
      botones += '<button type="button" class="btn btn-outline-danger btn-eliminar-cuentas-pagar solo-admin" ' +
        'data-uuid="' + escapeHtml(row.uuid) + '" title="Eliminar obligación" aria-label="Eliminar obligación"><i class="bi bi-trash"></i></button>';
    }
    return '<div class="btn-group btn-group-sm">' + botones + '</div>';
  }

  var COLUMNS = [
    { data: 'numero_factura', title: 'Factura', className: 'text-start', render: renderNumeroFactura },
    { data: 'proveedor_nombre', title: 'Proveedor', render: renderProveedorNombre },
    { data: 'fecha_emision', title: 'Emitida', className: 'text-nowrap', render: renderFechaEmision },
    { data: 'valor_total', title: 'Total', className: 'text-end', render: function (v) { return renderTotal(v); } },
    { data: 'saldo', title: 'Le debes', orderable: false, className: 'text-end', render: renderSaldo },
    { data: 'fecha_vencimiento', title: 'Vence', className: 'text-nowrap', render: renderFechaVencimiento },
    { data: null, title: 'Estado', render: renderEstadoPago },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
  ];

  // Filtros desde las tarjetas. "vencidas" es un pseudo-filtro (?vencidas=true), el resto es estado_pago.
  var ETIQUETA_FILTRO = { SIN_PAGO: 'Sin pago', PARCIAL: 'Pago parcial', vencidas: 'Vencidas' };
  var filtroTarjeta = '';

  function pintarFiltro() {
    d.querySelectorAll('#cxp-kpis-panel [data-filtro-cxp]').forEach(function (card) {
      var activa = card.dataset.filtroCxp === filtroTarjeta;
      card.classList.toggle('is-active', activa);
      card.setAttribute('aria-pressed', activa ? 'true' : 'false');
    });
    var chip = d.getElementById('cxp-filtro-chip');
    var hint = d.getElementById('cxp-filtro-hint');
    var texto = d.getElementById('cxp-filtro-chip-texto');
    if (chip && hint && texto) {
      chip.classList.toggle('d-none', !filtroTarjeta);
      hint.classList.toggle('d-none', !!filtroTarjeta);
      if (filtroTarjeta) texto.textContent = 'Mostrando: ' + (ETIQUETA_FILTRO[filtroTarjeta] || filtroTarjeta);
    }
  }

  function pintarTarjetas(k) {
    var panel = d.getElementById('cxp-kpis-panel');
    if (!panel) return;
    var n = function (v) { return parseInt(v) || 0; };
    if (k.pagos_no_gestionados) {
      panel.innerHTML = '<div class="alert alert-secondary py-2 small mb-0" role="status"><i class="bi bi-archive me-1"></i>' +
        '<strong>Periodo histórico:</strong> el estado de pago de estas facturas no se gestiona en el ERP (el XML no dice si se pagaron). Se muestran solo para consulta.</div>';
      pintarFiltro();
      return;
    }
    var vencida = parseFloat(k.deuda_vencida) || 0;
    function tarjeta(filtro, clase, icono, titulo, valor, sub, ayuda) {
      return '<button type="button" class="erp-kpi ' + clase + '" data-filtro-cxp="' + filtro + '" aria-pressed="false" title="' + escapeHtml(ayuda) + '">' +
        '<span class="erp-kpi__icon"><i class="bi ' + icono + '"></i></span><span class="erp-kpi__body">' +
        '<span class="erp-kpi__label d-block">' + escapeHtml(titulo) + '</span>' +
        '<span class="erp-kpi__value d-block erp-num">' + valor + '</span>' +
        '<span class="erp-kpi__sub d-block">' + sub + '</span></span></button>';
    }
    panel.innerHTML = '<div class="erp-kpi-grid erp-kpi-grid--compact" style="--erp-kpi-min:170px;">' +
      '<div class="erp-kpi ' + (vencida > 0 ? 'erp-kpi--danger' : 'erp-kpi--info') + '" role="group" aria-label="Por pagar">' +
        '<span class="erp-kpi__icon"><i class="bi bi-wallet2"></i></span><div class="erp-kpi__body">' +
        '<div class="erp-kpi__label">Por pagar</div><div class="erp-kpi__value erp-num">' + _fmtCop(k.deuda_total_pendiente) + '</div>' +
        '<div class="erp-kpi__sub">' + (n(k.facturas_pendientes_count) ? n(k.facturas_pendientes_count) + (n(k.facturas_pendientes_count) === 1 ? ' factura' : ' facturas') : 'No debes nada') + '</div></div></div>' +
      tarjeta('SIN_PAGO', 'erp-kpi--pending', 'bi-hourglass-split', 'Sin pago', n(k.sin_pago_count), 'Aún no abonas nada', 'Ver las facturas sin ningún abono') +
      tarjeta('PARCIAL', 'erp-kpi--info', 'bi-pie-chart', 'Pago parcial', n(k.parcial_count), 'Ya abonaste una parte', 'Ver las facturas con un abono parcial') +
      tarjeta('vencidas', 'erp-kpi--danger', 'bi-alarm', 'Vencidas', n(k.facturas_vencidas_count),
        vencida > 0 ? '<span class="erp-trend erp-trend--down">' + _fmtCop(vencida) + '</span> ya vencido' : 'Nada vencido', 'Ver las facturas que ya pasaron su fecha de pago') +
      '</div>';
    pintarFiltro();
  }

  function _ajaxUrl() {
    var params = new URLSearchParams();
    if (_filtroActivo.estado) params.set('estado_pago', _filtroActivo.estado);
    if (_filtroActivo.vencidas) params.set('vencidas', 'true');
    var qs = params.toString();
    return qs ? DT_URL_BASE + '?' + qs : DT_URL_BASE;
  }

  function initTabla() {
    if (_tablaInicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, _ajaxUrl(), COLUMNS, {
      pageLength: 20,
      order: [[5, 'asc']],  // Vence
      emptyTable: '<div class="erp-empty"><i class="bi bi-wallet2"></i>' +
        '<strong>No le debes nada a nadie</strong>' +
        'Las deudas aparecen aquí cuando cargas una factura de compra.</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos facturas con ese filtro</strong>' +
        'Prueba otra búsqueda o quita el filtro activo.</div>',
    });
    _tablaInicializada = true;
  }

  function aplicarFiltroChip(filtro) {
    filtroTarjeta = filtro || '';
    if (filtro === 'vencidas') {
      _filtroActivo = { estado: '', vencidas: true };
    } else {
      _filtroActivo = { estado: filtro || '', vencidas: false };
    }
    var dt = w.Sintel.Core.DataTablesFactory.get(TABLA_SELECTOR);
    if (dt) dt.ajax.url(_ajaxUrl()).load();
    pintarFiltro();
  }

  function attachChipListeners() {
    var panel = d.getElementById('cxp-kpis-panel');
    if (panel) {
      panel.addEventListener('click', function (e) {
        var card = e.target.closest('[data-filtro-cxp]');
        if (!card) return;
        // Un segundo clic en la tarjeta activa quita el filtro.
        var filtro = card.getAttribute('data-filtro-cxp');
        aplicarFiltroChip(filtro === filtroTarjeta ? '' : filtro);
      });
    }
    var quitar = d.getElementById('cxp-filtro-quitar');
    if (quitar) quitar.addEventListener('click', function () { aplicarFiltroChip(''); });
  }

  function attachRefreshListener() {
    var btn = d.getElementById('btn-refresh-cuentas-pagar');
    if (btn) btn.addEventListener('click', function () { w.refreshCuentasPagarTable(); });
    // Facturas guardo/importo/elimino o se pulso «Sincronizar con Facturas»: la lista se vuelve a pedir.
    if (!attachRefreshListener.sync) {
      attachRefreshListener.sync = true;
      d.addEventListener('sintel:facturas-actualizadas', function () { w.refreshCuentasPagarTable(); });
    }
  }

  // Funcion global de refresco: recarga la tabla y dispara el evento que
  // sincroniza los KPIs (cargarKPIs, ver mas abajo).
  w.refreshCuentasPagarTable = function () {
    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
    }
    d.body.dispatchEvent(new CustomEvent('cuentas-pagar-updated'));
  };

  // ── KPIs (Pendiente/Vencida/Pagado historico) ────────────────────────────

  async function cargarKPIs() {
    try {
      const resp = await fetch(KPI_URL, { headers: { 'X-Requested-With': 'XMLHttpRequest' } });
      if (!resp.ok) return;
      pintarTarjetas(await resp.json());
    } catch (err) {
      console.error(`${MOD} Error cargando KPIs:`, err);
    }
  }

  function initKPIRefresh() {
    if (kpiBound) return;
    kpiBound = true;
    cargarKPIs();
    // Mismo evento que recarga la tabla -- se mantienen sincronizados.
    d.body.addEventListener('cuentas-pagar-updated', cargarKPIs);
  }

  function setup() {
    initTabla();
    attachChipListeners();
    attachRefreshListener();
    initKPIRefresh();
  }

  // Exportar al Namespace (mantiene compatibilidad con
  // cuentas_pagar_editor.js, que llama a .refresh() tras registrar un abono)
  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  w.Sintel.Proveedores.CuentasPagarList = {
    refresh: () => w.refreshCuentasPagarTable()
  };

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', setup);
  } else {
    setup();
  }

})(window, document);
