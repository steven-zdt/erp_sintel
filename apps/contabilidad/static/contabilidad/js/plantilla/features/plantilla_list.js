/**
 * plantilla_list.js - Feature List para PlantillaContable
 *
 * DataTables 3.x (mismo patron ya validado en Ventas/Bancos/Facturas/
 * Clientes/Proveedores/Compras/Gastos/Empleados/Proyectos/Inventario/
 * Contabilidad -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md):
 * la tabla (#tabla-plantillas-contables) se puebla via ajax contra
 * POST /api/v1/contabilidad/plantillas-contables/dt/
 * (PlantillaContableViewSet.dt()). django-tables2/PlantillaContableTable
 * retirados.
 *
 * Este archivo maneja: init de la tabla, acciones de fila (ver/editar/
 * eliminar), apertura de offcanvas, y el refresco tras una mutacion.
 */
(function (w, d) {
  'use strict';

  var TABLA_SELECTOR = '#tabla-plantillas-contables';
  var DT_URL = '/api/v1/contabilidad/plantillas-contables/dt/';
  var API_URL = '/api/v1/contabilidad/plantillas-contables/';
  var inicializada = false;

  var BADGE_TIPO = {
    VENTA: ['erp-badge--ok', 'Venta'],
    COMPRA: ['erp-badge--info', 'Compra'],
    GASTO: ['erp-badge--pending', 'Gasto'],
    NOMINA: ['', 'Nómina'],
  };

  function escapeHtml(str) {
    var div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function renderNombre(value) {
    if (!value) return '<span class="text-muted fst-italic">Sin nombre</span>';
    return '<span class="fw-semibold">' + escapeHtml(value) + '</span>';
  }

  function renderTipo(data, type, row) {
    var cfg = BADGE_TIPO[row.tipo_transaccion] || ['', row.tipo_transaccion || 'Resolver'];
    var clase = row.clase ? ' <span class="small text-muted">· ' + escapeHtml(row.clase) + '</span>' : '';
    return '<span class="erp-badge ' + cfg[0] + '">' + escapeHtml(cfg[1]) + '</span>' + clase;
  }

  function renderModo(data, type, row) {
    if (row.modo === 'MOTOR' || row.tipo_transaccion) return '<span class="erp-badge erp-badge--info" title="Guarda las cuentas; tú la aplicas y revisas al contabilizar"><i class="bi bi-journal-check"></i>Cuentas guardadas</span>';
    return '<span class="erp-badge" title="Se elige la cuenta al contabilizar"><i class="bi bi-hand-index"></i>Manual</span>';
  }

  function renderLineasCount(value) {
    var n = value || 0;
    return '<span class="small">' + n + (n === 1 ? ' línea' : ' líneas') + '</span>';
  }

  function renderActivo(value) {
    if (value) return '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Activa</span>';
    return '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactiva</span>';
  }

  function renderCreada(value) {
    if (!value) return '<span class="text-muted">—</span>';
    var f = new Date(value);
    return isNaN(f.getTime()) ? escapeHtml(value) : '<span class="small">' + f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) + '</span>';
  }

  function renderAcciones(data, type, row) {
    return '<div class="btn-group btn-group-sm">' +
      '<button type="button" class="btn btn-outline-secondary btn-ver-plantilla" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
      '<button type="button" class="btn btn-outline-secondary btn-editar-plantilla solo-admin" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Editar" aria-label="Editar plantilla"><i class="bi bi-pencil"></i></button>' +
      '<button type="button" class="btn btn-outline-secondary btn-duplicar-plantilla solo-admin" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Duplicar para personalizar" aria-label="Duplicar plantilla"><i class="bi bi-files"></i></button>' +
      '<button type="button" class="btn btn-outline-danger btn-eliminar-plantilla solo-admin" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Eliminar" aria-label="Eliminar plantilla"><i class="bi bi-trash"></i></button>' +
      '</div>';
  }

  var COLUMNS = [
    { data: 'nombre', title: 'Nombre', render: function (v) { return renderNombre(v); } },
    { data: null, title: 'Para', render: renderTipo },
    { data: null, title: 'Cómo contabiliza', orderable: false, render: renderModo },
    { data: 'lineas_count', title: 'Líneas', orderable: false, render: function (v) { return renderLineasCount(v); } },
    { data: 'activo', title: 'Estado', render: function (v) { return renderActivo(v); } },
    { data: 'created_at', title: 'Creada', render: function (v) { return renderCreada(v); } },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
  ];

  function initTabla() {
    if (inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, DT_URL, COLUMNS, {
      pageLength: 20,
      order: [[4, 'desc']],
      emptyTable: '<div class="erp-empty"><i class="bi bi-cpu"></i>' +
        '<strong>Aún no hay plantillas</strong>' +
        'Crea una con «Nueva plantilla» para tener a mano las cuentas de un tipo de documento.</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos plantillas con ese filtro</strong>' +
        'Prueba otro tipo o estado.</div>',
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
    htmx.ajax('GET', url, { target: '#offcanvas-container-plantilla', swap: 'innerHTML settle:0ms' })
      .then(() => showOffcanvas(offcanvasId));
  }

  function attachTableListeners() {
    d.body.addEventListener('click', async (ev) => {
      if (!ev.target.closest(TABLA_SELECTOR)) return;

      const btnVer = ev.target.closest('.btn-ver-plantilla');
      const btnEditar = ev.target.closest('.btn-editar-plantilla');
      const btnEliminar = ev.target.closest('.btn-eliminar-plantilla');
      const btnDuplicar = ev.target.closest('.btn-duplicar-plantilla');

      if (btnVer) {
        ev.preventDefault();
        const uuid = btnVer.dataset.uuid;
        if (uuid) htmxLoad(`${API_URL}${uuid}/render-offcanvas/detalle/`, 'offcanvas-plantilla-detalle');
        return;
      }

      if (btnEditar) {
        ev.preventDefault();
        const uuid = btnEditar.dataset.uuid;
        if (uuid) htmxLoad(`${API_URL}${uuid}/render-offcanvas/editar/`, 'offcanvas-plantilla-editar');
        return;
      }

      if (btnDuplicar) {
        ev.preventDefault();
        const uuid = btnDuplicar.dataset.uuid;
        if (!uuid) return;
        try {
          const copia = await w.PlantillaAPI.duplicar(uuid);
          w.notyf?.success('Plantilla duplicada. Edítala y actívala cuando esté lista.');
          reload();
          htmxLoad(`${API_URL}${copia.uuid}/render-offcanvas/editar/`, 'offcanvas-plantilla-editar');
        } catch (e) {
          w.notyf?.error('No se pudo duplicar la plantilla.');
        }
        return;
      }

      if (btnEliminar) {
        ev.preventDefault();
        const uuid = btnEliminar.dataset.uuid;
        if (uuid && (await w.UIManager?.confirm('Eliminar esta plantilla contable? Se eliminaran todas sus lineas.'))) {
          if (w.PlantillaEditor && typeof w.PlantillaEditor.delete === 'function') {
            w.PlantillaEditor.delete(uuid);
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
    var selectTipo = d.getElementById('filter-tipo-plantilla');
    if (selectTipo) {
      selectTipo.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 1, selectTipo.value);
        }
      });
    }

    var selectActivo = d.getElementById('filter-activo-plantilla');
    if (selectActivo) {
      selectActivo.addEventListener('change', function () {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
          w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_SELECTOR, 4, selectActivo.value);
        }
      });
    }

    var btnRefrescar = d.getElementById('btn-refrescar-plantilla');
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

  // Exportar API pública -- PlantillaEditor llama a reload() tras crear/editar/eliminar
  w.PlantillaList = Object.freeze({
    init,
    reload,
  });
})(window, document);
