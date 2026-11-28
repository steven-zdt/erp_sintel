/**
 * libro_diario_list.js — Libro Diario Contable
 *
 * Normatividad Colombia: Codigo de Comercio Art. 48 (orden cronologico obligatorio)
 *
 * DataTables 3.x (mismo patron ya validado en Ventas/Bancos/Facturas/
 * Clientes/Proveedores/Compras/Gastos/Empleados/Proyectos/Inventario/
 * Contabilidad -- ver docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md):
 * la tabla (#tabla-libro-diario) se puebla via ajax contra
 * POST /api/v1/contabilidad/libro-diario/dt/ (LibroDiarioViewSet.dt() --
 * consulta AsientoContable directo, no los extractores cross-app de
 * list()/LibroDiarioAPI, que se dejan intactos para otros consumidores).
 * Reemplaza el Tabulator client-side anterior.
 *
 * periodo_uuid/fecha_inicio/fecha_fin/estado son parametros de "reporte"
 * (el usuario elige un periodo y pulsa Consultar) -- viajan como query
 * string en la URL del ajax, se aplican con dt.ajax.url(...).load() (mismo
 * patron ya usado en cuentas_pagar_list.js para los chips de estado_pago).
 * `resumen` viaja como campo extra en la misma respuesta JSON (DataTables
 * ignora claves fuera de draw/recordsTotal/recordsFiltered/data) -- se lee
 * en onDraw() via dt.ajax.json().resumen.
 *
 * Dependencias: Sintel.Core.DataTablesFactory, Sintel.Core.Http, DOMUtils,
 * window.bootstrap, htmx
 */
