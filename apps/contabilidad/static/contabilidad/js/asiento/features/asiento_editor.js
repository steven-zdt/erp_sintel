/**
 * asiento_editor.js - Feature Editor para AsientoContable v2.61
 * ⚠️ v3.5 Architecture: DOM Shield implemented (no name attributes in HTML)
 * ⚠️ Feature-Sliced Design: Encargado exclusivamente del ciclo de vida del Offcanvas (abrir, recolectar JSON, guardar)
 * ⚠️ Error Boundary: Todo el manejo de errores (400, 422, 500) DEBE delegarse al UIManager y ErrorHandler
 * 
 * Dependencias globales requeridas:
 * - AsientoAPI (definido en asiento.api.js)
 * - CuentaAPI (definido en cuenta.api.js)
 * - UIManager (definido en ui-manager.js)
 */
(function (w, d) {
  'use strict';

  const MOD = '[asiento.editor]';
  const ERROR_CONTAINER_ID = '#error-container-asiento';
  let movimientoIndex = 0;
  let cuentasCache = null;

  // Columnas tributarias estructuradas del movimiento (las puebla el Pull contable).
  // El editor no las edita: solo las preserva (round-trip) para que una edicion no las
  // resetee a 0. Mapea cada campo del modelo/serializer a su input oculto en la fila.
  const CAMPOS_IMPUESTOS = {
    base_iva: '.input-base-iva',
    iva_generado: '.input-iva-generado',
    iva_descontable: '.input-iva-descontable',
    retefuente: '.input-retefuente',
    reteica: '.input-reteica',
  };

  // Datos del servidor: se escapan antes de insertarlos como HTML (contenido y atributos).
  function escapeHtml(valor) {
    return String(valor == null ? '' : valor)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function _numImp(v) {
    const n = parseFloat(v);
    return Number.isFinite(n) ? n : 0;
  }

  /**
   * Carga los valores tributarios del movimiento en sus inputs ocultos y arma el
   * texto legible de la columna "Impuestos". Prefiere `impuestos_detalle` (ya lo
   * formatea el serializer); si no viene, no muestra nada ("—").
   */
  function setImpuestosOcultos(row, mov) {
    Object.entries(CAMPOS_IMPUESTOS).forEach(([campo, selector]) => {
      const el = row.querySelector(selector);
      if (el) el.value = String(_numImp(mov[campo]));
    });
    const display = row.querySelector('.movimiento-impuestos-display');
    if (display) {
      const texto = (mov.impuestos_detalle || '').trim();
      display.textContent = texto || '—';
    }
  }

  /**
   * Lee los valores tributarios de los inputs ocultos de una fila para reenviarlos.
   * Devuelve un objeto con las 5 columnas (0 si la fila no las tiene, p. ej. una
   * fila agregada a mano o el flujo de creacion manual).
   */
  function leerImpuestosOcultos(row) {
    const out = {};
    Object.entries(CAMPOS_IMPUESTOS).forEach(([campo, selector]) => {
      out[campo] = _numImp(row.querySelector(selector)?.value);
    });
    return out;
  }

  /**
   * Carga las cuentas contables para el select de movimientos
   */
  async function loadCuentas() {
    if (cuentasCache) return cuentasCache;

    try {
      if (w.CuentaAPI && typeof w.CuentaAPI.lookup === 'function') {
        cuentasCache = await w.CuentaAPI.lookup();
        return cuentasCache;
      }
    } catch (err) {
      console.error(MOD, 'Error cargando cuentas:', err);
    }
    return [];
  }

  /**
   * Agrega una nueva fila de movimiento a la tabla
   */
  async function agregarMovimiento() {
    const tbody = d.querySelector('#tbody-movimientos');
    if (!tbody) return;

    const template = d.querySelector('#template-movimiento-row');
    if (!template) return;

    const clone = template.content.cloneNode(true);
    const row = clone.querySelector('tr');
    movimientoIndex++;
    row.setAttribute('data-movimiento-index', movimientoIndex);
    row.querySelector('.movimiento-orden').textContent = movimientoIndex;

    // Cargar cuentas en el select legacy o preparar buscador PUC.
    const selectCuenta = row.querySelector('.select-cuenta');
    if (selectCuenta) {
      const cuentas = await loadCuentas();
      cuentas.forEach(cuenta => {
        const option = d.createElement('option');
        option.value = cuenta.id;
        option.textContent = `${cuenta.codigo} - ${cuenta.nombre}`;
        selectCuenta.appendChild(option);
      });
    }
    initPucSearch(row);

    // Event listener para eliminar movimiento
    const btnEliminar = row.querySelector('.btn-eliminar-movimiento');
    if (btnEliminar) {
      btnEliminar.addEventListener('click', () => {
        row.remove();
        actualizarTotales();
      });
    }

    // Event listeners para actualizar totales cuando cambian los valores
    const inputDebe = row.querySelector('.input-debe');
    const inputHaber = row.querySelector('.input-haber');
    
    if (inputDebe) {
      inputDebe.addEventListener('input', actualizarTotales);
    }
    if (inputHaber) {
      inputHaber.addEventListener('input', actualizarTotales);
    }

    tbody.appendChild(clone);
    actualizarTotales();
    return row;
  }

  function initPucSearch(row) {
    const searchInput = row.querySelector('.input-puc-search');
    const hiddenCuentaId = row.querySelector('.input-cuenta-id');
    const results = row.querySelector('.puc-search-results');
    if (!searchInput || !hiddenCuentaId || !results) return;

    let timer = null;
    searchInput.addEventListener('input', () => {
      const query = searchInput.value.trim();
      hiddenCuentaId.value = '';
      clearTimeout(timer);
      if (query.length < 2) {
        results.classList.add('d-none');
        results.innerHTML = '';
        return;
      }
      timer = setTimeout(async () => {
        try {
          const cuentas = w.CuentaAPI && typeof w.CuentaAPI.searchAuxiliares === 'function'
            ? await w.CuentaAPI.searchAuxiliares(query)
            : await loadCuentas();
          const filtradas = (cuentas || []).filter(c => {
            const txt = `${c.codigo || ''} ${c.nombre || ''}`.toLowerCase();
            return txt.includes(query.toLowerCase());
          }).slice(0, 12);
          renderPucResults(filtradas, searchInput, hiddenCuentaId, results);
        } catch (err) {
          console.error(MOD, 'Error buscando cuentas PUC:', err);
          results.classList.add('d-none');
        }
      }, 250);
    });

    searchInput.addEventListener('blur', () => {
      setTimeout(() => results.classList.add('d-none'), 180);
    });
  }

  function renderPucResults(cuentas, searchInput, hiddenCuentaId, results) {
    results.innerHTML = '';
    if (!cuentas.length) {
      results.innerHTML = '<div class="list-group-item small text-muted">Sin cuentas auxiliares nivel 6</div>';
      results.classList.remove('d-none');
      return;
    }
    cuentas.forEach(cuenta => {
      const btn = d.createElement('button');
      btn.type = 'button';
      btn.className = 'list-group-item list-group-item-action small py-2';
      btn.innerHTML = `<span class="fw-bold text-primary">${escapeHtml(cuenta.codigo)}</span> - ${escapeHtml(cuenta.nombre)}`;
      btn.addEventListener('mousedown', (ev) => {
        ev.preventDefault();
        searchInput.value = `${cuenta.codigo} - ${cuenta.nombre}`;
        hiddenCuentaId.value = cuenta.id;
        results.classList.add('d-none');
      });
      results.appendChild(btn);
    });
    results.classList.remove('d-none');
  }

  /**
   * Actualiza los totales de débito y crédito y verifica cuadratura
   */
  function actualizarTotales() {
    const tbody = d.querySelector('#tbody-movimientos');
    if (!tbody) return;

    let totalDebe = 0;
    let totalHaber = 0;

    tbody.querySelectorAll('tr').forEach((row, index) => {
      const debe = parseFloat(row.querySelector('.input-debe')?.value || 0);
      const haber = parseFloat(row.querySelector('.input-haber')?.value || 0);
      totalDebe += debe;
      totalHaber += haber;
      
      // Actualizar número de orden
      const ordenSpan = row.querySelector('.movimiento-orden');
      if (ordenSpan) {
        ordenSpan.textContent = index + 1;
      }
    });

    // Actualizar displays
    const totalDebeDisplay = d.querySelector('#total-debe-display');
    const totalHaberDisplay = d.querySelector('#total-haber-display');
    const resumenTotalDebe = d.querySelector('#resumen-total-debe');
    const resumenTotalHaber = d.querySelector('#resumen-total-haber');
    const resumenDiferencia = d.querySelector('#resumen-diferencia');
    const resumenStatus = d.querySelector('#resumen-status');
    const cuadraturaStatus = d.querySelector('#cuadratura-status');
    const cuadraturaDiferencia = d.querySelector('#cuadratura-diferencia');
    const rowCuadratura = d.querySelector('#row-cuadratura');
    const btnGuardar = d.querySelector('#btn-guardar-asiento-crear, #btn-guardar-asiento-editar');

    const diferencia = Math.abs(totalDebe - totalHaber);
    // es-CO agrupa con punto de miles y coma decimal (123.568,05); currency: 'COP' pone el simbolo "$".
    const formatter = new Intl.NumberFormat('es-CO', {
      style: 'currency',
      currency: 'COP',
      minimumFractionDigits: 2,
      maximumFractionDigits: 2
    });
    const fmtMoney = (v) => (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
      ? w.DOMUtils.formatCurrency(v, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
      : formatter.format(v);

    if (totalDebeDisplay) totalDebeDisplay.textContent = fmtMoney(totalDebe);
    if (totalHaberDisplay) totalHaberDisplay.textContent = fmtMoney(totalHaber);
    if (resumenTotalDebe) resumenTotalDebe.textContent = fmtMoney(totalDebe);
    if (resumenTotalHaber) resumenTotalHaber.textContent = fmtMoney(totalHaber);
    if (resumenDiferencia) resumenDiferencia.textContent = fmtMoney(diferencia);
    
    if (diferencia < 0.01) {
      // Cuadrado
      if (resumenStatus) {
        resumenStatus.className = 'badge bg-success';
        resumenStatus.textContent = 'Cuadrado';
      }
      if (cuadraturaStatus) {
        cuadraturaStatus.innerHTML = '<i class="bi bi-check-circle text-success me-1"></i>Cuadrado';
      }
      if (rowCuadratura) rowCuadratura.classList.add('d-none');
      if (btnGuardar) btnGuardar.disabled = false;
    } else {
      // No cuadra
      if (resumenStatus) {
        resumenStatus.className = 'badge bg-danger';
        resumenStatus.textContent = 'No cuadra';
      }
      if (cuadraturaStatus) {
        cuadraturaStatus.innerHTML = '<i class="bi bi-x-circle text-danger me-1"></i>No cuadra';
      }
      if (cuadraturaDiferencia) {
        cuadraturaDiferencia.textContent = `Diferencia: ${formatter.format(diferencia)}`;
      }
      if (rowCuadratura) rowCuadratura.classList.remove('d-none');
      
      // ⚠️ v3.5: Permitir guardar aunque no cuadre si está en BORRADOR
      const estado = d.querySelector('#select-estado')?.value;
      if (estado === 'BORRADOR') {
        if (btnGuardar) btnGuardar.disabled = false;
      } else {
        if (btnGuardar) btnGuardar.disabled = true;
      }
    }
  }

  /**
   * Recolecta los datos del formulario y los convierte a objeto JSON
   * ⚠️ DOM Shield: Recolección manual dirigida
   */
  function collectFormData(formId) {
    const form = d.querySelector(formId);
    if (!form) {
      console.error(MOD, 'Formulario no encontrado:', formId);
      return null;
    }

    const data = {
      numero: d.querySelector('#input-numero')?.value?.trim() || null,
      fecha: d.querySelector('#input-fecha')?.value || null,
      estado: d.querySelector('#select-estado')?.value || 'BORRADOR',
      descripcion: d.querySelector('#input-descripcion')?.value?.trim() || ''
    };

    // Sin la lista cargada no se sabe qué quiere el usuario: no enviarlo conserva el tipo guardado.
    const selectTipo = form.querySelector('#select-tipo-comprobante');
    if (selectTipo?.dataset.loaded === 'true') data.tipo_comprobante_id = selectTipo.value || null;

    // Recoleccionar movimientos
    const movimientos = [];
    const tbody = d.querySelector('#tbody-movimientos');
    if (tbody) {
      tbody.querySelectorAll('tr').forEach(row => {
        const cuentaId = row.querySelector('.input-cuenta-id')?.value || row.querySelector('.select-cuenta')?.value;
        const cuentaText = row.querySelector('.input-puc-search')?.value || '';
        const cuentaCodigo = cuentaText.split('-')[0]?.trim() || '';
        const descripcion = row.querySelector('.input-descripcion-mov')?.value || '';
        const debe = parseFloat(row.querySelector('.input-debe')?.value || 0);
        const haber = parseFloat(row.querySelector('.input-haber')?.value || 0);
        
        const terceroNit = row.querySelector('.input-tercero-nit')?.value || null;
        const terceroRazonSocial = row.querySelector('.input-tercero-razon-social')?.value || null;

        if (cuentaId && (debe > 0 || haber > 0)) {
          movimientos.push({
            cuenta: parseInt(cuentaId),
            cuenta_id: parseInt(cuentaId),
            cuenta_codigo: cuentaCodigo || null,
            descripcion: descripcion ? descripcion.trim() : '',
            debe: parseFloat(debe.toFixed(2)),
            haber: parseFloat(haber.toFixed(2)),
            tercero_nit: terceroNit ? terceroNit.trim() : null,
            tercero_razon_social: terceroRazonSocial ? terceroRazonSocial.trim() : null,
            // Valores tributarios reales: se reenvian tal cual se cargaron (inputs ocultos)
            // para no perderlos al reemplazar los movimientos en el backend.
            ...leerImpuestosOcultos(row)
          });
        }
      });
    }

    data.movimientos = movimientos;
    return data;
  }

  /**
   * Cierra el offcanvas activo
   */
  function closeOffcanvas(offcanvasId) {
    const offcanvasEl = d.querySelector(offcanvasId);
    if (offcanvasEl && w.bootstrap && w.bootstrap.Offcanvas) {
      const offcanvas = w.bootstrap.Offcanvas.getInstance(offcanvasEl);
      if (offcanvas) {
        offcanvas.hide();
      }
    }
  }

  /**
   * Maneja el guardado de un asiento (crear o actualizar)
   */
  async function handleSave(mode) {
    const formId = mode === 'create' ? '#form-asiento-crear' : '#form-asiento-editar';
    const offcanvasId = mode === 'create' ? '#offcanvas-asiento-crear' : '#offcanvas-asiento-editar';
    
    if (!w.AsientoAPI) {
      console.error(MOD, 'AsientoAPI no está disponible');
      return;
    }

    const data = collectFormData(formId);
    if (!data) return;

    try {
      let result;
      if (mode === 'create') {
        result = await w.AsientoAPI.create(data);
      } else {
        const id = d.querySelector('#input-uuid')?.value;
        if (!id) {
          console.error(MOD, 'UUID de asiento no encontrado');
          return;
        }
        result = await w.AsientoAPI.update(id, data);
      }

      // Éxito: Recargar tabla y cerrar offcanvas
      if (w.AsientoList && typeof w.AsientoList.reload === 'function') {
        w.AsientoList.reload();
      }

      closeOffcanvas(offcanvasId);

      if (w.SintelFeedback) {
        w.SintelFeedback.success(mode === 'create' ? 'Asiento creado correctamente' : 'Asiento actualizado correctamente');
      }
    } catch (error) {
      console.error(MOD, 'Error guardando asiento:', error);
      if (w.UIManager && typeof w.UIManager.handleError === 'function') {
        w.UIManager.handleError(error, MOD);
      }
    }
  }

  /**
   * Maneja la aprobación de un asiento
   */
  async function handleAprobar(id) {
    if (!id || !w.AsientoAPI) return;

    try {
      await w.AsientoAPI.aprobar(id);
      if (w.AsientoList && typeof w.AsientoList.reload === 'function') {
        w.AsientoList.reload();
      }
      if (w.SintelFeedback) {
        w.SintelFeedback.success('Asiento aprobado correctamente');
      }
    } catch (error) {
      console.error(MOD, 'Error aprobando asiento:', error);
      if (w.UIManager && typeof w.UIManager.handleError === 'function') {
        w.UIManager.handleError(error, MOD);
      }
    }
  }

  /**
   * Borra el asiento y lo genera de nuevo desde su documento (solo ADMIN, desde el detalle)
   */
  async function handleRecrear(boton) {
    if (!w.AsientoAPI || boton.disabled) return;
    const aviso = d.getElementById('ctb-rec-error');
    aviso.classList.add('d-none');
    boton.disabled = true;
    try {
      const nuevo = await w.AsientoAPI.recrear(boton.dataset.uuid);
      w.bootstrap?.Offcanvas.getInstance(d.getElementById('offcanvas-asiento-detalle'))?.hide();
      if (w.AsientoList && typeof w.AsientoList.reload === 'function') {
        w.AsientoList.reload();
      }
      w.SintelFeedback?.success(`Asiento generado de nuevo: ${nuevo.numero}`);
    } catch (error) {
      console.error(MOD, 'Error generando el asiento de nuevo:', error);
      boton.disabled = false;
      const datos = error.data || {};
      const detalle = datos.asiento || datos.tercero_nit || datos.message || datos.detail || error.message;
      aviso.textContent = [].concat(detalle).join(' ');
      aviso.classList.remove('d-none');
    }
  }

  d.addEventListener('click', (ev) => {
    const boton = ev.target.closest('#ctb-rec-confirmar');
    if (boton) handleRecrear(boton);
  });

  /**
   * Maneja la eliminación de un asiento
   */
  async function handleDelete(id) {
    if (!id || !w.AsientoAPI) return;

    try {
      await w.AsientoAPI.delete(id);
      if (w.AsientoList && typeof w.AsientoList.reload === 'function') {
        w.AsientoList.reload();
      }
      if (w.SintelFeedback) {
        w.SintelFeedback.success('Asiento eliminado correctamente');
      }
    } catch (error) {
      console.error(MOD, 'Error eliminando asiento:', error);
      if (w.UIManager && typeof w.UIManager.handleError === 'function') {
        w.UIManager.handleError(error, MOD);
      }
    }
  }

  /**
   * Event listeners
   */
  function attachEditorListeners() {
    d.addEventListener('click', (ev) => {
      const btnCrear = ev.target.closest('#btn-guardar-asiento-crear');
      if (btnCrear) {
        ev.preventDefault();
        handleSave('create');
      }

      const btnEditar = ev.target.closest('#btn-guardar-asiento-editar');
      if (btnEditar) {
        ev.preventDefault();
        handleSave('update');
      }

      const btnAgregar = ev.target.closest('#btn-agregar-movimiento');
      if (btnAgregar) {
        ev.preventDefault();
        agregarMovimiento();
      }
    });

    d.addEventListener('change', (ev) => {
      if (ev.target.id === 'select-estado') {
        actualizarTotales();
      }
    });

    // Los paneles se inyectan por HTMX despues de init(): los tipos de comprobante y las
    // lineas del asiento (con sus valores tributarios) se cargan en cada apertura.
    // loadInitialMovimientos limpia el tbody antes, es idempotente.
    d.addEventListener('show.bs.offcanvas', (ev) => {
      const id = ev.target?.id;
      if (id === 'offcanvas-asiento-crear' || id === 'offcanvas-asiento-editar') loadTiposComprobante();
      if (id === 'offcanvas-asiento-editar') loadInitialMovimientos();
    });
  }

  /**
   * Carga los movimientos iniciales desde el bloque de datos JSON (si existe)
   */
  async function loadInitialMovimientos() {
    const dataEl = d.getElementById('movimientos-data');
    if (!dataEl) return;

    try {
      await loadCuentas();
      const movimientos = JSON.parse(dataEl.textContent);
      if (Array.isArray(movimientos) && movimientos.length > 0) {
        console.log(MOD, `Cargando ${movimientos.length} movimientos existentes...`);
        
        // Limpiar movimientos actuales (si los hay)
        const tbody = d.querySelector('#tbody-movimientos');
        if (tbody) tbody.innerHTML = '';
        
        for (const mov of movimientos) {
          const row = await agregarMovimiento();
          if (row) {
            // Poblar campos
            const selectCuenta = row.querySelector('.select-cuenta');
            const searchCuenta = row.querySelector('.input-puc-search');
            const hiddenCuenta = row.querySelector('.input-cuenta-id');
            if (selectCuenta) {
              if (mov.cuenta) {
                selectCuenta.value = mov.cuenta;
              } else if (mov.cuenta_codigo && cuentasCache) {
                // v3.5: Resolver cuenta por código si el ID es nulo (soporte para ingesta directa)
                const cuentaEncontrada = cuentasCache.find(c => c.codigo === mov.cuenta_codigo);
                if (cuentaEncontrada) {
                  selectCuenta.value = cuentaEncontrada.id;
                }
              }
            }
            if (searchCuenta && hiddenCuenta) {
              const cuentaId = mov.cuenta || null;
              const cuentaCodigo = mov.cuenta_codigo || '';
              const cuentaEncontrada = cuentasCache && cuentaCodigo
                ? cuentasCache.find(c => c.codigo === cuentaCodigo)
                : (cuentasCache || []).find(c => String(c.id) === String(cuentaId));
              if (cuentaEncontrada) {
                hiddenCuenta.value = cuentaEncontrada.id;
                searchCuenta.value = `${cuentaEncontrada.codigo} - ${cuentaEncontrada.nombre}`;
              } else if (cuentaCodigo) {
                searchCuenta.value = cuentaCodigo;
              }
            }
            
            const inputDesc = row.querySelector('.input-descripcion-mov');
            if (inputDesc) inputDesc.value = mov.descripcion || '';
            
            const inputDebe = row.querySelector('.input-debe');
            if (inputDebe) inputDebe.value = parseFloat(mov.debe || 0).toFixed(2);
            
            const inputHaber = row.querySelector('.input-haber');
            if (inputHaber) inputHaber.value = parseFloat(mov.haber || 0).toFixed(2);

            const inputNit = row.querySelector('.input-tercero-nit');
            if (inputNit) inputNit.value = mov.tercero_nit || '';

            const inputRazon = row.querySelector('.input-tercero-razon-social');
            if (inputRazon) inputRazon.value = mov.tercero_razon_social || '';

            // Round-trip de los valores tributarios reales del movimiento: se cargan en
            // inputs ocultos y se reenvian al guardar, para que editar un asiento del Pull
            // NO resetee base/IVA/retenciones a 0 (el editor no los edita, solo los preserva).
            setImpuestosOcultos(row, mov);
          }
        }
        actualizarTotales();
      }
    } catch (err) {
      console.error(MOD, 'Error cargando movimientos iniciales:', err);
    }
  }

  function init() {
    // Guard: attachEditorListeners() registra listeners delegados en `document`
    // (no en un form de vida corta) — sin este guard, cada recarga HTMX del
    // modulo "asiento" via HTMX vuelve a ejecutar este script y duplica los
    // listeners globales, disparando handleSave() N veces por click (FE-A1/A2).
    if (d.body.dataset.asientoEditorInitialized) return;
    d.body.dataset.asientoEditorInitialized = 'true';

    attachEditorListeners();
    loadInitialMovimientos();
  }

  async function loadTiposComprobante() {
    const select = d.querySelector('#select-tipo-comprobante');
    if (!select || select.dataset.loaded === 'true' || !w.TipoComprobanteAPI) return;

    const current = select.dataset.current || select.value || '';
    try {
      const res = await w.TipoComprobanteAPI.list({ activa: true });
      const items = Array.isArray(res) ? res : (res.results || []);
      select.innerHTML = '<option value="">Seleccione tipo...</option>';
      items.forEach(tipo => {
        const option = d.createElement('option');
        option.value = tipo.id;
        option.textContent = `${tipo.codigo} - ${tipo.nombre}`;
        option.selected = String(tipo.id) === String(current);
        select.appendChild(option);
      });
      // El tipo guardado puede estar inactivo: se conserva
      if (current && !items.some(tipo => String(tipo.id) === String(current))) {
        select.add(new Option('Tipo actual (inactivo)', current, true, true));
      }
      select.dataset.loaded = 'true';
    } catch (err) {
      console.warn(MOD, 'No se pudieron cargar tipos de comprobante:', err);
    }
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  w.AsientoEditor = Object.freeze({
    save: handleSave,
    delete: handleDelete,
    aprobar: handleAprobar,
    agregarMovimiento: agregarMovimiento,
    actualizarTotales: actualizarTotales
  });

})(window, document);
