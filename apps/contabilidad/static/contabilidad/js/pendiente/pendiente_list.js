/**
 * pendiente_list.js — Documentos pendientes de contabilizar (On-Demand Manual)
 *
 * DataTables 3.x (mismo patron ya validado en Ventas/Bancos/Facturas/
 * Clientes/Proveedores/Compras/Gastos/Empleados/Proyectos/Inventario/
 * Contabilidad -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md),
 * pero contra un endpoint MANUAL (POST /api/v1/contabilidad/pendientes/dt/,
 * DocumentosPendientesViewSet.dt()) que NO pasa por
 * Sintel.Core.DataTablesFactory para su logica server-side -- la fuente
 * mezcla 4 modelos de 4 apps (Factura/DocumentoSoporte/Devengo/movimientos
 * de Inventario) en una lista Python, no un QuerySet real. Reemplaza el
 * Tabulator client-side anterior (traia TODOS los pendientes en un solo
 * GET sin paginacion/busqueda server-side).
 *
 * Dependencias: DOMUtils, htmx
 */
(function (w, d) {
  'use strict';

  const MOD = '[pendiente.list]';
  const TABLA_SELECTOR = '#tabla-pendientes';
  const DT_URL = '/api/v1/contabilidad/pendientes/dt/';
  let inicializada = false;

  const TIPO_BADGE = {
    FACTURA:    { icono: 'bi-receipt', label: 'Factura' },
    GASTO:      { icono: 'bi-wallet2', label: 'Gasto' },
    NOMINA:     { icono: 'bi-people', label: 'Nómina' },
    INVENTARIO: { icono: 'bi-box-seam', label: 'Inventario' },
  };

  // Datos del servidor: se escapan antes de insertarlos como HTML (contenido y atributos).
  function escapeHtml(valor) {
    return String(valor == null ? '' : valor)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function fmtMoneda(val) {
    const n = parseFloat(val);
    if (isNaN(n)) return '—';
    return '$ ' + n.toLocaleString('es-CO', { maximumFractionDigits: 0 });
  }

  function renderTipo(value) {
    var t = TIPO_BADGE[value] || { icono: 'bi-file-earmark', label: value };
    return '<span class="erp-badge"><i class="bi ' + t.icono + '"></i>' + escapeHtml(t.label) + '</span>';
  }

  function renderNumero(value) {
    return '<span class="fw-semibold">' + escapeHtml(value || '—') + '</span>';
  }

  function renderFecha(value) {
    if (!value) return '<span class="text-muted">—</span>';
    var f = new Date(String(value).slice(0, 10) + 'T00:00:00');
    return isNaN(f.getTime()) ? escapeHtml(value) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
  }

  function renderTercero(data, type, row) {
    var nit = row.tercero_nit ? '<div class="erp-party__meta">NIT ' + escapeHtml(row.tercero_nit) + '</div>' : '';
    return '<div class="lh-sm"><div class="erp-party__name text-truncate" style="max-width:220px" title="' + escapeHtml(row.tercero_nombre || '') + '">' + escapeHtml(row.tercero_nombre || '—') + '</div>' + nit + '</div>';
  }

  function renderEstado(value) {
    var cls = value === 'ACEPTADA' ? 'erp-badge--ok' : value === 'ACTIVO' ? 'erp-badge--info' : '';
    return '<span class="erp-badge ' + cls + '">' + escapeHtml(value || '') + '</span>';
  }

  function renderAcciones(data, type, row) {
    return '<button class="btn btn-sm btn-primary btn-contabilizar text-nowrap solo-admin" ' +
      'data-app="' + escapeHtml(row.app_label) + '" data-modelo="' + escapeHtml(row.modelo) + '" data-id="' + escapeHtml(row.documento_id) + '" ' +
      'title="Elegir las cuentas y llevarlo a la contabilidad"><i class="bi bi-journal-plus me-1"></i>Contabilizar</button>';
  }

  var COLUMNS = [
    { data: 'tipo_doc', title: 'Tipo', render: function (v) { return renderTipo(v); } },
    { data: 'numero', title: 'Número', render: function (v) { return renderNumero(v); } },
    { data: 'fecha', title: 'Fecha', render: function (v) { return renderFecha(v); } },
    { data: null, title: 'Tercero', orderable: false, render: renderTercero },
    { data: 'subtotal', title: 'Subtotal', className: 'text-end', render: function (v) { return fmtMoneda(v); } },
    { data: 'impuestos', title: 'Impuestos', className: 'text-end', render: function (v) { return fmtMoneda(v); } },
    { data: 'total', title: 'Total', className: 'text-end', render: function (v) { return '<span class="erp-money erp-num">' + fmtMoneda(v) + '</span>'; } },
    { data: 'estado', title: 'Estado', orderable: false, render: function (v) { return renderEstado(v); } },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-end', render: renderAcciones },
  ];

  function actualizarBadgeTotal(dt) {
    const badge = d.getElementById('badge-total-pendientes');
    if (!badge) return;
    const info = dt.page.info();
    const n = info.recordsDisplay || 0;
    badge.textContent = n > 0 ? `${n} por contabilizar` : '';
    badge.classList.toggle('d-none', n === 0);
  }

  function initTabla() {
    if (inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
      pageLength: 15,
      order: [],
      onDraw: actualizarBadgeTotal,
      emptyTable: '<div class="erp-empty"><i class="bi bi-check2-circle"></i>' +
        '<strong>Todo está al día</strong>' +
        'No hay documentos esperando ser contabilizados.</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos documentos con ese filtro</strong>' +
        'Prueba otro tipo o búsqueda.</div>',
    });
    inicializada = true;
  }

  function reload() {
    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
    }
  }

  function attachListeners() {
    // Filtro por tipo_doc (columna 0, server-side via ColumnFilter manual)
    const filterEl = d.querySelector('#filter-tipo-pendiente');
    if (filterEl) {
      filterEl.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 0, this.value);
        }
      });
    }

    // Refrescar
    const btnRefresh = d.querySelector('#btn-refrescar-pendientes');
    if (btnRefresh) {
      btnRefresh.addEventListener('click', reload);
    }

    // Accion Contabilizar (event delegation, sobre document.body -- la
    // tabla se recrea via ajax.reload(), nunca via innerHTML swap)
    d.body.addEventListener('click', function (ev) {
      if (!ev.target.closest(TABLA_SELECTOR)) return;
      const btn = ev.target.closest('.btn-contabilizar');
      if (!btn) return;
      ev.preventDefault();
      const app = btn.dataset.app;
      const modelo = btn.dataset.modelo;
      const id = btn.dataset.id;
      const url = `/api/v1/contabilidad/pendientes/render-offcanvas/?app=${app}&modelo=${modelo}&id=${id}`;
      if (typeof htmx !== 'undefined') {
        htmx.ajax('GET', url, {
          target: '#offcanvas-container-pendientes',
          swap: 'innerHTML',
        });
      }
    });

    // Refresca tabla tras contabilizar exitoso
    d.body.addEventListener('pendientes:refresh', reload);
  }

  function init() {
    initTabla();
    attachListeners();
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  w.PendienteList = Object.freeze({
    init,
    reload,
  });
})(window, document);
