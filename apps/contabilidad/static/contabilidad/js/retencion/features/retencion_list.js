/**
 * retencion_list.js - Feature List para Retencion
 *
 * DataTables 3.x (mismo patron ya validado en Ventas/Bancos/Facturas/
 * Clientes/Proveedores/Compras/Gastos/Empleados/Proyectos/Inventario/
 * Contabilidad -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md):
 * la tabla (#tabla-retenciones) se puebla via ajax contra
 * POST /api/v1/contabilidad/retenciones/dt/ (RetencionViewSet.dt()).
 * django-tables2/RetencionTable retirados. Solo lectura -- las retenciones
 * son generadas via Pull Model (RetencionesService), no hay acciones de
 * fila que delegar aqui.
 */
(function (w, d) {
  'use strict';

  var TABLA_SELECTOR = '#tabla-retenciones';
  var DT_URL = '/api/v1/contabilidad/retenciones/dt/';
  var inicializada = false;

  var BADGE_TIPO = {
    RETEFUENTE: ['erp-badge--danger', 'Retefuente'],
    RETEICA: ['erp-badge--pending', 'ReteICA'],
    RETEIVA: ['erp-badge--info', 'ReteIVA'],
  };

  function escapeHtml(str) {
    var div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function renderTipo(data, type, row) {
    var cfg = BADGE_TIPO[row.tipo] || ['', row.tipo || '—'];
    return '<span class="erp-badge ' + cfg[0] + '">' + escapeHtml(cfg[1]) + '</span>';
  }

  // VENTA = el cliente te retuvo; COMPRA = tu le retuviste al proveedor.
  function renderNaturaleza(value) {
    if (value === 'VENTA') return '<span class="erp-badge erp-badge--ok" title="Te la retuvo un cliente"><i class="bi bi-arrow-up-circle"></i>Te retuvieron</span>';
    return '<span class="erp-badge erp-badge--info" title="La retuviste a un proveedor"><i class="bi bi-arrow-down-circle"></i>Retuviste</span>';
  }

  function renderPorcentaje(value) {
    var n = parseFloat(value) || 0;
    return '<span class="erp-num">' + n.toFixed(2) + '%</span>';
  }

  function renderMonto(value) {
    var n = parseFloat(value) || 0;
    return '<span class="erp-money erp-num">$' + n.toLocaleString('es-CO', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + '</span>';
  }

  function renderDocumentoOrigen(data, type, row) {
    if (!row.documento_origen_app) return '<span class="text-muted small">—</span>';
    return '<span class="text-muted small">' + escapeHtml(row.documento_origen_app) + ' / ' +
      escapeHtml(row.documento_origen_modelo || '') + ' #' + escapeHtml(row.documento_origen_id || '') + '</span>';
  }

  function renderReversada(value) {
    if (value) return '<span class="erp-badge" title="Se canceló al anular su documento"><i class="bi bi-arrow-counterclockwise"></i>Reversada</span>';
    return '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Activa</span>';
  }

  function renderFecha(value) {
    if (!value) return '<span class="text-muted">—</span>';
    var f = new Date(value);
    return isNaN(f.getTime()) ? escapeHtml(value) : '<span class="small">' + f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) + '</span>';
  }

  var COLUMNS = [
    { data: null, title: 'Tipo', render: renderTipo },
    { data: null, title: 'Quién retuvo', render: renderNaturaleza },
    { data: 'porcentaje', title: '%', render: function (v) { return renderPorcentaje(v); } },
    { data: 'monto', title: 'Monto', className: 'text-end', render: function (v) { return renderMonto(v); } },
    { data: null, title: 'Documento de origen', orderable: false, render: renderDocumentoOrigen },
    { data: 'reversada', title: 'Estado', render: function (v) { return renderReversada(v); } },
    { data: 'created_at', title: 'Fecha', render: function (v) { return renderFecha(v); } },
  ];

  function initTabla() {
    if (inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
      pageLength: 20,
      order: [[6, 'desc']],
      emptyTable: '<div class="erp-empty"><i class="bi bi-percent"></i>' +
        '<strong>Aún no hay retenciones</strong>' +
        'Aparecen solas al registrar facturas y gastos con retención.</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos retenciones con ese filtro</strong>' +
        'Prueba otro tipo o estado.</div>',
    });
    inicializada = true;
  }

  function reload() {
    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
    }
  }

  function attachToolbarListeners() {
    var selectTipo = d.getElementById('filter-tipo-retencion');
    if (selectTipo) {
      selectTipo.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 0, selectTipo.value);
        }
      });
    }

    var selectNaturaleza = d.getElementById('filter-naturaleza-retencion');
    if (selectNaturaleza) {
      selectNaturaleza.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 1, selectNaturaleza.value);
        }
      });
    }

    var selectReversada = d.getElementById('filter-reversada-retencion');
    if (selectReversada) {
      selectReversada.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 5, selectReversada.value);
        }
      });
    }

    var btnRefrescar = d.getElementById('btn-refrescar-retencion');
    if (btnRefrescar) {
      btnRefrescar.addEventListener('click', reload);
    }
  }

  function init() {
    initTabla();
    attachToolbarListeners();
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  // Se expone reload() por consistencia con el resto de modulos de
  // contabilidad, por si algun flujo futuro necesita refrescar la tabla.
  w.RetencionList = Object.freeze({
    init,
    reload,
  });
})(window, document);
