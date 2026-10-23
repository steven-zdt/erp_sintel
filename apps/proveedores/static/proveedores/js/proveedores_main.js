// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * proveedores_main.js - Orquestador del Módulo Proveedores
 *
 * La grilla "Directorio de Proveedores" es DataTables 3.x (#tabla-proveedores,
 * mismo patron ya validado en Ventas/Bancos/Facturas/Clientes -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/proveedores/dt/. ProveedorTable/ProveedorTableView
 * (django-tables2) retirados. Cuentas por Pagar (grilla unificada, fuente
 * Python list no QuerySet) sigue en django-tables2/HTMX -- no migrada en
 * esta pasada.
 *
 * Este archivo maneja: init de la tabla, delegacion de eventos
 * (editar/eliminar/ver/representantes, click-en-fila abre detalle via
 * data-uuid en <tr> -- ver createdRow abajo) y los chips de filtro rapido.
 */
(function (w, d) {
  'use strict';

  const MOD = '[proveedores:main]';
  let listEventsBound = false;

  var TABLA_PROV_SELECTOR = '#tabla-proveedores';
  var TABLA_PROV_URL = '/api/v1/proveedores/dt/';
  var _proveedoresTablaInicializada = false;

  var AVATAR_COLORES = ['#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#2563eb', '#ca8a04', '#475569'];

  function fmtCopProv(value) {
    var n = parseFloat(value || 0);
    if (isNaN(n)) return '$ 0';
    return '$ ' + n.toLocaleString('es-CO', { maximumFractionDigits: 0 });
  }

  function escapeHtmlProv(str) {
    var div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function inicialesProv(nombre) {
    var partes = String(nombre || '?').split(/\s+/).filter(function (p) {
      return /[A-Za-zÁÉÍÓÚÑáéíóúñ]/.test(p.charAt(0));
    });
    return ((partes[0] || '?').charAt(0) + (partes[1] ? partes[1].charAt(0) : '')).toUpperCase();
  }

  function colorAvatarProv(nombre) {
    var h = 0;
    String(nombre || '').split('').forEach(function (c) { h = (h * 31 + c.charCodeAt(0)) >>> 0; });
    return AVATAR_COLORES[h % AVATAR_COLORES.length];
  }

  function renderProveedorNombre(value, type, row) {
    var nombre = value || '—';
    // El documento va bajo el nombre (la columna "Documento" queda oculta para dar aire a la tabla).
    var doc = row && (row.nit || row.numero_documento);
    var comercial = (row && row.nombre_comercial && row.nombre_comercial !== value
      ? '<div class="erp-party__meta text-truncate">' + escapeHtmlProv(row.nombre_comercial) + '</div>' : '') +
      (doc ? '<div class="erp-party__meta erp-num">' + escapeHtmlProv(row.tipo_documento_display || 'Doc.') + ' ' + escapeHtmlProv(doc) + '</div>' : '');
    return '<div class="erp-party">' +
      '<span class="erp-avatar" style="--avatar-bg:' + colorAvatarProv(nombre) + '" aria-hidden="true">' + escapeHtmlProv(inicialesProv(nombre)) + '</span>' +
      '<div class="min-w-0"><div class="erp-party__name text-truncate">' + escapeHtmlProv(nombre) + '</div>' + comercial + '</div></div>';
  }

  function renderProveedorTipo(value) {
    return value === 'JURIDICA'
      ? '<span class="erp-badge erp-badge--info"><i class="bi bi-building"></i>Empresa</span>'
      : '<span class="erp-badge"><i class="bi bi-person"></i>Persona</span>';
  }

  function renderProveedorDocumento(data, type, row) {
    if (!row.numero_documento) return '<span class="text-muted small">—</span>';
    return '<span class="small erp-num">' + escapeHtmlProv(row.nit || row.numero_documento) + '</span>';
  }

  function renderProveedorRegimen(data, type, row) {
    var label = row.regimen_tributario_display || '—';
    var ret = row.es_retenedor
      ? '<div class="mt-1"><span class="erp-badge erp-badge--pending" title="Agente retenedor"><i class="bi bi-shield-check"></i>Retenedor</span></div>' : '';
    return '<div class="small">' + escapeHtmlProv(label) + '</div>' + ret;
  }

  function renderProveedorContacto(data, type, row) {
    var parts = [];
    if (row.email_contacto) parts.push('<div class="text-truncate small"><i class="bi bi-envelope me-1 text-muted"></i>' + escapeHtmlProv(row.email_contacto) + '</div>');
    if (row.telefono_contacto) parts.push('<div class="small"><i class="bi bi-telephone me-1 text-muted"></i>' + escapeHtmlProv(row.telefono_contacto) + '</div>');
    if (row.ciudad) parts.push('<div class="small text-muted"><i class="bi bi-geo-alt me-1"></i>' + escapeHtmlProv(row.ciudad) + '</div>');
    return parts.length ? '<div class="lh-sm">' + parts.join('') + '</div>' : '<span class="text-muted small" title="Sin datos de contacto">—</span>';
  }

  function renderProveedorEstado(value) {
    return value
      ? '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Activo</span>'
      : '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactivo</span>';
  }

  function renderProveedorCartera(data, type, row) {
    var c = row.cuentas_pagar_resumen || { pendiente_count: 0, pagada_count: 0, total_count: 0 };
    if (!c.total_count) return '<span class="text-muted small" title="Aun no hay facturas de este proveedor">Sin facturas</span>';
    if (c.pendiente_count > 0) {
      return '<div class="erp-money erp-num text-start" style="color:var(--erp-pending)">' + fmtCopProv(c.pendiente_monto) + '</div>' +
        '<div class="erp-party__meta">' + c.pendiente_count + (c.pendiente_count === 1 ? ' factura por pagar' : ' facturas por pagar') + '</div>';
    }
    return '<span class="erp-badge erp-badge--ok" title="Todas sus facturas estan pagadas"><i class="bi bi-check-circle-fill"></i>Al día</span>';
  }

  function renderProveedorAcciones(data, type, row) {
    var isActive = row.activo === true;
    var deleteDisabled = isActive ? 'disabled' : '';
    var deleteClass = isActive ? 'opacity-50' : '';
    var deleteTitle = isActive ? 'Inactívalo antes de eliminarlo' : 'Eliminar';
    return '<div class="btn-group btn-group-sm">' +
      '<button type="button" class="btn btn-outline-secondary btn-view-proveedor" data-id="' + escapeHtmlProv(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
      '<button type="button" class="btn btn-outline-secondary btn-edit-proveedor" data-id="' + escapeHtmlProv(row.uuid) + '" title="Editar" aria-label="Editar"><i class="bi bi-pencil"></i></button>' +
      '<button type="button" class="btn btn-outline-secondary btn-representantes-proveedor" data-id="' + escapeHtmlProv(row.uuid) + '" title="Representantes" aria-label="Representantes"><i class="bi bi-person-check"></i></button>' +
      '<button type="button" class="btn btn-outline-danger btn-delete-proveedor ' + deleteClass + '" data-id="' + escapeHtmlProv(row.uuid) + '" ' + deleteDisabled + ' title="' + deleteTitle + '" aria-label="Eliminar"><i class="bi bi-trash"></i></button>' +
      '</div>';
  }

  var PROVEEDORES_COLUMNS = [
    { data: 'razon_social', title: 'Proveedor', render: renderProveedorNombre },
    { data: 'tipo_persona', title: 'Tipo', render: renderProveedorTipo },
    { data: null, title: 'Documento', orderable: false, visible: false, render: renderProveedorDocumento },
    { data: null, title: 'Régimen', render: renderProveedorRegimen },
    { data: null, title: 'Contacto', orderable: false, searchable: false, render: renderProveedorContacto },
    { data: 'activo', title: 'Estado', render: renderProveedorEstado },
    { data: 'cuentas_pagar_resumen', title: 'Le debes', orderable: false, searchable: false, render: renderProveedorCartera },
    { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderProveedorAcciones },
  ];

  // Filtros combinados: tarjeta (estado/retenedor) + tipo de persona.
  // Columna 1 = tipo_persona, 3 = es_retenedor, 5 = activo (ProveedorViewSet.dt() -- column_filters).
  var ETIQUETA_FILTRO_PROV = { ACTIVO: 'Activos', RETENEDOR: 'Agentes retenedores', INACTIVO: 'Inactivos' };
  var filtroTarjetaProv = '';
  var filtroTipoProv = '';

  function aplicarFiltrosProveedores() {
    var Factory = w.Sintel.Core.DataTablesFactory;
    Factory.columnSearch(TABLA_PROV_SELECTOR, 1, filtroTipoProv);
    Factory.columnSearch(TABLA_PROV_SELECTOR, 3, filtroTarjetaProv === 'RETENEDOR' ? 'true' : '');
    Factory.columnSearch(TABLA_PROV_SELECTOR, 5, filtroTarjetaProv === 'ACTIVO' ? 'true' : filtroTarjetaProv === 'INACTIVO' ? 'false' : '');
    pintarFiltrosProveedores();
  }

  function pintarFiltrosProveedores() {
    d.querySelectorAll('#proveedores-kpis-panel [data-filtro-prov]').forEach(function (card) {
      var activa = card.dataset.filtroProv === filtroTarjetaProv;
      card.classList.toggle('is-active', activa);
      card.setAttribute('aria-pressed', activa ? 'true' : 'false');
    });
    d.querySelectorAll('#filtros-tipo-proveedores [data-tipo-prov]').forEach(function (b) {
      b.classList.toggle('active', b.dataset.tipoProv === filtroTipoProv);
    });
    var chip = d.getElementById('proveedores-filtro-chip');
    var hint = d.getElementById('proveedores-filtro-hint');
    var texto = d.getElementById('proveedores-filtro-chip-texto');
    if (chip && hint && texto) {
      chip.classList.toggle('d-none', !filtroTarjetaProv);
      hint.classList.toggle('d-none', !!filtroTarjetaProv);
      if (filtroTarjetaProv) texto.textContent = 'Mostrando: ' + ETIQUETA_FILTRO_PROV[filtroTarjetaProv];
    }
  }

  function bindFiltrosTipoProveedor() {
    var panel = d.getElementById('proveedores-kpis-panel');
    if (panel) {
      panel.addEventListener('click', function (ev) {
        var card = ev.target.closest('[data-filtro-prov]');
        if (!card) return;
        // Un segundo clic en la tarjeta activa quita el filtro.
        filtroTarjetaProv = card.dataset.filtroProv === filtroTarjetaProv ? '' : card.dataset.filtroProv;
        aplicarFiltrosProveedores();
      });
    }
    // Las tarjetas se re-renderizan por HTMX: el estado activo vive aqui y se repinta tras cada swap.
    d.body.addEventListener('htmx:afterSwap', function (ev) {
      if (ev.target && ev.target.id === 'proveedores-kpis-panel') pintarFiltrosProveedores();
    });
    var quitar = d.getElementById('proveedores-filtro-quitar');
    if (quitar) quitar.addEventListener('click', function () { filtroTarjetaProv = ''; aplicarFiltrosProveedores(); });

    var contenedor = d.getElementById('filtros-tipo-proveedores');
    if (contenedor) {
      contenedor.addEventListener('click', function (ev) {
        var btn = ev.target.closest('[data-tipo-prov]');
        if (!btn) return;
        filtroTipoProv = btn.dataset.tipoProv;
        aplicarFiltrosProveedores();
      });
    }
  }

  function initProveedoresTabla() {
    if (_proveedoresTablaInicializada) return;
    if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
    w.Sintel.Core.DataTablesFactory.create(TABLA_PROV_SELECTOR, TABLA_PROV_URL, PROVEEDORES_COLUMNS, {
      pageLength: 20,
      order: [[0, 'asc']],
      // data-uuid en <tr> replica el rowClick de Tabulator (ver delegacion
      // de "click en fila" mas abajo).
      createdRow: function (tr, rowData) {
        if (rowData && rowData.uuid) tr.setAttribute('data-uuid', rowData.uuid);
      },
      emptyTable: '<div class="erp-empty"><i class="bi bi-truck"></i>' +
        '<strong>Aún no tienes proveedores</strong>' +
        'Crea el primero con el botón «Nuevo proveedor» o importa una lista.</div>',
      zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
        '<strong>No encontramos proveedores con ese filtro</strong>' +
        'Prueba otra búsqueda o quita el filtro activo.</div>',
    });
    bindFiltrosTipoProveedor();
    _proveedoresTablaInicializada = true;
  }

  // Funcion global de refresco: recarga la tabla DataTables.
  w.refreshProveedoresTable = function () {
    if (w.Sintel && w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
      w.Sintel.Core.DataTablesFactory.reload(TABLA_PROV_SELECTOR);
    }
  };

  /**
   * Delegación de eventos resiliente (v2.61.7)
   */
  function initListEvents() {
    if (listEventsBound) return;

    console.log(`${MOD} Inicializando delegación de eventos global...`);

    d.addEventListener('click', function(e) {
      // Acciones de Tabla (Ver/Editar/Representantes/Eliminar)
      // NOTA: Boton "Nuevo" es HTMX declarativo (hx-get en [data-create-button]) — no requiere JS.
      const btnAction = e.target.closest(
        '.btn-view-proveedor, .btn-edit-proveedor, .btn-representantes-proveedor, .btn-delete-proveedor'
      );
      if (btnAction) {
        e.stopPropagation();
        if (btnAction.disabled || btnAction.classList.contains('disabled')) return;

        const id = btnAction.getAttribute('data-id');
        if (!id) return;

        if (btnAction.classList.contains('btn-view-proveedor')) {
          w.Sintel.Proveedores.Form?.openDetalle(id);
        } else if (btnAction.classList.contains('btn-edit-proveedor')) {
          w.Sintel.Proveedores.Form?.openOffcanvas(id);
        } else if (btnAction.classList.contains('btn-representantes-proveedor')) {
          w.Sintel.Proveedores.Form?.openDetalle(id, 'representantes');
        } else if (btnAction.classList.contains('btn-delete-proveedor')) {
          w.Sintel.Proveedores.Form?.eliminar(id);
        }
        return;
      }

      // Click en fila (fuera de un boton) abre detalle -- replica el
      // rowClick de Tabulator. data-uuid viene de row_attrs en tables.py.
      const row = e.target.closest('#tabla-proveedores tbody tr[data-uuid]');
      if (row) {
        if (e.target.closest('button')) return;
        const identifier = row.getAttribute('data-uuid');
        if (identifier) w.Sintel.Proveedores.Form?.openDetalle(identifier);
      }

      // Chips de filtro (Directorio / Cuentas por Pagar): marcar visualmente
      // el chip clickeado como activo dentro de su propio grupo -- hx-get/
      // hx-include ya disparan la recarga de la tabla via HTMX, esto solo
      // sincroniza el estado visual del boton.
      const chip = e.target.closest('[data-filtro-cxp]');
      if (chip) {
        const grupo = chip.closest('#filtros-estado-cuentas-pagar');
        grupo?.querySelectorAll('button').forEach((b) => b.classList.remove('active'));
        chip.classList.add('active');
      }
    });

    listEventsBound = true;
  }

  /**
   * Vincula eventos de cambio de subtab (v3.17.0: agregado soporte para Representantes)
   */
  function initSubtabRedraws() {
    const tabCuentasPagar = d.querySelector('#subtab-cuentas-pagar-btn');
    const tabRepresentantes = d.querySelector('#subtab-representantes-btn');

    if (tabCuentasPagar) {
      tabCuentasPagar.addEventListener('shown.bs.tab', function() {
        console.log(`${MOD} Subtab Cuentas por Pagar activado.`);
      });
    }

    if (tabRepresentantes) {
      // Representantes: inicializado por representantes_directory.html (lazy-load)
      tabRepresentantes.addEventListener('shown.bs.tab', function() {
        console.log(`${MOD} Subtab Representantes activado (v3.17.0).`);
      });
    }
  }

  // Registro en Namespace Global
  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  w.Sintel.Proveedores.Main = {
    init: initListEvents,
    redraw: () => {
      var dt = w.Sintel.Core && w.Sintel.Core.DataTablesFactory && w.Sintel.Core.DataTablesFactory.get(TABLA_PROV_SELECTOR);
      if (dt) dt.columns.adjust();
    },
    refresh: () => w.refreshProveedoresTable()
  };

  initListEvents();
  initSubtabRedraws();

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', initProveedoresTabla);
  } else {
    initProveedoresTabla();
  }

  d.addEventListener('tab-activated', function (event) {
    if (event.detail && event.detail.tabName === 'proveedores') {
      setTimeout(function () {
        initProveedoresTabla();
        requestAnimationFrame(function () { w.Sintel.Proveedores.Main.redraw(); });
      }, 100);
    }
  });

})(window, document);
