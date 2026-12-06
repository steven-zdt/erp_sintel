/**
 * proveedores_form.js - Gestión de Formularios Proveedores v2.61
 * Responsabilidad: Carga de Offcanvas y Persistencia (Zero Trust).
 */
(function (w, d) {
  'use strict';

  const MOD = '[proveedores:form]';
  const API_URL = '/api/v1/proveedores/';
  const CONTAINER_ID = '#offcanvas-container-proveedores';
  const BOOLEAN_FIELDS = [
    'activo', 'responsable_iva', 'gran_contribuyente', 'autoretenedor',
    'es_retenedor', 'aplica_retefuente', 'aplica_reteica', 'aplica_reteiva'
  ];
  const NUMERIC_FIELDS = [
    'plazo_pago_dias',
    'retefuente_porcentaje',
    'reteica_porcentaje',
    'reteiva_porcentaje'
  ];
  const NULLABLE_FIELDS = [];

  /**
   * Abrir Offcanvas vía HTMX (v2.61.7 - Resiliente)
   */
  async function openOffcanvas(id) {
    let container = d.querySelector(CONTAINER_ID);

    if (!container) {
      console.warn(`${MOD} Contenedor ${CONTAINER_ID} no encontrado. Creando...`);
      container = d.createElement('div');
      container.id = CONTAINER_ID.substring(1);
      d.body.appendChild(container);
    }

    const url = id
      ? `${API_URL}render-offcanvas/editar/?id=${id}`
      : `${API_URL}render-offcanvas/crear/`;

    console.log(`${MOD} Cargando formulario desde: ${url}`);
    return htmx.ajax('GET', url, { target: CONTAINER_ID, swap: 'innerHTML' });
  }

  /**
   * Abrir Offcanvas en modo detalle (con tabs Información + Facturas de
   * Compra + Representantes). `tab` opcional ('representantes') activa esa
   * pestaña automáticamente tras la carga -- usado por el botón
   * "Representantes" de la tabla del Directorio.
   */
  async function openDetalle(id, tab) {
    let container = d.querySelector(CONTAINER_ID);
    if (!container) {
      container = d.createElement('div');
      container.id = CONTAINER_ID.substring(1);
      d.body.appendChild(container);
    }
    const url = `${API_URL}render-offcanvas/detalle/?id=${id}`;
    console.log(`${MOD} Cargando detalle desde: ${url}`);
    const result = await htmx.ajax('GET', url, { target: CONTAINER_ID, swap: 'innerHTML' });
    if (tab === 'representantes') {
      const tabBtn = container.querySelector('#tab-representantes-btn');
      if (tabBtn && w.bootstrap?.Tab) {
        w.bootstrap.Tab.getOrCreateInstance(tabBtn).show();
      } else {
        tabBtn?.click();
      }
    }
    return result;
  }

  /**
   * Listener centralizado para inicializar el Offcanvas tras el swap de HTMX
   */
  d.body.addEventListener('htmx:afterSettle', async (e) => {
    const target = e.detail.target;
    if (target && ('#' + target.id) === CONTAINER_ID) {
      const offcanvasEl = target.querySelector('.offcanvas');
      if (!offcanvasEl) return;

      console.log(`${MOD} DOM Settle detectado, activando offcanvas...`);

      // 1. Mostrar Offcanvas vía UIManager
      if (w.UIManager?.handleOffcanvas) {
        w.UIManager.handleOffcanvas(offcanvasEl, 'show');
      } else {
        // SSoT: window.Sintel.Core.mostrarOffcanvasSeguro (AGENTS.md §26 — nunca getOrCreateInstance)
        w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
      }

      // 2. Detectar modo: detalle (data-proveedor-uuid presente) vs crear/editar
      const isDetalle = !!offcanvasEl.dataset.proveedorUuid;

      if (isDetalle) {
        // Modo detalle: inicializar tabs de historial
        initHistorialCompras(offcanvasEl);
        initRepresentantes(offcanvasEl);
      } else {
        // Modo crear/editar: configurar formulario
        configurarEventos(offcanvasEl);
      }
    }
  });

  // ── Historial Facturas de Compra ─────────────────────────────────────────

  /**
   * Inicializa el tab de Facturas de Compra (lazy: carga al mostrar el tab).
   */
  function initHistorialCompras(offcanvasEl) {
    const uuid = offcanvasEl.dataset.proveedorUuid;
    if (!uuid) return;

    const tabBtn = offcanvasEl.querySelector('#tab-compras-btn');
    if (!tabBtn || tabBtn.dataset.historialBound) return;
    tabBtn.dataset.historialBound = 'true';

    // Filtros de estado (chips)
    const filtroContainer = offcanvasEl.querySelector('#historial-compras-filtros-estado');
    if (filtroContainer) {
      filtroContainer.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-compras-estado]');
        if (!btn) return;
        filtroContainer.querySelectorAll('[data-compras-estado]').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        _cargarHistorialCompras(uuid, btn.dataset.comprasEstado);
      });
    }

    // Carga lazy al activar el tab
    tabBtn.addEventListener('shown.bs.tab', () => {
      const estadoActivo = filtroContainer?.querySelector('[data-compras-estado].active')?.dataset.comprasEstado || '';
      _cargarHistorialCompras(uuid, estadoActivo);
    });
  }

  /**
   * Carga (o recarga) la grilla de Facturas de Compra filtrando por proveedor_uuid.
   */
  function _cargarHistorialCompras(uuid, estado) {
    let url = `/api/v1/facturas/?proveedor_uuid=${uuid}&naturaleza=COMPRA`;
    if (estado) url += `&estado=${encodeURIComponent(estado)}`;

    if (w.SintelProveedoresTables?.historialCompras) {
      try { w.SintelProveedoresTables.historialCompras.destroy(); } catch (_) {}
      w.SintelProveedoresTables.historialCompras = null;
    }

    const COLS = [
      {
        title: 'Número', field: 'numero', width: 130,
        formatter: (cell) => `<span class="fw-semibold small">${cell.getValue() || '—'}</span>`,
      },
      {
        title: 'Fecha', field: 'fecha_emision', width: 100,
        formatter: (cell) => {
          const v = cell.getValue();
          return v ? new Date(v).toLocaleDateString('es-CO') : '—';
        },
      },
      {
        title: 'Estado', field: 'estado', width: 110, hozAlign: 'center',
        formatter: (cell) => {
          const MAP = { ACEPTADA: 'success', ENVIADA: 'warning', ANULADA: 'danger', BORRADOR: 'secondary', RECHAZADA: 'danger' };
          const v = cell.getValue() || '';
          return `<span class="badge bg-${MAP[v] || 'secondary'}">${v}</span>`;
        },
      },
      {
        title: 'Emisor', field: 'emisor_razon_social', minWidth: 180,
        formatter: (cell) => `<span class="small">${cell.getValue() || '—'}</span>`,
      },
      {
        title: 'Total', field: 'total', width: 140, hozAlign: 'right',
        formatter: (cell) => {
          const v = parseFloat(cell.getValue()) || 0;
          // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
          const fmtV = (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(v, { maximumFractionDigits: 0 })
            : v.toLocaleString('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 });
          return `<span class="fw-semibold text-success small">${fmtV}</span>`;
        },
      },
    ];

    if (!w.TabulatorFactory) {
      console.error(`${MOD} TabulatorFactory no disponible`);
      return;
    }

    const t = w.TabulatorFactory.create('#historial-compras-grid', url, COLS, { ajaxSorting: true });
    if (!w.SintelProveedoresTables) w.SintelProveedoresTables = {};
    w.SintelProveedoresTables.historialCompras = t;

    t.on('dataLoaded', (data) => _actualizarKPIsCompras(data));
  }

  /**
   * Actualiza los KPI cards del historial con los datos de la página cargada.
   */
  function _actualizarKPIsCompras(rows) {
    const total = rows.length;
    const monto = rows.reduce((s, r) => s + (parseFloat(r.total) || 0), 0);
    const pendiente = rows
      .filter(r => r.estado === 'ENVIADA' || r.estado === 'BORRADOR')
      .reduce((s, r) => s + (parseFloat(r.total) || 0), 0);

    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    const fmt = (v) => (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
      ? w.DOMUtils.formatCurrency(v, { maximumFractionDigits: 0 })
      : v.toLocaleString('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 });
    const el = (id) => d.getElementById(id);
    if (el('ckpi-total'))    el('ckpi-total').textContent    = total;
    if (el('ckpi-monto'))    el('ckpi-monto').textContent    = fmt(monto);
    if (el('ckpi-pendiente')) el('ckpi-pendiente').textContent = fmt(pendiente);
  }

  // ── Representantes (v3.17.0) ──────────────────────────────────────────────

  /**
   * Inicializa el tab de Representantes (lazy: carga al mostrar el tab).
   * Carga la tabla de representantes cuando el usuario abre la pestaña.
   */
  function initRepresentantes(offcanvasEl) {
    const uuid = offcanvasEl.dataset.proveedorUuid;
    if (!uuid) return;

    const tabBtn = offcanvasEl.querySelector('#tab-representantes-btn');
    if (!tabBtn || tabBtn.dataset.representantesBound) return;
    tabBtn.dataset.representantesBound = 'true';

    // Carga lazy al activar el tab
    tabBtn.addEventListener('shown.bs.tab', () => {
      // Cargar tabla de representantes
      if (w.Sintel?.Proveedores?.Representante?.cargarTabla) {
        w.Sintel.Proveedores.Representante.cargarTabla(uuid);
      }
    });
  }

  // ── Formulario ───────────────────────────────────────────────────────────

  function buildPayload(form) {
    const payload = {};

    form.querySelectorAll('input, select, textarea').forEach((field) => {
      const key = field.name;
      if (!key || field.disabled) return;

      if (field.type === 'checkbox') {
        payload[key] = field.checked;
        return;
      }

      let value = field.value;
      if (typeof value === 'string') {
        value = value.trim();
      }

      if (value === '') {
        if (BOOLEAN_FIELDS.includes(key)) {
          payload[key] = false;
        } else if (NUMERIC_FIELDS.includes(key)) {
          payload[key] = 0;
        } else if (NULLABLE_FIELDS.includes(key)) {
          payload[key] = null;
        } else {
          payload[key] = '';
        }
        return;
      }

      if (NUMERIC_FIELDS.includes(key)) {
        // v3.5.3: Usar parseFloat para soportar porcentajes decimales (ReteICA, etc)
        payload[key] = parseFloat(value) || 0;
        return;
      }

      payload[key] = value;
    });

    // Tipos de suministro: casillas sin `name` (cada una seria un booleano); se envian como lista de codigos.
    payload.tipos_suministro = Array.from(
      form.querySelectorAll('[data-tipo-suministro]:checked')
    ).map((c) => c.getAttribute('data-tipo-suministro'));

    delete payload.id;
    return payload;
  }

  /**
   * Configurar eventos del formulario inyectado
   */
  function configurarEventos(container) {
    const form = container.querySelector('form');
    if (!form) return;

    // Guard: evitar registrar listeners duplicados si htmx:afterSettle dispara múltiples veces
    if (form.dataset.configured === 'true') return;
    form.dataset.configured = 'true';

    form.addEventListener('submit', async function (e) {
      e.preventDefault();
      await guardar(form);
    });

    // Un campo marcado en rojo vuelve a la normalidad en cuanto se corrige.
    const quitarError = (ev) => {
      if (!ev.target.classList || !ev.target.classList.contains('is-invalid')) return;
      ev.target.classList.remove('is-invalid');
      if (!form.querySelector('.is-invalid')) d.querySelector('#form-proveedor-feedback')?.classList.add('d-none');
    };
    form.addEventListener('input', quitarError);
    form.addEventListener('change', quitarError);

    const btnGuardar = container.querySelector('#btn-guardar-proveedor');
    if (btnGuardar) {
      btnGuardar.addEventListener('click', () => form.requestSubmit());
    }

    // [v3.5.0] Lógica de Retenciones
    const checkRetenedor = form.querySelector('#proveedor-es_retenedor');
    const contenedorRetenciones = form.querySelector('#contenedor-retenciones');
    
    if (checkRetenedor && contenedorRetenciones) {
      const toggleRetenciones = () => {
        const isRetenedor = checkRetenedor.checked;
        contenedorRetenciones.classList.toggle('d-none', !isRetenedor);
        
        if (!isRetenedor) {
          // Limpiar todo si se apaga el switch (Zero Waste Frontend)
          ['aplica_retefuente', 'aplica_reteica', 'aplica_reteiva'].forEach(f => {
            const cb = form.querySelector(`#proveedor-${f}`);
            if (cb) cb.checked = false;
          });
          ['retefuente_porcentaje', 'reteica_porcentaje', 'reteiva_porcentaje'].forEach(f => {
            const inp = form.querySelector(`#proveedor-${f}`);
            if (inp) inp.value = 0;
          });
        }
      };

      // v3.5.1: Control fino por campo de retención
      ['retefuente', 'reteica', 'reteiva'].forEach(key => {
        const cb = form.querySelector(`#proveedor-aplica_${key}`);
        const inp = form.querySelector(`#proveedor-${key}_porcentaje`);
        if (cb && inp) {
          const syncInput = () => {
            inp.disabled = !cb.checked;
            if (!cb.checked) inp.value = 0;
          };
          cb.addEventListener('change', syncInput);
          syncInput(); // Inicial
        }
      });

      checkRetenedor.addEventListener('change', toggleRetenciones);
      // Ejecutar inicial (para modo edición)
      toggleRetenciones();
    }

    // Reglas (plantilla de gobernanza) del tipo de persona elegido. Solo informa: el servidor valida.
    const selPersonaReglas = form.querySelector('#proveedor-tipo_persona');
    if (selPersonaReglas) {
      const mostrarReglasDelTipo = async () => {
        const caja = form.querySelector('#proveedor-reglas-tipo');
        const tipo = selPersonaReglas.value;
        if (!caja) return;
        caja.textContent = '';
        if (!tipo) return;
        try {
          const res = await w.Sintel.Core.Http.request(
            'GET', API_URL + 'plantillas/aplicable/?tipo_persona=' + encodeURIComponent(tipo));
          if (!res.ok || tipo !== selPersonaReglas.value) return;
          const p = res.data.parametros;
          const ETIQ = {
            nombre_comercial: 'nombre comercial', email_contacto: 'correo', telefono_contacto: 'teléfono',
            direccion: 'dirección', ciudad: 'ciudad', departamento: 'departamento',
            actividad_economica_ciiu: 'actividad CIIU', cuenta_bancaria: 'cuenta bancaria',
            tipos_suministro: 'tipo de suministro', representante: 'representante legal',
          };
          const avisos = [];
          const exige = Object.keys(ETIQ).filter((k) => p.requisitos[k]).map((k) => ETIQ[k]);
          if (exige.length) avisos.push('exige ' + exige.join(', '));
          const docs = { cc: 'CC', ce: 'CE', nit: 'NIT', pa: 'PA' };
          const okDocs = Object.keys(docs).filter((k) => p.documento[k]);
          if (okDocs.length < 4) avisos.push('documentos admitidos: ' + okDocs.map((k) => docs[k]).join(', '));
          const regs = { simple: 'Simple', ordinario: 'Ordinario', no_resp: 'No responsable de IVA' };
          const okRegs = Object.keys(regs).filter((k) => p.tributario[k]);
          if (okRegs.length < 3) avisos.push('regímenes admitidos: ' + okRegs.map((k) => regs[k]).join(', '));
          if (!p.retenciones.retenedor_permitido) avisos.push('no puede ser agente retenedor');
          if (p.comercial.plazo_pago_max_dias > 0) avisos.push('plazo de pago máximo ' + p.comercial.plazo_pago_max_dias + ' días');
          if (avisos.length) {
            const nombre = res.data.plantilla ? res.data.plantilla.nombre : 'Regla por defecto';
            caja.textContent = nombre + ': ' + avisos.join('; ') + '.';
          }
        } catch (err) {
          // Informativo: si falla no se bloquea el formulario.
        }
      };
      selPersonaReglas.addEventListener('change', mostrarReglasDelTipo);
      mostrarReglasDelTipo();
    }

    // Representante (solo en creación -- ver offcanvas_form.html §1.5).
    // Alterna el panel NATURAL/JURIDICA segun tipo_persona; ambos ocultos
    // si tipo_persona aun no se ha elegido.
    const selectTipoPersona = form.querySelector('#proveedor-tipo_persona');
    const panelNatural = container.querySelector('#representante-natural-panel');
    const panelJuridica = container.querySelector('#representante-juridica-panel');
    if (selectTipoPersona && (panelNatural || panelJuridica)) {
      const toggleRepresentante = () => {
        const esNatural = selectTipoPersona.value === 'NATURAL';
        const esJuridica = selectTipoPersona.value === 'JURIDICA';
        panelNatural?.classList.toggle('d-none', !esNatural);
        panelJuridica?.classList.toggle('d-none', !esJuridica);
      };
      selectTipoPersona.addEventListener('change', toggleRepresentante);
      toggleRepresentante(); // Inicial (JURIDICA es el default del <select>)
    }

  }

  /**
   * Arma el payload del Representante principal a partir del panel visible
   * (NATURAL o JURIDICA) segun tipo_persona -- ver offcanvas_form.html §1.5
   * y ProveedorBusinessService.crear_proveedor(). Solo aplica en creación.
   */
  function buildRepresentantePayload(container, tipoPersona) {
    const val = (id) => container.querySelector(id)?.value?.trim() || '';

    if (tipoPersona === 'NATURAL') {
      return {
        tipo_documento: val('#representante-natural-tipo_documento') || 'CC',
        numero_documento: val('#representante-natural-numero_documento'),
      };
    }
    if (tipoPersona === 'JURIDICA') {
      return {
        tipo_documento: val('#representante-juridica-tipo_documento') || 'CC',
        numero_documento: val('#representante-juridica-numero_documento'),
        nombre_completo: val('#representante-juridica-nombre_completo'),
        email_contacto: val('#representante-juridica-email_contacto'),
        telefono_contacto: val('#representante-juridica-telefono_contacto'),
        cargo: val('#representante-juridica-cargo') || 'Representante Legal',
      };
    }
    return null;
  }

  // ── Errores junto al campo (en lugar del globo del navegador) ───────────

  function marcarError(field, mensaje) {
    field.classList.add('is-invalid');
    let fb = field.parentNode.querySelector(':scope > .invalid-feedback');
    if (!fb) {
      fb = d.createElement('div');
      fb.className = 'invalid-feedback';
      field.insertAdjacentElement('afterend', fb);
    }
    fb.textContent = mensaje;
  }

  function mensajeDeCampo(field) {
    if (field.validity.valueMissing) return 'Este dato es obligatorio.';
    if (field.validity.typeMismatch) return 'El formato no es válido.';
    if (field.validity.rangeUnderflow || field.validity.rangeOverflow) return 'El valor está fuera del rango permitido.';
    return field.validationMessage || 'Revisa este dato.';
  }

  /** Marca los campos invalidos y lleva el foco al primero. Devuelve true si todo esta bien. */
  function validarCamposRequeridos(form) {
    form.querySelectorAll('.is-invalid').forEach((el) => el.classList.remove('is-invalid'));
    const invalidos = [...form.querySelectorAll('input, select, textarea')].filter(
      (f) => !f.disabled && f.offsetParent !== null && !f.checkValidity()
    );
    invalidos.forEach((f) => marcarError(f, mensajeDeCampo(f)));
    const aviso = d.querySelector('#form-proveedor-feedback');
    if (!invalidos.length) {
      if (aviso) aviso.classList.add('d-none');
      return true;
    }
    if (aviso) {
      aviso.textContent = 'Revisa los campos marcados en rojo antes de guardar.';
      aviso.classList.remove('d-none');
    }
    invalidos[0].scrollIntoView({ behavior: 'smooth', block: 'center' });
    invalidos[0].focus({ preventScroll: true });
    return false;
  }

  /**
   * Persistencia Garantizada (Zero Trust + DOM Shield)
   */
  async function guardar(form) {
    if (!validarCamposRequeridos(form)) return;

    const id = form.querySelector('#proveedor-id')?.value || '';
    const payload = buildPayload(form);
    const api = w.Sintel.Proveedores.API;

    if (!api) {
        console.error(`${MOD} Sintel.Proveedores.API no disponible`);
        return;
    }

    // Representante principal: solo en creación (nunca en edición -- el
    // proveedor ya tiene sus representantes gestionables en su propio tab).
    if (!id) {
      const representante = buildRepresentantePayload(form, payload.tipo_persona);
      if (representante) payload.representante = representante;
    }

    // Con un RUT cargado (proveedores.rut.js) el alta va por /proveedores/desde-rut/: conserva el RUT completo y valida
    // NIT/DV; el formulario aporta las correcciones del usuario (ajustes) y el representante.
    const rut = !id && w.Sintel.Proveedores.Rut && w.Sintel.Proveedores.Rut.activo() ? w.Sintel.Proveedores.Rut : null;
    let res = id ? await api.update(id, payload)
      : (rut ? await api.createDesdeRut(rut.construirPeticion(payload)) : await api.create(payload));
    if (rut && !res.ok) res = rut.traducirError(res);

    if (!res.ok) {
      return w.UIManager?.handleError(res, MOD, {
        errorContainerSelector: '#form-proveedor-feedback'
      });
    }

    // Éxito
    if (w.UIManager?.showSuccess) {
        w.UIManager.showSuccess(id ? 'Proveedor actualizado' : 'Proveedor creado');
    } else {
        w.SintelFeedback?.success(id ? 'Proveedor actualizado' : 'Proveedor creado');
    }

    // ⚠️ v2.62.3: Cerrar Offcanvas usando el orquestador central
    const offcanvasEl = form.closest('.offcanvas');
    if (offcanvasEl && w.UIManager?.handleOffcanvas) {
        w.UIManager.handleOffcanvas(offcanvasEl, 'hide');
    } else {
        bootstrap.Offcanvas.getInstance(offcanvasEl)?.hide();
    }
    w.Sintel.Proveedores.Main?.refresh();

    // Notificar a otros modulos (p.ej. Compras.Utils cachea proveedores por 5min)
    // que el catalogo de proveedores cambio, para que invaliden su cache local.
    d.body.dispatchEvent(new Event('proveedor-updated'));
  }

  /**
   * Eliminación en cascada: muestra lo que se borra y pide confirmación.
   */
  async function eliminar(id) {
    const url = `/api/v1/proveedores/${id}/`;
    if (!(await w.Sintel.Core.Eliminacion.confirmar(url, 'el proveedor'))) return;

    w.Sintel.Proveedores.Main?.refresh();
    d.body.dispatchEvent(new Event('proveedor-updated'));
  }

  // Registro en Namespace Global v2.61.4
  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  w.Sintel.Proveedores.Form = {
    openOffcanvas: openOffcanvas,
    openDetalle: openDetalle,
    eliminar: eliminar,
  };

})(window, document);