(function (w, d) {
  'use strict';

  const MOD = '[libro.diario.list]';
  const TABLA_SELECTOR = '#tabla-libro-diario';
  const DT_URL_BASE = '/api/v1/contabilidad/libro-diario/dt/';
  const TAB_ID = '#subtab-libro-diario';
  const PERIODOS_API_URL = '/api/v1/contabilidad/periodos-contables/';
  const ASIENTOS_API_URL = '/api/v1/contabilidad/asientos-contables/';

  let inicializada = false;
  let consultado = false;

  // ---------------------------------------------------------------------------
  // Helpers
  // ---------------------------------------------------------------------------

  // Datos del servidor: se escapan antes de insertarlos como HTML (contenido y atributos).
  function escapeHtml(valor) {
    return String(valor == null ? '' : valor)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function fmtMoney(val) {
    const n = parseFloat(val) || 0;
    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
      return w.DOMUtils.formatCurrency(n, { minimumFractionDigits: 0, maximumFractionDigits: 0 });
    }
    return new Intl.NumberFormat('es-CO', {
      style: 'currency', currency: 'COP',
      minimumFractionDigits: 0, maximumFractionDigits: 0,
    }).format(n);
  }

  function fmtFecha(val) {
    if (!val) return '---';
    try { return new Date(val + 'T00:00:00').toLocaleDateString('es-CO'); }
    catch (_) { return val; }
  }

  // ---------------------------------------------------------------------------
  // Columns (AsientoContableListSerializer)
  // ---------------------------------------------------------------------------

  function renderNumero(value) {
    return '<span class="fw-semibold">' + escapeHtml(value || '---') + '</span>';
  }

  function renderDescripcion(value) {
    if (!value) return '<span class="text-muted">Sin descripción</span>';
    var texto = value.length > 60 ? value.substring(0, 60) + '…' : value;
    return '<span title="' + escapeHtml(value) + '">' + escapeHtml(texto) + '</span>';
  }

  function renderEstado(value) {
    var map = {
      BORRADOR: '<span class="erp-badge"><i class="bi bi-pencil-square"></i>Borrador</span>',
      APROBADO: '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Aprobado</span>',
      CERRADO: '<span class="erp-badge erp-badge--info"><i class="bi bi-lock-fill"></i>Cerrado</span>',
    };
    return map[value] || '<span class="erp-badge">' + escapeHtml(value || '---') + '</span>';
  }

  function renderMovimientos(value) {
    var n = parseInt(value) || 0;
    return n > 0 ? '<span class="small">' + n + (n === 1 ? ' línea' : ' líneas') + '</span>' : '<span class="text-muted small">Sin líneas</span>';
  }

  function renderCuadratura(data, type, row) {
    var debe = parseFloat(row.total_debe) || 0;
    var haber = parseFloat(row.total_haber) || 0;
    return Math.abs(debe - haber) < 0.01
      ? '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Cuadra</span>'
      : '<span class="erp-badge erp-badge--danger" title="Débito y crédito no son iguales"><i class="bi bi-x-octagon-fill"></i>Descuadre</span>';
  }

  function renderAcciones(data, type, row) {
    if (!row.uuid) return '';
    return '<button class="btn btn-sm btn-outline-secondary btn-ver-asiento-libro" data-uuid="' + escapeHtml(row.uuid) +
      '" title="Ver detalle del asiento" aria-label="Ver detalle del asiento"><i class="bi bi-eye"></i></button>';
  }

  var COLUMNS = [
    { data: 'numero', title: 'Número', render: function (v) { return renderNumero(v); } },
    { data: 'fecha', title: 'Fecha', render: function (v) { return fmtFecha(v); } },
    { data: 'descripcion', title: 'Descripción', orderable: false, render: function (v) { return renderDescripcion(v); } },
    { data: 'estado', title: 'Estado', render: function (v) { return renderEstado(v); } },
    { data: 'movimientos_count', title: 'Líneas', orderable: false, render: function (v) { return renderMovimientos(v); } },
    { data: 'total_debe', title: 'Débito', className: 'text-end', render: function (v) { return '<span class="erp-num">' + fmtMoney(v) + '</span>'; } },
    { data: 'total_haber', title: 'Crédito', className: 'text-end', render: function (v) { return '<span class="erp-num">' + fmtMoney(v) + '</span>'; } },
    { data: null, title: 'Cuadratura', orderable: false, render: renderCuadratura },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
  ];

  // ---------------------------------------------------------------------------
  // Resumen panel (poblado desde el campo extra `resumen` de la respuesta)
  // ---------------------------------------------------------------------------

  function updateResumen(dt) {
    const el = d.getElementById('resumen-libro-diario');
    if (!el) return;
    const json = dt.ajax.json() || {};
    const r = json.resumen || {};
    const total = r.total_asientos || 0;
    const cuadrados = r.cuadrados || 0;
    const descuadre = r.descuadrados || 0;
    const totalDebe = parseFloat(r.total_debe) || 0;
    const totalHaber = parseFloat(r.total_haber) || 0;
    const cuadra = Math.abs(totalDebe - totalHaber) < 0.01;

    const cuadraBadge = total > 0
      ? (cuadra
        ? '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Todo cuadra</span>'
        : '<span class="erp-badge erp-badge--danger"><i class="bi bi-x-octagon-fill"></i>Descuadre ' + fmtMoney(Math.abs(totalDebe - totalHaber)) + '</span>')
      : '';

    el.innerHTML = '<span class="erp-badge">' + total + (total === 1 ? ' asiento' : ' asientos') + '</span>' +
      (descuadre > 0 ? '<span class="erp-badge erp-badge--danger">' + descuadre + ' descuadrados</span>' : '') +
      '<span class="erp-badge" title="Total de los débitos">Débito ' + fmtMoney(totalDebe) + '</span>' +
      '<span class="erp-badge" title="Total de los créditos">Crédito ' + fmtMoney(totalHaber) + '</span>' +
      cuadraBadge;
  }

  // ---------------------------------------------------------------------------
  // Table init
  // ---------------------------------------------------------------------------

  function _ajaxUrl() {
    const periodoSelect = d.getElementById('filter-periodo-libro');
    const periodoUuid = periodoSelect ? periodoSelect.value : '';
    const fechaInicio = d.getElementById('filter-fecha-inicio-libro')?.value || '';
    const fechaFin = d.getElementById('filter-fecha-fin-libro')?.value || '';
    const estado = d.getElementById('filter-estado-libro')?.value || '';

    const params = new URLSearchParams();
    if (periodoUuid) {
      params.set('periodo_uuid', periodoUuid);
    } else if (fechaInicio && fechaFin) {
      params.set('fecha_inicio', fechaInicio);
      params.set('fecha_fin', fechaFin);
    }
    if (estado) params.set('estado', estado);
    const qs = params.toString();
    return qs ? DT_URL_BASE + '?' + qs : DT_URL_BASE;
  }

  function initTabla() {
    if (inicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, _ajaxUrl(), COLUMNS, {
      pageLength: 25,
      order: [[1, 'asc'], [0, 'asc']],
      onDraw: updateResumen,
      emptyTable: '<div class="erp-empty"><i class="bi bi-journal-bookmark"></i>' +
        '<strong>No hay asientos en este período</strong>' +
        'Elige otro período o rango de fechas y pulsa «Consultar».</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos asientos con esa búsqueda</strong>' +
        'Prueba con otro número o descripción.</div>',
    });
    inicializada = true;
  }

  // ---------------------------------------------------------------------------
  // Load available periods into dropdown
  // ---------------------------------------------------------------------------

  async function loadPeriodos() {
    const select = d.getElementById('filter-periodo-libro');
    if (!select) return;

    try {
      const url = `${PERIODOS_API_URL}?ordering=-periodo&page_size=50`;
      const response = await w.Sintel.Core.Http.request('GET', url);
      if (!response.ok) return;

      const data = response.data;
      const periodos = Array.isArray(data) ? data : (data.results || []);

      while (select.options.length > 1) select.remove(1);

      periodos.forEach(function (p) {
        const opt = d.createElement('option');
        opt.value = p.uuid;
        const estadoLabel = p.estado === 'CERRADO' ? ' [Cerrado]' : '';
        opt.textContent = `${p.periodo}${estadoLabel}`;
        opt.dataset.fechaInicio = p.fecha_inicio;
        opt.dataset.fechaFin = p.fecha_fin;
        select.appendChild(opt);
      });
    } catch (err) {
      console.warn(MOD, 'No se pudieron cargar los periodos:', err);
    }
  }

  // ---------------------------------------------------------------------------
  // Consultar / Refrescar (recarga la tabla con los parametros actuales)
  // ---------------------------------------------------------------------------

  function consultar() {
    const periodoUuid = d.getElementById('filter-periodo-libro')?.value || '';
    const fechaInicio = d.getElementById('filter-fecha-inicio-libro')?.value || '';
    const fechaFin = d.getElementById('filter-fecha-fin-libro')?.value || '';

    if (!periodoUuid && (!fechaInicio || !fechaFin)) {
      showFeedback('Seleccione un periodo o ingrese un rango de fechas.', 'warning');
      return;
    }
    if (!periodoUuid && fechaInicio > fechaFin) {
      showFeedback('La fecha inicio debe ser anterior o igual a la fecha fin.', 'danger');
      return;
    }

    hideFeedback();
    consultado = true;
    initTabla();
    setConsultarLoading(true);
    const dt = w.Sintel.Core.DataTablesFactory.get(TABLA_SELECTOR);
    if (dt) {
      dt.ajax.url(_ajaxUrl()).load(function () {
        setConsultarLoading(false);
        const total = (dt.ajax.json() || {}).recordsTotal || 0;
        if (total === 0) {
          showFeedback('No se encontraron asientos para el periodo seleccionado.', 'info');
        }
      });
    } else {
      setConsultarLoading(false);
    }
  }

  function reload() {
    if (!consultado) return;
    const dt = w.Sintel.Core.DataTablesFactory.get(TABLA_SELECTOR);
    if (dt) dt.ajax.url(_ajaxUrl()).load();
  }

  // ---------------------------------------------------------------------------
  // UI helpers
  // ---------------------------------------------------------------------------

  function setConsultarLoading(loading) {
    const btn = d.getElementById('btn-consultar-libro-diario');
    if (!btn) return;
    btn.disabled = loading;
    btn.innerHTML = loading
      ? '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Cargando...'
      : '<i class="bi bi-search me-1"></i>Consultar';
  }

  function showFeedback(msg, type) {
    const el = d.getElementById('feedback-libro-diario');
    if (!el) return;
    el.className = `alert alert-${type} mb-2`;
    el.textContent = msg;
    el.classList.remove('d-none');
  }

  function hideFeedback() {
    const el = d.getElementById('feedback-libro-diario');
    if (el) el.classList.add('d-none');
  }

  // ---------------------------------------------------------------------------
  // Event listeners
  // ---------------------------------------------------------------------------

  function attachListeners() {
    const btnConsultar = d.getElementById('btn-consultar-libro-diario');
    if (btnConsultar) btnConsultar.addEventListener('click', consultar);

    const btnRefresh = d.getElementById('btn-refrescar-libro-diario');
    if (btnRefresh) btnRefresh.addEventListener('click', consultar);

    // Periodo seleccionado → auto-rellena fechas (informativo -- el dt() ya
    // resuelve periodo_uuid server-side, esto solo sincroniza los inputs).
    const periodoSelect = d.getElementById('filter-periodo-libro');
    if (periodoSelect) {
      periodoSelect.addEventListener('change', function () {
        const opt = this.options[this.selectedIndex];
        const fechaInicio = opt.dataset.fechaInicio || '';
        const fechaFin = opt.dataset.fechaFin || '';
        const elInicio = d.getElementById('filter-fecha-inicio-libro');
        const elFin = d.getElementById('filter-fecha-fin-libro');
        if (elInicio) elInicio.value = fechaInicio;
        if (elFin) elFin.value = fechaFin;
      });
    }

    // Busqueda: nativa de DataTables (columna Numero/Descripcion via
    // search_fields del backend), pero el input viejo (#search-libro-diario)
    // sigue en el HTML -- lo redirigimos a Factory.search().
    const searchInput = d.getElementById('search-libro-diario');
    if (searchInput) {
      searchInput.addEventListener('input', function () {
        if (!consultado || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.search(TABLA_SELECTOR, this.value);
      });
    }

    // Estado: recarga del servidor con filtro
    const filterEstado = d.getElementById('filter-estado-libro');
    if (filterEstado) {
      filterEstado.addEventListener('change', function () {
        if (consultado) reload();
      });
    }

    // Ver detalle del asiento — event delegation, sobre document.body (la
    // tabla se recrea via ajax.load(), nunca via innerHTML swap)
    d.body.addEventListener('click', function (ev) {
      if (!ev.target.closest(TABLA_SELECTOR)) return;
      const btn = ev.target.closest('.btn-ver-asiento-libro');
      if (!btn) return;
      ev.preventDefault();
      const uuid = btn.dataset.uuid;
      if (!uuid || typeof htmx === 'undefined') return;
      // settle:0ms: si el panel se muestra antes de que HTMX acomode los atributos, el foco no entra
      // y «Escape» no lo cierra a partir de la segunda apertura.
      htmx.ajax('GET', `${ASIENTOS_API_URL}${uuid}/render-offcanvas/detalle/`, {
        target: '#offcanvas-container-libro-diario',
        swap: 'innerHTML settle:0ms',
      }).then(function () {
        const offcanvasEl = d.getElementById('offcanvas-asiento-detalle');
        if (offcanvasEl) {
          w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
        }
      });
    });
  }

  // ---------------------------------------------------------------------------
  // Init
  // ---------------------------------------------------------------------------

  function init() {
    if (!w.DOMUtils || typeof w.DOMUtils.onVisibleOnce !== 'function') {
      console.error(MOD, 'DOMUtils.onVisibleOnce no disponible');
      return;
    }

    w.DOMUtils.onVisibleOnce(TAB_ID, function () {
      attachListeners();
      loadPeriodos();
    });
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  w.LibroDiarioList = Object.freeze({
    init,
    reload: consultar,
  });
})(window, document);
