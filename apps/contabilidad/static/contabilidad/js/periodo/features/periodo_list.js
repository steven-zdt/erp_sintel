/**
 * periodo_list.js - Feature List para PeriodoContable
 *
 * DataTables 3.x (mismo patron ya validado en Ventas/Bancos/Facturas/
 * Clientes/Proveedores/Compras/Gastos/Empleados/Proyectos/Inventario/
 * Contabilidad -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md):
 * la tabla (#tabla-periodos-contables) se puebla via ajax contra
 * POST /api/v1/contabilidad/periodos-contables/dt/
 * (PeriodoContableViewSet.dt()). django-tables2/PeriodoContableTable
 * retirados.
 *
 * Este archivo maneja: init de la tabla, acciones de fila (ver/editar/
 * cerrar/eliminar), apertura de offcanvas, y el refresco tras una mutacion.
 */
(function (w, d) {
  'use strict';

  var TABLA_SELECTOR = '#tabla-periodos-contables';
  var DT_URL = '/api/v1/contabilidad/periodos-contables/dt/';
  var API_URL = '/api/v1/contabilidad/periodos-contables/';
  var inicializada = false;

  var BADGE_ESTADO = {
    ABIERTO: ['erp-badge--ok', 'bi-unlock', 'Abierto'],
    CERRADO: ['', 'bi-lock-fill', 'Cerrado'],
  };

  function escapeHtml(str) {
    var div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function fmtFecha(iso) {
    if (!iso) return '<span class="text-muted">—</span>';
    var f = new Date(String(iso).slice(0, 10) + 'T00:00:00');
    return isNaN(f.getTime()) ? escapeHtml(iso) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
  }

  function renderPeriodo(value) {
    return '<span class="fw-semibold">' + escapeHtml(value || '—') + '</span>';
  }

  function renderEstado(data, type, row) {
    var cfg = BADGE_ESTADO[row.estado] || ['', 'bi-question-circle', row.estado_display || row.estado];
    var ayuda = row.estado === 'ABIERTO' ? 'Aún se pueden registrar asientos' : 'Cerrado: se reabre con motivo';
    return '<span class="erp-badge ' + cfg[0] + '" title="' + ayuda + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(cfg[2]) + '</span>';
  }

  function renderFechaCierre(value, row) {
    if (!value || row.estado !== 'CERRADO') return '<span class="text-muted small">Sin cerrar</span>';
    return '<span class="small">' + fmtFecha(value) + '</span>';
  }

  function renderAcciones(data, type, row) {
    var cerrarBtn = row.estado === 'ABIERTO'
      ? '<button type="button" class="btn btn-outline-warning btn-cerrar-periodo solo-admin" data-uuid="' + escapeHtml(row.uuid) +
        '" title="Cerrar período" aria-label="Cerrar período"><i class="bi bi-lock"></i></button>'
      : '';
    // Un período cerrado no se borra (lo impide el libro): primero se reabre desde su detalle.
    var eliminarBtn = row.estado !== 'CERRADO'
      ? '<button type="button" class="btn btn-outline-danger btn-eliminar-periodo solo-admin" data-uuid="' + escapeHtml(row.uuid) +
        '" title="Eliminar" aria-label="Eliminar período"><i class="bi bi-trash"></i></button>'
      : '';
    return '<div class="btn-group btn-group-sm">' +
      '<button type="button" class="btn btn-outline-secondary btn-ver-periodo" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
      '<button type="button" class="btn btn-outline-secondary btn-editar-periodo solo-admin" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Editar" aria-label="Editar período"><i class="bi bi-pencil"></i></button>' +
      cerrarBtn +
      eliminarBtn +
      '</div>';
  }

  var COLUMNS = [
    { data: 'periodo', title: 'Periodo', render: function (v) { return renderPeriodo(v); } },
    { data: 'fecha_inicio', title: 'Desde', render: function (v) { return fmtFecha(v); } },
    { data: 'fecha_fin', title: 'Hasta', render: function (v) { return fmtFecha(v); } },
    { data: null, title: 'Estado', render: renderEstado },
    { data: 'fecha_cierre', title: 'Cerrado el', render: function (v, type, row) { return renderFechaCierre(v, row); } },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
  ];

  function initTabla() {
    if (inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
      pageLength: 20,
      order: [[0, 'desc']],
      emptyTable: '<div class="erp-empty"><i class="bi bi-calendar-range"></i>' +
        '<strong>Aún no hay períodos contables</strong>' +
        'Crea uno con «Nuevo período» (o siembra el año con seed_periodos_contables).</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos períodos con ese filtro</strong>' +
        'Prueba otro estado.</div>',
    });
    inicializada = true;
  }

  function showOffcanvas(id) {
    const el = d.getElementById(id);
    if (!el) return;
    w.Sintel?.Core?.mostrarOffcanvasSeguro(el);
  }

  function htmxLoad(url, offcanvasId) {
    if (typeof htmx === 'undefined') return;
    // settle:0ms: si el panel se muestra antes de que HTMX acomode los atributos, el foco no entra
    // y «Escape» no lo cierra a partir de la segunda apertura.
    htmx.ajax('GET', url, { target: '#offcanvas-container-periodo', swap: 'innerHTML settle:0ms' })
      .then(() => showOffcanvas(offcanvasId));
  }

  function attachTableListeners() {
    d.body.addEventListener('click', async (ev) => {
      if (!ev.target.closest(TABLA_SELECTOR)) return;

      const btnVer = ev.target.closest('.btn-ver-periodo');
      const btnEditar = ev.target.closest('.btn-editar-periodo');
      const btnCerrar = ev.target.closest('.btn-cerrar-periodo');
      const btnEliminar = ev.target.closest('.btn-eliminar-periodo');

      if (btnVer) {
        ev.preventDefault();
        const uuid = btnVer.dataset.uuid;
        if (uuid) htmxLoad(`${API_URL}${uuid}/render-offcanvas/detalle/`, 'offcanvas-periodo-contable-detalle');
        return;
      }

      if (btnEditar) {
        ev.preventDefault();
        const uuid = btnEditar.dataset.uuid;
        if (uuid) htmxLoad(`${API_URL}${uuid}/render-offcanvas/editar/`, 'offcanvas-periodo-contable-editar');
        return;
      }

      if (btnCerrar) {
        ev.preventDefault();
        const uuid = btnCerrar.dataset.uuid;
        if (uuid && w.PeriodoEditor && typeof w.PeriodoEditor.cerrar === 'function') {
          w.PeriodoEditor.cerrar(uuid);
        }
        return;
      }

      if (btnEliminar) {
        ev.preventDefault();
        const uuid = btnEliminar.dataset.uuid;
        if (uuid && (await w.UIManager?.confirm('¿Está seguro de que desea eliminar este periodo contable?'))) {
          if (w.PeriodoEditor && typeof w.PeriodoEditor.delete === 'function') {
            w.PeriodoEditor.delete(uuid);
          }
        }
      }
    });
  }

  function abrirCierreAnual(anio) {
    var id = 'offcanvas-periodo-cierre-anual';
    var url = API_URL + 'render-offcanvas/cierre-anual/' + (anio ? '?anio=' + encodeURIComponent(anio) : '');
    var actual = d.getElementById(id);
    if (actual && actual.classList.contains('show')) {
      // Se cierra antes de reemplazar el contenido, para no dejar el fondo oscuro colgado
      actual.addEventListener('hidden.bs.offcanvas', function () { htmxLoad(url, id); }, { once: true });
      w.bootstrap?.Offcanvas.getInstance(actual)?.hide();
      return;
    }
    htmxLoad(url, id);
  }

  function attachAnnualListeners() {
    if (d.body.dataset.periodoCierreAnual) return;
    d.body.dataset.periodoCierreAnual = 'true';
    d.addEventListener('click', function (ev) {
      if (ev.target.closest('#btn-cierre-anual')) abrirCierreAnual();
      if (ev.target.closest('#ctb-anual-ver')) abrirCierreAnual(d.getElementById('ctb-anual-anio')?.value);
    });
  }

  function reload() {
    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
    }
  }

  function attachToolbarListeners() {
    var selectEstado = d.getElementById('filter-estado-periodo');
    if (selectEstado) {
      selectEstado.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 3, selectEstado.value);
        }
      });
    }

    var btnRefrescar = d.getElementById('btn-refrescar-periodos');
    if (btnRefrescar) {
      btnRefrescar.addEventListener('click', reload);
    }
  }

  function init() {
    initTabla();
    attachTableListeners();
    attachToolbarListeners();
    attachAnnualListeners();
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  // Exportar API pública -- PeriodoEditor llama a reload() tras crear/editar/cerrar/eliminar
  w.PeriodoList = Object.freeze({
    init,
    reload,
  });
})(window, document);
