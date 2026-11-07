// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * extracto_list.js - Controlador de Lista de Extractos Bancarios
 * Namespace: window.Sintel.Bancos.ExtractoList
 *
 * DataTables 3.x (mismo patron ya validado en Ventas/Bancos-Cuentas/
 * Facturas/Clientes/Proveedores/Compras/Gastos/Empleados/Proyectos/
 * Inventario -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md): la
 * tabla (#tabla-extractos-bancarios) se puebla via ajax contra
 * POST /api/v1/bancos/extractos/dt/ usando Sintel.Core.DataTablesFactory.
 * django-tables2/ExtractoBancarioTable retirados. Los KPIs de conciliacion
 * (BAN-09) siguen server-rendered via HTMX (kpis_extractos.html).
 *
 * Las acciones de fila (ver/conciliar/procesar/eliminar) las maneja
 * bancos.main.js via delegacion global sobre document.body -- no se
 * tocan aqui.
 *
 * init()/redraw() hacen trabajo real (mismo patron ya usado en
 * cuenta_list.js): bancos.main.js los invoca en varios momentos
 * (activacion de sub-tab, activacion del tab del workspace) porque
 * #tab-pane-extractos puede estar oculto (display:none) cuando el
 * DataTable se crea -- init() es idempotente (guardia `inicializada`),
 * redraw() solo recalcula anchos de columna (dt.columns().adjust()),
 * nunca reconsulta ni reconstruye la tabla.
 */
(function (w, d) {
  'use strict';

  const MOD = '[bancos:extracto_list]';
  var TABLA_SELECTOR = '#tabla-extractos-bancarios';
  var DT_URL = '/api/v1/bancos/extractos/dt/';
  var inicializada = false;

  var MESES_MAP = {
    1: 'Enero', 2: 'Febrero', 3: 'Marzo', 4: 'Abril',
    5: 'Mayo', 6: 'Junio', 7: 'Julio', 8: 'Agosto',
    9: 'Septiembre', 10: 'Octubre', 11: 'Noviembre', 12: 'Diciembre',
  };

  function escapeHtml(str) {
    var div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function renderCuenta(data, type, row) {
    var numero = row.cuenta_numero
      ? '<div class="erp-party__meta">' + escapeHtml(row.cuenta_numero) + '</div>' : '';
    return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#0e7490;border-radius:10px" aria-hidden="true"><i class="bi bi-bank"></i></span>' +
      '<div class="lh-sm"><div class="erp-party__name">' + escapeHtml(row.cuenta_nombre || '—') + '</div>' + numero + '</div></div>';
  }

  function renderPeriodo(data, type, row) {
    var mes = MESES_MAP[row.mes] || '—';
    return '<span class="fw-semibold">' + mes + '</span> <span class="text-muted">' + (row.anio || '') + '</span>';
  }

  function renderArchivo(value) {
    if (!value) return '<span class="text-muted">—</span>';
    var nombre = String(value).split('/').pop().split('?')[0];
    return '<a href="' + escapeHtml(value) + '" target="_blank" rel="noopener" class="text-decoration-none small text-truncate d-inline-block" ' +
      'style="max-width:170px;" title="' + escapeHtml(nombre) + '"><i class="bi bi-file-earmark-excel text-success me-1"></i>' + escapeHtml(nombre) + '</a>';
  }

  function renderProcesado(value) {
    if (value) return '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Procesado</span>';
    return '<span class="erp-badge erp-badge--pending" title="Falta leer sus movimientos: usa el botón Procesar"><i class="bi bi-exclamation-triangle-fill"></i>Por procesar</span>';
  }

  function renderConciliacion(data, type, row) {
    var total = row.total_transacciones || 0;
    var conc = row.tx_conciliadas || 0;
    var pend = row.tx_pendientes != null ? row.tx_pendientes : (total - conc);

    if (!row.procesado || total === 0) {
      return '<span class="text-muted small">Aún sin movimientos</span>';
    }

    var pct = total > 0 ? Math.round((conc / total) * 100) : 0;
    var color = pct === 100 ? 'var(--erp-ok)' : pct > 0 ? '#d97706' : 'var(--erp-danger)';
    var pendTxt = pend > 0
      ? '<span class="small" style="color:var(--erp-danger)">' + pend + ' por emparejar</span>'
      : '<span class="small" style="color:var(--erp-ok)"><i class="bi bi-check2-all me-1"></i>Todo cuadra</span>';
    return '<div style="min-width:150px;line-height:1.2;">' +
      '<div class="d-flex justify-content-between mb-1"><span class="fw-semibold erp-num small">' + conc + ' de ' + total + '</span>' + pendTxt + '</div>' +
      '<div class="progress" style="height:6px;border-radius:3px;" role="progressbar" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100" aria-label="Avance de la conciliación">' +
      '<div class="progress-bar" style="width:' + pct + '%;background:' + color + ';"></div></div></div>';
  }

  function renderAcciones(data, type, row) {
    var total = row.total_transacciones || 0;
    var conc = row.tx_conciliadas || 0;
    var pend = row.tx_pendientes != null ? row.tx_pendientes : (total - conc);

    var btns = '<button type="button" class="btn btn-outline-secondary btn-view-extracto" data-id="' + escapeHtml(row.uuid) +
      '" title="Ver detalle y conciliar" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>';
    if (row.procesado && pend > 0) {
      btns += '<button type="button" class="btn btn-outline-primary btn-conciliar-extracto" data-id="' + escapeHtml(row.uuid) +
        '" title="Conciliar (' + pend + ' por emparejar)" aria-label="Conciliar"><i class="bi bi-link-45deg"></i></button>';
    }
    if (!row.procesado) {
      btns += '<button type="button" class="btn btn-outline-primary btn-procesar-extracto" data-id="' + escapeHtml(row.uuid) +
        '" title="Procesar: lee los movimientos del archivo" aria-label="Procesar extracto"><i class="bi bi-cpu"></i></button>';
    }
    if (row.procesado && total > 0) {
      // BAN-12: descarga directa (GET simple), no requiere JS.
      btns += '<a class="btn btn-outline-secondary" href="/api/v1/bancos/extractos/' + escapeHtml(row.uuid) +
        '/exportar/" title="Descargar reporte de conciliación (CSV)" aria-label="Descargar reporte"><i class="bi bi-file-earmark-spreadsheet"></i></a>';
    }
    btns += '<button type="button" class="btn btn-outline-danger btn-delete-extracto solo-admin" data-id="' + escapeHtml(row.uuid) +
      '" title="Eliminar" aria-label="Eliminar extracto"><i class="bi bi-trash"></i></button>';
    return '<div class="btn-group btn-group-sm">' + btns + '</div>';
  }

  var COLUMNS = [
    { data: null, title: 'Cuenta', render: renderCuenta },
    { data: null, title: 'Periodo', orderable: false, render: renderPeriodo },
    { data: 'archivo_s3', title: 'Archivo', orderable: false, render: function (v) { return renderArchivo(v); } },
    { data: 'procesado', title: 'Estado', render: function (v) { return renderProcesado(v); } },
    { data: null, title: 'Avance de la conciliación', orderable: false, render: renderConciliacion },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
  ];

  function init() {
    if (inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
      pageLength: 20,
      order: [],
      createdRow: function (row, data) { row.dataset.uuid = data.uuid || ''; },
      emptyTable: '<div class="erp-empty"><i class="bi bi-file-earmark-bar-graph"></i>' +
        '<strong>Aún no has importado extractos</strong>' +
        'Sube el primero con el botón «Importar extracto».</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos extractos con esa búsqueda</strong>' +
        'Prueba con otro nombre de cuenta.</div>',
    });
    inicializada = true;
  }

  function refresh() {
    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
    }
    // Los KPIs siguen server-rendered via HTMX (kpis_extractos.html).
    d.body.dispatchEvent(new CustomEvent('extracto-updated'));
  }

  function redraw() {
    var dt = w.Sintel.Core.DataTablesFactory.get(TABLA_SELECTOR);
    if (dt) dt.columns.adjust();
  }

  async function procesarExtracto(uuid) {
    if (!uuid) return;

    if (w.UIManager?.showLoading) {
      w.UIManager.showLoading('Procesando extracto bancario...');
    }

    const api = w.Sintel.Bancos.API;
    if (!api || !api.extractos) return;

    let res = await api.extractos.procesar(uuid);

    // Fase 24 (importacion no destructiva): el backend rechaza reprocesar un
    // extracto con conciliaciones/aplicaciones salvo forzar=true -- se ofrece
    // confirmar y reintentar en vez de dejar al usuario sin salida.
    if (!res.ok && res.status === 422 && /forzar=true/i.test(_detalle(res))) {
      if (w.UIManager?.hideLoading) w.UIManager.hideLoading();
      if (await w.UIManager?.confirm(_detalle(res))) {
        if (w.UIManager?.showLoading) w.UIManager.showLoading('Reprocesando extracto bancario...');
        res = await api.extractos.procesar(uuid, true);
      }
    }

    if (w.UIManager?.hideLoading) {
      w.UIManager.hideLoading();
    }

    if (!res.ok) {
      return w.UIManager?.handleError(res, MOD);
    }

    if (w.UIManager?.showSuccess) {
      w.UIManager.showSuccess('Extracto procesado exitosamente.');
    }

    refresh();
  }

  function _detalle(res) {
    const detail = res?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) return detail.join(', ');
    return 'No se pudo procesar el extracto.';
  }

  w.Sintel = w.Sintel || {};
  w.Sintel.Bancos = w.Sintel.Bancos || {};
  w.Sintel.Bancos.ExtractoList = {
    init: init,
    refresh: refresh,
    redraw: redraw,
    procesarExtracto: procesarExtracto
  };

})(window, document);
