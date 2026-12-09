/**
 * compras.utils.js - Helpers centralizados para Compras
 * Namespace: window.Sintel.Compras.Utils
 *
 * Centraliza la carga de catalogos FK compartidos (proveedores, proyectos)
 * con cache en memoria de 5 minutos para evitar llamadas repetidas al endpoint
 * en la misma sesion de trabajo.
 */
(function(w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Compras = w.Sintel.Compras || {};

  var MOD = '[Compras.Utils]';
  var CACHE_TTL_MS = 5 * 60 * 1000; // 5 minutos

  // Caches en memoria: { data: [], timestamp: number }
  var _proveedoresCache = null;
  var _proyectosCache = null;
  var _cotizacionesCache = null;

  /**
   * GET contra el API de Compras via el unico transporte oficial
   * (Sintel.Core.Http, el mismo motor interno de compras.api.js::_fetch) --
   * Fase 5 (PLAN_OPTIMIZACION_COMPRAS...): elimina el segundo sistema HTTP
   * (fetch()+getHeaders()) que vivia solo en este archivo.
   * @returns {Promise<Array>} Lista de resultados (paginados o no)
   */
  async function _getLista(url) {
    var res = await w.Sintel.Core.Http.request('GET', url);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    var data = res.data;
    var lista = (data && data.results) || data;
    return Array.isArray(lista) ? lista : [];
  }

  /**
   * Obtiene proveedores desde el API con cache de 5 minutos.
   * @param {string} [search] - Texto de busqueda bajo demanda (Fase 4)
   * @returns {Promise<Array>} Lista de proveedores
   */
  async function fetchProveedores(search) {
    var query = (search || '').trim();
    // La cache de 5 min solo aplica al catalogo sin filtro (combo inicial);
    // una busqueda con texto siempre golpea el backend (resultados acotados
    // por `?search=`, nunca el catalogo completo -- Fase 4).
    if (!query && _proveedoresCache && (Date.now() - _proveedoresCache.timestamp < CACHE_TTL_MS)) {
      return _proveedoresCache.data;
    }

    var url = w.Sintel.Compras.API.proveedores.list;
    if (query) url += '?search=' + encodeURIComponent(query);

    var proveedores;
    try {
      proveedores = await _getLista(url);
    } catch (err) {
      console.error(MOD, 'Error al cargar proveedores:', err);
      return [];
    }

    if (!query) _proveedoresCache = { data: proveedores, timestamp: Date.now() };
    return proveedores;
  }

  /**
   * Obtiene proyectos desde el API con cache de 5 minutos.
   * @param {string} [search] - Texto de busqueda bajo demanda (Fase 4)
   * @returns {Promise<Array>} Lista de proyectos
   */
  async function fetchProyectos(search) {
    var query = (search || '').trim();
    if (!query && _proyectosCache && (Date.now() - _proyectosCache.timestamp < CACHE_TTL_MS)) {
      return _proyectosCache.data;
    }

    var url = w.Sintel.Compras.API.proyectos.list;
    if (query) url += '?search=' + encodeURIComponent(query);

    var proyectos;
    try {
      proyectos = await _getLista(url);
    } catch (err) {
      console.error(MOD, 'Error al cargar proyectos:', err);
      return [];
    }

    if (!query) _proyectosCache = { data: proyectos, timestamp: Date.now() };
    return proyectos;
  }

  var _requisicionesDisponiblesCache = null;

  /**
   * Obtiene Solicitudes de Compra disponibles para consolidar en una Orden de
   * Compra, con saldo real por fila (Fase 10 de
   * PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md, #32) -- ya filtradas y
   * calculadas server-side por RequisicionCompraSelector.
   * get_available_for_purchase() + ProcurementBudgetControlService (unico
   * calculo de saldo, #20 del plan). Reemplaza el fetch-todas+filtro
   * client-side que usaba esta funcion antes del N:N.
   * @returns {Promise<Array>} Lista de solicitudes de compra disponibles con saldo
   */
  async function fetchRequisicionesDisponibles() {
    if (_requisicionesDisponiblesCache && (Date.now() - _requisicionesDisponiblesCache.timestamp < CACHE_TTL_MS)) {
      return _requisicionesDisponiblesCache.data;
    }

    var requisiciones = [];
    try {
      requisiciones = await w.Sintel.Compras.API.requisiciones.disponiblesParaOrden();
      if (!Array.isArray(requisiciones)) requisiciones = [];
    } catch (err) {
      console.error(MOD, 'Error al cargar requisiciones disponibles:', err);
      return [];
    }

    _requisicionesDisponiblesCache = { data: requisiciones, timestamp: Date.now() };
    return requisiciones;
  }

  /**
   * Obtiene cotizaciones desde el API con cache de 5 minutos. Requerido por
   * el formulario de creacion de RequisicionCompra -- Requisicion.cotizacion
   * es obligatoria desde 2026-09-26 (decision del usuario).
   * @param {string} [search] - Texto de busqueda bajo demanda (Fase 4)
   * @returns {Promise<Array>} Lista de cotizaciones
   */
  async function fetchCotizaciones(search) {
    var query = (search || '').trim();
    if (!query && _cotizacionesCache && (Date.now() - _cotizacionesCache.timestamp < CACHE_TTL_MS)) {
      return _cotizacionesCache.data;
    }

    var url = w.Sintel.Compras.API.cotizaciones.list;
    if (query) url += '?search=' + encodeURIComponent(query);

    var cotizaciones;
    try {
      cotizaciones = await _getLista(url);
    } catch (err) {
      console.error(MOD, 'Error al cargar cotizaciones:', err);
      return [];
    }

    if (!query) _cotizacionesCache = { data: cotizaciones, timestamp: Date.now() };
    return cotizaciones;
  }

  /**
   * Combo de busqueda bajo demanda (texto + resultados), Fase 4
   * (PLAN_OPTIMIZACION_COMPRAS...): reemplaza los <select> que descargaban
   * el catalogo completo de proveedores/proyectos -- 3+ caracteres disparan
   * una busqueda real al servidor (`?search=`, debounce 300ms), mismo
   * criterio UX que los buscadores ya existentes en Compras (Vincular
   * solicitud de compra / Buscar Factura).
   *
   * @param {HTMLFormElement} form
   * @param {Object} cfg
   * @param {string} cfg.inputSelector - input de texto visible
   * @param {string} cfg.hiddenSelector - input hidden con el uuid real (es el
   *   campo que efectivamente viaja en el payload, ver recolectarDatos())
   * @param {string} cfg.resultsSelector - contenedor de resultados
   * @param {function(string): Promise<Array>} cfg.fetchFn
   * @param {function(Object): string} cfg.getValue
   * @param {function(Object): string} cfg.getLabel
   * @param {number} [cfg.minChars=3]
   */
  function initBuscadorAsync(form, cfg) {
    var inputBuscar = form.querySelector(cfg.inputSelector);
    var inputHidden = form.querySelector(cfg.hiddenSelector);
    var resultados = form.querySelector(cfg.resultsSelector);
    if (!inputBuscar || !inputHidden || !resultados) return;

    var minChars = cfg.minChars || 3;
    var timer = null;

    function ocultarResultados() {
      resultados.classList.add('d-none');
      resultados.innerHTML = '';
    }

    // El input oculto no emite eventos solo: se avisa para quien dependa de la seleccion.
    function avisar() { inputHidden.dispatchEvent(new Event('change', { bubbles: true })); }

    function seleccionar(item) {
      inputHidden.value = cfg.getValue(item);
      inputBuscar.value = cfg.getLabel(item);
      ocultarResultados();
      avisar();
    }

    function renderResultados(lista) {
      resultados.innerHTML = '';
      if (!lista.length) {
        var vacio = d.createElement('div');
        vacio.className = 'list-group-item text-muted small';
        vacio.textContent = 'Sin resultados.';
        resultados.appendChild(vacio);
        resultados.classList.remove('d-none');
        return;
      }
      lista.forEach(function(item) {
        var btn = d.createElement('button');
        btn.type = 'button';
        btn.className = 'list-group-item list-group-item-action small';
        btn.textContent = cfg.getLabel(item);
        btn.addEventListener('click', function() { seleccionar(item); });
        resultados.appendChild(btn);
      });
      resultados.classList.remove('d-none');
    }

    inputBuscar.addEventListener('input', function() {
      var q = inputBuscar.value.trim();
      // Editar el texto invalida la seleccion previa hasta elegir un
      // resultado nuevo -- evita enviar un uuid que ya no corresponde al
      // texto visible en pantalla.
      inputHidden.value = '';
      avisar();
      if (timer) clearTimeout(timer);
      if (q.length < minChars) { ocultarResultados(); return; }
      timer = setTimeout(function() {
        cfg.fetchFn(q).then(renderResultados);
      }, 300);
    });

    inputBuscar.addEventListener('focus', function() {
      if (resultados.children.length) resultados.classList.remove('d-none');
    });

    d.addEventListener('click', function(e) {
      if (e.target !== inputBuscar && !resultados.contains(e.target)) ocultarResultados();
    });

    var btnLimpiar = cfg.clearSelector ? form.querySelector(cfg.clearSelector) : null;
    if (btnLimpiar) {
      btnLimpiar.addEventListener('click', function(e) {
        e.preventDefault();
        inputHidden.value = '';
        inputBuscar.value = '';
        ocultarResultados();
        avisar();
      });
    }
  }

  /**
   * Invalida todas las caches.
   */
  function invalidateCache(which) {
    if (!which || which === 'proveedores') _proveedoresCache = null;
    if (!which || which === 'proyectos') _proyectosCache = null;
    if (!which || which === 'cotizaciones') _cotizacionesCache = null;
    if (!which || which === 'requisiciones') _requisicionesDisponiblesCache = null;
  }

  // Remediacion cache-no-invalidada (auditoria 2026-08-06): un Proveedor creado
  // o editado en el modulo Proveedores no se reflejaba en el selector de
  // "Nueva Orden de Compra" hasta recargar toda la pagina, porque nada invalidaba
  // esta cache de 5 minutos al cambiar el catalogo de proveedores en otro modulo
  // de la misma sesion del Workspace. proveedores_form.js dispara este evento
  // sobre document.body tras crear/editar/eliminar un proveedor.
  d.body.addEventListener('proveedor-updated', function() {
    invalidateCache('proveedores');
  });

  /**
   * Resume en una frase lo que la plantilla de gobernanza impone al documento (IVA por defecto,
   * descuento, retenciones, limites). Solo informa: el servidor es quien calcula y valida.
   * @param {Object|null} reglas - {calculo, retenciones, reglas} de la plantilla
   * @returns {string}
   */
  function resumenReglas(reglas) {
    if (!reglas) return '';
    var c = reglas.calculo || {}, r = reglas.retenciones || {}, g = reglas.reglas || {};
    var partes = [];
    if (c.iva_permitido === false) partes.push('no admite IVA');
    else if (c.iva_defecto_pct > 0) partes.push('IVA por defecto ' + c.iva_defecto_pct + ' %');
    if (c.descuento_permitido === false) partes.push('no admite descuento');
    else {
      if (c.descuento_defecto_pct > 0) partes.push('descuento por defecto ' + c.descuento_defecto_pct + ' %');
      if (c.descuento_max_pct < 100) partes.push('descuento máx. ' + c.descuento_max_pct + ' %');
    }
    var ret = [];
    if (r.retefuente_pct > 0) ret.push('ReteFuente ' + r.retefuente_pct + ' %');
    if (r.reteica_pct > 0) ret.push('ReteICA ' + r.reteica_pct + ' %');
    if (r.reteiva_pct > 0) ret.push('ReteIVA ' + r.reteiva_pct + ' % del IVA');
    if (ret.length) partes.push('retiene ' + ret.join(', '));
    if (g.monto_maximo > 0) partes.push('total máx. $' + Number(g.monto_maximo).toLocaleString('es-CO'));
    if (g.tope_aprobacion_automatica > 0) partes.push('solicitudes de compra se aprueban solas hasta $' + Number(g.tope_aprobacion_automatica).toLocaleString('es-CO'));
    if ((g.categorias_permitidas || []).length) {
      var nombres = { MATERIALES: 'materiales', EQUIPOS: 'equipos', MANO_OBRA: 'mano de obra', OTROS: 'otros' };
      partes.push('solo se aprueban solas: ' + g.categorias_permitidas.map(function (c) { return nombres[c] || c; }).join(', '));
    }
    if (g.controlar_valor_cotizacion) partes.push('compara con la cotización (tolera ' + (g.tolerancia_sobrecosto_pct || 0) + ' %)');
    if (g.proyecto_obligatorio) partes.push('exige proyecto');
    if (g.cotizacion_obligatoria) partes.push('exige cotización para aprobar solicitudes de compra');
    if (g.justificacion_obligatoria) partes.push('exige justificación');
    return partes.length ? 'Reglas de la plantilla: ' + partes.join('; ') + '.' : '';
  }

  /** Reglas (objeto) del <option> elegido, o null. */
  function reglasDeOpcion(select) {
    var opt = select && select.options[select.selectedIndex];
    if (!opt || !opt.getAttribute('data-reglas')) return null;
    try { return JSON.parse(opt.getAttribute('data-reglas')); } catch (e) { return null; }
  }

  /** Preselecciona la plantilla marcada "por defecto" si el usuario aun no eligio ninguna. */
  function preseleccionarPorDefecto(select) {
    if (!select || select.value) return;
    for (var i = 0; i < select.options.length; i++) {
      if (select.options[i].getAttribute('data-por-defecto') === '1') { select.selectedIndex = i; return; }
    }
  }

  /**
   * La orden supera su centro de costos: pide el motivo. Devuelve el texto o null si el usuario vuelve.
   * `target`: el panel abierto (retiene el foco, el aviso debe ir dentro de el).
   */
  async function pedirNotaSobrecosto(mensaje, target) {
    var res = await w.Swal.fire({
      title: 'La orden supera su centro de costos',
      text: mensaje,
      input: 'textarea',
      inputLabel: '¿Por qué debe aprobarse esta orden?',
      showCancelButton: true,
      confirmButtonText: 'Enviar con la nota',
      cancelButtonText: 'Volver a la orden',
      inputValidator: function (v) { return v.trim() ? undefined : 'Escribe el motivo.'; },
      target: target || d.body,
    });
    return res.value ? res.value.trim() : null;
  }

  w.Sintel.Compras.Utils = {
    pedirNotaSobrecosto: pedirNotaSobrecosto,
    resumenReglas: resumenReglas,
    reglasDeOpcion: reglasDeOpcion,
    preseleccionarPorDefecto: preseleccionarPorDefecto,
    // Fase 4 (PLAN_OPTIMIZACION_COMPRAS...): combo de busqueda bajo demanda
    // -- reemplaza loadProveedoresSelect/loadProyectosSelect/
    // loadCotizacionesSelect (retirados, sin otro consumidor real -- ver
    // compras_editor.js::initializeEditor).
    initBuscadorAsync: initBuscadorAsync,
    fetchProveedores: fetchProveedores,
    // Expuesta para el widget "Vincular Proyecto" (PLAN_NUEVA_REQUISICION_
    // FORMULARIO.md #17-20) en requisiciones_editor.js.
    fetchProyectos: fetchProyectos,
    // Expuesta para el widget "Vincular Cotización" en
    // requisiciones_editor.js -- reutiliza la misma cache de 5 min, en vez
    // de duplicar el fetch.
    fetchCotizaciones: fetchCotizaciones,
    invalidateCache: invalidateCache
  };

})(window, document);
