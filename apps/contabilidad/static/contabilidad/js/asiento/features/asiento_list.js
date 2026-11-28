/**
 * asiento_list.js - Feature List para AsientoContable
 *
 * DataTables 3.x (mismo patron ya validado en Ventas/Bancos/Facturas/
 * Clientes/Proveedores/Compras/Gastos/Empleados/Proyectos/Inventario/
 * Contabilidad -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md):
 * la tabla (#tabla-asientos-contables) se puebla via ajax contra
 * POST /api/v1/contabilidad/asientos-contables/dt/
 * (AsientoContableViewSet.dt()). django-tables2/AsientoContableTable
 * retirados. El filtro de cuadratura (?cuadratura=cuadrado|no_cuadrado) se
 * omitio en la migracion -- no es un filtro de columna simple (compara 2
 * campos entre si), ver docstring de AsientoContableViewSet.dt().
 *
 * Este archivo maneja: init de la tabla, acciones de fila (ver/editar/
 * aprobar/eliminar), apertura de offcanvas, y el refresco tras una mutacion.
 */
(function (w, d) {
  'use strict';

  var TABLA_SELECTOR = '#tabla-asientos-contables';
  var DT_URL = '/api/v1/contabilidad/asientos-contables/dt/';
  var API_URL = '/api/v1/contabilidad/asientos-contables/';
  var inicializada = false;

  var BADGE_ESTADO = {
    BORRADOR: ['', 'bi-pencil-square', 'Borrador'],
    APROBADO: ['erp-badge--ok', 'bi-check-circle-fill', 'Aprobado'],
    CERRADO: ['erp-badge--info', 'bi-lock-fill', 'Cerrado'],
  };

  // Datos del servidor: se escapan antes de insertarlos como HTML (contenido y atributos).
  function escapeHtml(valor) {
    return String(valor == null ? '' : valor)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function renderNumero(value) {
    return '<span class="fw-semibold">' + escapeHtml(value || '—') + '</span>';
  }

  function renderFecha(value) {
    if (!value) return '<span class="text-muted">—</span>';
    var f = new Date(String(value).slice(0, 10) + 'T00:00:00');
    return isNaN(f.getTime()) ? escapeHtml(value) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
  }

  function renderDescripcion(value) {
    if (!value) return '<span class="text-muted">Sin descripción</span>';
    var texto = value.length > 60 ? value.substring(0, 60) + '…' : value;
    return '<span title="' + escapeHtml(value) + '">' + escapeHtml(texto) + '</span>';
  }

  function renderEstado(data, type, row) {
    var cfg = BADGE_ESTADO[row.estado] || ['', 'bi-question-circle', row.estado || '—'];
    return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(cfg[2]) + '</span>';
  }

  function renderMovimientos(value) {
    var n = parseInt(value) || 0;
    if (!n) return '<span class="text-muted">Sin líneas</span>';
    return '<span class="small">' + n + (n === 1 ? ' línea' : ' líneas') + '</span>';
  }

  function renderMoneda(value) {
    var n = parseFloat(value) || 0;
    return '<span class="erp-num">$' + n.toLocaleString('es-CO', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + '</span>';
  }

  function renderCuadratura(data, type, row) {
    var debe = parseFloat(row.total_debe) || 0;
    var haber = parseFloat(row.total_haber) || 0;
    var diferencia = Math.abs(debe - haber);
    if (diferencia < 0.01) {
      return '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Cuadra</span>';
    }
    return '<span class="erp-badge erp-badge--danger" title="Débito y crédito no son iguales"><i class="bi bi-x-octagon-fill"></i>Descuadre $' +
      diferencia.toLocaleString('es-CO', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + '</span>';
  }

  function renderAcciones(data, type, row) {
    var debe = parseFloat(row.total_debe) || 0;
    var haber = parseFloat(row.total_haber) || 0;
    var cuadrado = Math.abs(debe - haber) < 0.01;
    var aprobarBtn = (row.estado === 'BORRADOR' && cuadrado)
      ? '<button type="button" class="btn btn-outline-success btn-aprobar-asiento solo-admin" data-uuid="' + escapeHtml(row.uuid) +
        '" title="Aprobar: ya cuenta en los reportes" aria-label="Aprobar asiento"><i class="bi bi-check-circle"></i></button>'
      : '';
    // Solo un borrador se edita; uno aprobado se corrige generandolo de nuevo o eliminandolo.
    var editarBtn = row.estado === 'BORRADOR'
      ? '<button type="button" class="btn btn-outline-secondary btn-editar-asiento solo-admin" data-uuid="' + escapeHtml(row.uuid) +
        '" title="Editar" aria-label="Editar asiento"><i class="bi bi-pencil"></i></button>'
      : '';
    return '<div class="btn-group btn-group-sm">' +
      '<button type="button" class="btn btn-outline-secondary btn-ver-asiento" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
      editarBtn +
      aprobarBtn +
      '<button type="button" class="btn btn-outline-danger btn-eliminar-asiento solo-admin" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Eliminar" aria-label="Eliminar asiento"><i class="bi bi-trash"></i></button>' +
      '</div>';
  }

  var COLUMNS = [
    { data: 'numero', title: 'Número', render: function (v) { return renderNumero(v); } },
    { data: 'fecha', title: 'Fecha', render: function (v) { return renderFecha(v); } },
    { data: 'descripcion', title: 'Descripción', render: function (v) { return renderDescripcion(v); } },
    { data: null, title: 'Estado', render: renderEstado },
    { data: 'movimientos_count', title: 'Líneas', orderable: false, render: function (v) { return renderMovimientos(v); } },
    { data: 'total_debe', title: 'Débito', className: 'text-end', render: function (v) { return renderMoneda(v); } },
    { data: 'total_haber', title: 'Crédito', className: 'text-end', render: function (v) { return renderMoneda(v); } },
    { data: null, title: 'Cuadratura', orderable: false, render: renderCuadratura },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
  ];

  function initTabla() {
    if (inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
      pageLength: 20,
      order: [[1, 'desc']],
      emptyTable: '<div class="erp-empty"><i class="bi bi-journal-text"></i>' +
        '<strong>Aún no hay asientos</strong>' +
        'Se crean al contabilizar documentos o con «Nuevo asiento».</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos asientos con ese filtro</strong>' +
        'Prueba otro estado o búsqueda.</div>',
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
    htmx.ajax('GET', url, { target: '#offcanvas-container-asiento', swap: 'innerHTML settle:0ms' })
      .then(() => showOffcanvas(offcanvasId));
  }

  function attachTableListeners() {
    d.body.addEventListener('click', async (ev) => {
      if (!ev.target.closest(TABLA_SELECTOR)) return;

      const btnVer = ev.target.closest('.btn-ver-asiento');
      const btnEditar = ev.target.closest('.btn-editar-asiento');
      const btnAprobar = ev.target.closest('.btn-aprobar-asiento');
      const btnEliminar = ev.target.closest('.btn-eliminar-asiento');

      if (btnVer) {
        ev.preventDefault();
        const uuid = btnVer.dataset.uuid;
        if (uuid) htmxLoad(`${API_URL}${uuid}/render-offcanvas/detalle/`, 'offcanvas-asiento-detalle');
        return;
      }

      if (btnEditar) {
        ev.preventDefault();
        const uuid = btnEditar.dataset.uuid;
        if (uuid) htmxLoad(`${API_URL}${uuid}/render-offcanvas/editar/`, 'offcanvas-asiento-editar');
        return;
      }

      if (btnAprobar) {
        ev.preventDefault();
        const uuid = btnAprobar.dataset.uuid;
        if (uuid && w.AsientoEditor && typeof w.AsientoEditor.aprobar === 'function') {
          w.AsientoEditor.aprobar(uuid);
        }
        return;
      }

      if (btnEliminar) {
        ev.preventDefault();
        const uuid = btnEliminar.dataset.uuid;
        if (uuid && (await w.UIManager?.confirm('¿Eliminar este asiento? Se borran también los que dependen de él. '
          + 'Si viene de un documento vigente en un periodo abierto, la contabilización automática lo creará de '
          + 'nuevo; en un periodo cerrado no (para eso use «Generar de nuevo» desde el detalle). '
          + 'Los manuales y los ajustes cargados por script no se vuelven a crear.'))) {
          if (w.AsientoEditor && typeof w.AsientoEditor.delete === 'function') {
            w.AsientoEditor.delete(uuid);
          }
        }
      }
    });
  }

  function reload() {
    if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
    }
  }

  function attachToolbarListeners() {
    var selectEstado = d.getElementById('filter-estado-asiento');
    if (selectEstado) {
      selectEstado.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 3, selectEstado.value);
        }
      });
    }

    var btnRefrescar = d.getElementById('btn-refrescar-asiento');
    if (btnRefrescar) {
      btnRefrescar.addEventListener('click', reload);
    }
  }

  function init() {
    initTabla();
    attachTableListeners();
    attachToolbarListeners();
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  // Exportar API pública -- AsientoEditor llama a reload() tras crear/editar/aprobar/eliminar
  w.AsientoList = Object.freeze({
    init,
    reload,
  });
})(window, document);
