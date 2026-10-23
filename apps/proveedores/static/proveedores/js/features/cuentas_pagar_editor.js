/**
 * cuentas_pagar_editor.js - Submodulo Cuentas por Pagar Editor v3.16.1
 * Feature-Sliced Design: Responsable del Ciclo de Vida del Formulario y Abonos de Cuentas por Pagar.
 */
(function (w, d) {
  'use strict';

  const MOD = '[proveedores:cuentas-pagar:editor]';
  const API_URL = '/api/v1/proveedores/cuentas-pagar/';
  const CONTAINER_ID = '#offcanvas-container-cuentas-pagar';
  let listEventsBound = false;

  /**
   * Abre offcanvas de gestion de Cuentas por Pagar.
   * modo='ver' fuerza el panel de solo lectura (boton "Ver"); sin modo,
   * el panel decide segun estado_pago si muestra el formulario de abono
   * (boton "Abonar").
   */
  async function openOffcanvas(uuid, modo) {
    let container = d.querySelector(CONTAINER_ID);
    if (!container) {
      container = d.createElement('div');
      container.id = CONTAINER_ID.substring(1);
      d.body.appendChild(container);
    }

    const qs = modo ? `&modo=${encodeURIComponent(modo)}` : '';
    const url = `${API_URL}render-offcanvas/?uuid=${uuid}${qs}`;
    console.log(`${MOD} Cargando panel de Cuentas por Pagar desde: ${url}`);
    return htmx.ajax('GET', url, { target: CONTAINER_ID, swap: 'innerHTML' });
  }

  /**
   * Elimina una Cuenta por Pagar (solo aplica a obligaciones manuales sin
   * Factura asociada y sin pagos registrados -- backend rechaza el resto,
   * ver CuentasPagarBusinessService.eliminar_cuenta_pagar).
   */
  async function eliminarCuentaPagar(uuid) {
    if (!uuid) return;
    if (!(await w.UIManager?.confirm('¿Eliminar esta obligación de Cuentas por Pagar? Esta acción no se puede deshacer.'))) return;

    try {
      const response = await fetch(`${API_URL}${uuid}/`, {
        method: 'DELETE',
        headers: {
          'X-CSRFToken': w.Sintel?.CSRFToken || d.querySelector('[name=csrfmiddlewaretoken]')?.value || ''
        }
      });

      if (response.status === 204) {
        if (w.UIManager?.notifySuccess) {
          w.UIManager.notifySuccess('Cuenta por pagar eliminada correctamente.');
        }
        if (w.Sintel.Proveedores.CuentasPagarList?.refresh) {
          w.Sintel.Proveedores.CuentasPagarList.refresh();
        }
        return;
      }

      const data = await response.json().catch(() => ({}));
      const mensaje = data.error || 'No se pudo eliminar la cuenta por pagar.';
      if (w.UIManager?.notifyError) {
        w.UIManager.notifyError(mensaje);
      } else {
        alert(mensaje);
      }
    } catch (err) {
      console.error(`${MOD} Error de red:`, err);
      if (w.UIManager?.notifyError) {
        w.UIManager.notifyError('Error de conexion de red.');
      }
    }
  }

  /**
   * Guarda un abono por API
   */
  async function registrarAbono(uuid, monto, observaciones, btn) {
    if (!uuid) return;
    if (btn) btn.disabled = true;

    const url = `${API_URL}${uuid}/registrar-abono/`;
    try {
      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': w.Sintel?.CSRFToken || d.querySelector('[name=csrfmiddlewaretoken]')?.value || ''
        },
        body: JSON.stringify({
          monto: parseFloat(monto) || 0,
          observaciones: observaciones || ''
        })
      });

      const data = await response.json();
      if (response.ok) {
        if (w.UIManager?.notifySuccess) {
          w.UIManager.notifySuccess("Abono registrado correctamente.");
        } else {
          alert("Abono registrado correctamente.");
        }

        // Refrescar tabla de Cuentas por Pagar
        if (w.Sintel.Proveedores.CuentasPagarList?.refresh) {
          w.Sintel.Proveedores.CuentasPagarList.refresh();
        }

        // Cerrar offcanvas
        const offcanvasEl = d.querySelector(`${CONTAINER_ID} .offcanvas`);
        if (offcanvasEl) {
          if (w.UIManager?.handleOffcanvas) {
            w.UIManager.handleOffcanvas(offcanvasEl, 'hide');
          } else {
            bootstrap.Offcanvas.getInstance(offcanvasEl)?.hide();
          }
        }
      } else {
        if (btn) btn.disabled = false;
        if (w.UIManager?.notifyError) {
          w.UIManager.notifyError(data.error || "Error al registrar abono.");
        } else {
          alert(data.error || "Error al registrar abono.");
        }
      }
    } catch (err) {
      if (btn) btn.disabled = false;
      console.error(`${MOD} Error de red:`, err);
      if (w.UIManager?.notifyError) {
        w.UIManager.notifyError("Error de conexion de red.");
      }
    }
  }

  /**
   * Eventos globales
   */
  function initListEvents() {
    // Guard: `listEventsBound` es una variable de modulo, se resetea cada vez
    // que este script se re-ejecuta (recarga HTMX del modulo "proveedores"),
    // asi que por si sola no evita duplicar el listener en `document` entre
    // recargas — se ancla tambien a `document.body` (FE-A1/A2).
    if (listEventsBound || d.body.dataset.cuentasPagarEditorInitialized) return;
    d.body.dataset.cuentasPagarEditorInitialized = 'true';

    d.addEventListener('click', function (e) {
      // Evento click para abrir Offcanvas (Abonar)
      const btnAbono = e.target.closest('.btn-abono-cuentas-pagar');
      if (btnAbono) {
        e.stopPropagation();
        const uuid = btnAbono.getAttribute('data-uuid');
        if (uuid) openOffcanvas(uuid);
      }

      // Evento click para abrir Offcanvas (Ver, solo lectura)
      const btnVer = e.target.closest('.btn-ver-cuentas-pagar');
      if (btnVer) {
        e.stopPropagation();
        const uuid = btnVer.getAttribute('data-uuid');
        if (uuid) openOffcanvas(uuid, 'ver');
      }

      // Evento click para eliminar
      const btnEliminar = e.target.closest('.btn-eliminar-cuentas-pagar');
      if (btnEliminar) {
        e.stopPropagation();
        const uuid = btnEliminar.getAttribute('data-uuid');
        if (uuid) eliminarCuentaPagar(uuid);
      }

      // "Pagar todo": rellena el monto con el saldo pendiente
      const btnPagarTodo = e.target.closest('#btn-pagar-todo-cxp');
      if (btnPagarTodo) {
        const input = d.querySelector('#monto_abono_cuentas_pagar');
        if (input) {
          input.value = btnPagarTodo.dataset.saldo || '';
          input.dispatchEvent(new Event('input', { bubbles: true }));
          input.focus();
        }
      }

      // Evento click para guardar Abono
      const btnGuardarAbono = e.target.closest('#btn-guardar-abono-cuentas-pagar');
      if (btnGuardarAbono) {
        e.preventDefault();
        if (btnGuardarAbono.disabled) return;
        const form = d.querySelector('#form-abono-cuentas-pagar');
        if (!form) return;

        const uuid = form.dataset.cxpUuid;
        const inputMonto = form.querySelector('#monto_abono_cuentas_pagar');
        const inputObservaciones = form.querySelector('#observaciones_abono_cuentas_pagar');

        if (inputMonto && uuid) {
          if (!form.reportValidity()) return;
          registrarAbono(uuid, inputMonto.value, inputObservaciones ? inputObservaciones.value : '', btnGuardarAbono);
        }
      }
    });

    // El panel llega por HTMX (openOffcanvas) y nada lo mostraba: el boton "Abonar" cargaba el HTML
    // pero no abria nada. Al terminar el swap se muestra, igual que hace el Directorio con su contenedor.
    d.body.addEventListener('htmx:afterSettle', function (ev) {
      const target = ev.detail && ev.detail.target;
      if (!target || ('#' + target.id) !== CONTAINER_ID) return;
      const offcanvasEl = target.querySelector('.offcanvas');
      if (!offcanvasEl) return;
      if (w.UIManager?.handleOffcanvas) {
        w.UIManager.handleOffcanvas(offcanvasEl, 'show');
      } else {
        w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
      }
    });

    listEventsBound = true;
  }

  // Exportar al Namespace
  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  w.Sintel.Proveedores.CuentasPagarEditor = {
    openOffcanvas: openOffcanvas,
    registrarAbono: registrarAbono,
    eliminarCuentaPagar: eliminarCuentaPagar
  };

  // Delegar eventos al cargar
  initListEvents();

})(window, document);
