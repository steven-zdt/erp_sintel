/**
 * periodo_editor.js - Feature Editor para PeriodoContable v2.60
 * ⚠️ Feature-Sliced Design: Encargado exclusivamente del ciclo de vida del Offcanvas (abrir, recolectar FormData, guardar)
 * ⚠️ Error Boundary: Todo el manejo de errores (400, 422, 500) DEBE delegarse al UIManager y error_injector.js
 * ⚠️ PROHIBIDO: Uso de alert() o manejo manual de errores
 * 
 * Dependencias globales requeridas:
 * - PeriodoAPI (definido en periodo.api.js)
 * - UIManager (definido en ui-manager.js)
 * - PeriodoList (definido en periodo_list.js) - Para refrescar tabla después de guardar
 */
(function (w, d) {
  'use strict';

  const MOD = '[periodo.editor]';
  const OFFCANVAS_CONTAINER_ID = '#offcanvas-container-periodo';

  /**
   * Recolecta los datos del formulario y los convierte a objeto JSON
   * @param {string} formId - ID del formulario
   * @returns {Object} Datos del formulario
   */
  function collectFormData(formId) {
    const form = d.querySelector(formId);
    if (!form) {
      console.error(MOD, 'Formulario no encontrado:', formId);
      return null;
    }

    const formData = new FormData(form);
    const data = {};
    
    for (const [key, value] of formData.entries()) {
      if (key === 'id') continue; // Ignorar ID en creación
      data[key] = value || null;
    }

    return data;
  }

  /**
   * Cierra el offcanvas activo
   * @param {string} offcanvasId - ID del offcanvas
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

  /** Maneja el guardado de un periodo (crear o actualizar) */
  async function handleSave(mode, btn) {
    const formId = mode === 'create' ? '#form-periodo-contable-crear' : '#form-periodo-contable-editar';
    const offcanvasId = mode === 'create' ? '#offcanvas-periodo-contable-crear' : '#offcanvas-periodo-contable-editar';

    if (!w.PeriodoAPI) {
      console.error(MOD, 'PeriodoAPI no está disponible');
      return;
    }

    const data = collectFormData(formId);
    if (!data) return;

    if (btn) btn.disabled = true;
    try {
      let result;
      if (mode === 'create') {
        result = await w.PeriodoAPI.create(data);
      } else {
        const id = d.querySelector(`${formId} [name="uuid"]`)?.value;
        if (!id) {
          console.error(MOD, 'ID de periodo no encontrado para actualización');
          return;
        }
        result = await w.PeriodoAPI.update(id, data); // el hidden name="uuid" del propio formulario
      }

      // Éxito: Recargar tabla y cerrar offcanvas
      if (w.PeriodoList && typeof w.PeriodoList.reload === 'function') {
        w.PeriodoList.reload();
      }

      closeOffcanvas(offcanvasId);

      // Mostrar feedback de éxito
      if (w.SintelFeedback) {
        w.SintelFeedback.success(mode === 'create' ? 'Periodo creado correctamente' : 'Periodo actualizado correctamente');
      }
    } catch (error) {
      console.error(MOD, 'Error guardando periodo:', error);
      w.SintelFeedback?.error(textoDeError(error));
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /** Texto de un error de la API, para mostrarlo tal cual */
  function textoDeError(error) {
    const datos = error.data || {};
    // Un 422 trae un texto por campo; un 409 o un 400, `message` o `detail`
    const porCampo = Object.entries(datos)
      .filter(([campo]) => campo !== 'bloqueos' && campo !== 'error')
      .flatMap(([, valor]) => [].concat(valor))
      .filter((valor) => typeof valor === 'string')
      .join(' ');
    const detalle = datos.detail || datos.message || porCampo || error.message || 'No se pudo completar la operación.';
    const bloqueos = (datos.bloqueos || []).map((b) => b.detalle).filter(Boolean);
    return [].concat(detalle, bloqueos).join(' ');
  }

  /** Pide un texto en un diálogo. Devuelve null si el usuario cancela o cierra el diálogo. */
  async function pedirTexto(opciones) {
    const respuesta = await w.Swal.fire(Object.assign({
      input: 'textarea',
      showCancelButton: true,
      cancelButtonText: 'Cancelar',
      reverseButtons: true,
    }, opciones));
    return respuesta.isConfirmed ? String(respuesta.value || '').trim() : null;
  }

  /**
   * Cierra el periodo. Si lo único que lo impide es la conciliación bancaria, ofrece cerrar con una excepción
   * justificada. Devuelve false si el usuario desiste.
   */
  async function cerrarConExcepcion(id, data) {
    try {
      await w.PeriodoAPI.cerrar(id, data);
      return true;
    } catch (error) {
      const bloqueos = (error.data && error.data.bloqueos) || [];
      const soloBanco = bloqueos.length && bloqueos.every((b) => String(b.tipo) === 'conciliacion_bancaria');
      if (!soloBanco) throw error;
      const motivo = await pedirTexto({
        title: 'Los bancos no cuadran',
        text: bloqueos.map((b) => b.detalle).join(' '),
        icon: 'warning',
        inputLabel: 'Motivo para cerrar de todas formas (mínimo 10 caracteres)',
        confirmButtonText: 'Cerrar con excepción',
        inputValidator: (v) => (String(v || '').trim().length < 10 ? 'Explique el motivo (mínimo 10 caracteres).' : undefined),
      });
      if (motivo === null) return false;
      await w.PeriodoAPI.cerrar(id, Object.assign({}, data, { excepcion_conciliacion: motivo }));
      return true;
    }
  }

  /** Muestra el error dentro del panel y vuelve a habilitar el botón */
  function mostrarEnPanel(selector, boton, error) {
    const aviso = d.querySelector(selector);
    boton.disabled = false;
    if (!aviso) return;
    aviso.textContent = textoDeError(error);
    aviso.classList.remove('d-none');
  }

  async function handleReabrir(boton) {
    const motivo = d.querySelector('#ctb-reabrir-motivo')?.value || '';
    boton.disabled = true;
    try {
      await w.PeriodoAPI.reabrir(boton.dataset.uuid, motivo);
      closeOffcanvas('#offcanvas-periodo-contable-detalle');
      w.PeriodoList?.reload();
      w.SintelFeedback?.success('Periodo reabierto');
    } catch (error) {
      console.error(MOD, 'Error reabriendo periodo:', error);
      mostrarEnPanel('#ctb-reabrir-error', boton, error);
    }
  }

  /** Aprueba o anula la aprobación del informe del periodo */
  async function handleAprobacion(boton, accion, aviso, mensaje) {
    boton.disabled = true;
    try {
      await accion(boton.dataset.uuid);
      closeOffcanvas('#offcanvas-periodo-contable-detalle');
      w.PeriodoList?.reload();
      w.SintelFeedback?.success(mensaje);
    } catch (error) {
      console.error(MOD, mensaje, error);
      mostrarEnPanel(aviso, boton, error);
    }
  }

  const valorDe = (selector) => d.querySelector(selector)?.value || '';

  function aprobar(uuid) {
    return w.PeriodoAPI.aprobarInforme(uuid, {
      preparado_por: valorDe('#ctb-aprobar-preparado'),
      certificado_por: valorDe('#ctb-aprobar-certifica'),
      tarjeta_profesional: valorDe('#ctb-aprobar-tarjeta'),
      observaciones: valorDe('#ctb-aprobar-observaciones'),
    });
  }

  const anular = (uuid) => w.PeriodoAPI.anularInforme(uuid, valorDe('#ctb-anular-motivo'));

  async function handleCierreAnual(boton) {
    const data = {
      anio: boton.dataset.anio,
      excepcion_conciliacion: d.querySelector('#ctb-anual-excepcion')?.value || '',
    };
    boton.disabled = true;
    try {
      const asiento = await w.PeriodoAPI.cierreAnual(data);
      closeOffcanvas('#offcanvas-periodo-cierre-anual');
      w.PeriodoList?.reload();
      w.SintelFeedback?.success(`Cierre anual generado: ${asiento.numero}`);
    } catch (error) {
      console.error(MOD, 'Error en el cierre anual:', error);
      mostrarEnPanel('#ctb-anual-error', boton, error);
    }
  }

  /** Maneja el cierre de un periodo */
  async function handleCerrar(id) {
    if (!id) {
      console.error(MOD, 'ID de periodo requerido');
      return;
    }

    if (!w.PeriodoAPI) {
      console.error(MOD, 'PeriodoAPI no está disponible');
      return;
    }

    const observaciones = await pedirTexto({
      title: 'Cerrar período',
      text: 'Un período cerrado no admite asientos nuevos hasta que se reabra indicando el motivo.',
      inputLabel: 'Observaciones del cierre (opcional)',
      confirmButtonText: 'Cerrar período',
    });
    if (observaciones === null) return;
    const data = observaciones ? { observaciones: observaciones } : {};

    try {
      if (!(await cerrarConExcepcion(id, data))) return;

      // Éxito: Recargar tabla
      if (w.PeriodoList && typeof w.PeriodoList.reload === 'function') {
        w.PeriodoList.reload();
      }

      // Mostrar feedback de éxito
      if (w.SintelFeedback) {
        w.SintelFeedback.success('Periodo cerrado correctamente');
      }
    } catch (error) {
      console.error(MOD, 'Error cerrando periodo:', error);
      w.SintelFeedback?.error(textoDeError(error)); // dice qué impide cerrar
    }
  }

  /** Maneja la eliminación de un periodo */
  async function handleDelete(id) {
    if (!id) {
      console.error(MOD, 'ID de periodo requerido');
      return;
    }

    if (!w.PeriodoAPI) {
      console.error(MOD, 'PeriodoAPI no está disponible');
      return;
    }

    try {
      await w.PeriodoAPI.delete(id);

      // Éxito: Recargar tabla
      if (w.PeriodoList && typeof w.PeriodoList.reload === 'function') {
        w.PeriodoList.reload();
      }

      // Mostrar feedback de éxito
      if (w.SintelFeedback) {
        w.SintelFeedback.success('Periodo eliminado correctamente');
      }
    } catch (error) {
      // ⚠️ Error Boundary: Delegar manejo de errores a UIManager
      console.error(MOD, 'Error eliminando periodo:', error);
      w.SintelFeedback?.error(textoDeError(error));
    }
  }

  /**
   * Event delegation para botones de guardado
   */
  function attachEditorListeners() {
    // Guardar crear
    d.addEventListener('click', (ev) => {
      const btn = ev.target.closest('#btn-guardar-periodo-contable-crear');
      if (btn) {
        ev.preventDefault();
        if (btn.disabled) return;
        handleSave('create', btn);
      }
    });

    // Guardar editar
    d.addEventListener('click', (ev) => {
      const btn = ev.target.closest('#btn-guardar-periodo-contable-editar');
      if (btn) {
        ev.preventDefault();
        if (btn.disabled) return;
        handleSave('update', btn);
      }
    });
  }

  /**
   * Inicialización
   */
  function init() {
    // Guard: attachEditorListeners() registra listeners delegados en `document`
    // — sin este guard, cada recarga HTMX del modulo "periodo" vuelve a ejecutar
    // este script y duplica los listeners globales (FE-A1/A2).
    if (d.body.dataset.periodoEditorInitialized) return;
    d.body.dataset.periodoEditorInitialized = 'true';

    attachEditorListeners();
    d.addEventListener('click', (ev) => {
      const reabrir = ev.target.closest('#ctb-reabrir-confirmar');
      if (reabrir && !reabrir.disabled) handleReabrir(reabrir);
      const si = ev.target.closest('#ctb-aprobar-confirmar');
      if (si && !si.disabled) handleAprobacion(si, aprobar, '#ctb-aprobar-error', 'Informe aprobado');
      const no = ev.target.closest('#ctb-anular-confirmar');
      if (no && !no.disabled) handleAprobacion(no, anular, '#ctb-anular-error', 'Aprobación anulada');
      const anual = ev.target.closest('#ctb-anual-confirmar');
      if (anual && !anual.disabled) handleCierreAnual(anual);
    });
  }

  // Inicializar cuando el DOM esté listo
  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  // Exportar API pública
  if (typeof w !== 'undefined') {
    w.PeriodoEditor = Object.freeze({
      save: handleSave,
      delete: handleDelete,
      cerrar: handleCerrar,
      closeOffcanvas: closeOffcanvas
    });
  }
})(window, document);
