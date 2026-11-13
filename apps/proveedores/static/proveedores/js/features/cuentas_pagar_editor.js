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
  async function registrarAbono(uuid, monto, observaciones, btn, extra) {
    if (!uuid) return;
    if (btn) btn.disabled = true;

    // Pago con detalle (medio, referencia, fecha): una aplicacion a esta factura (mismo servicio
    // que el pago de varias facturas). El abono simple `registrar-abono/` sigue para otros clientes.
    // Con un comprobante del correo elegido (Entrega 4) se confirma ese soporte: el servidor lo valida, registra
    // el pago con origen CORREO y congela la evidencia.
    const soporte = extra && extra.soporte_uuid;
    const url = soporte ? `${API_URL}confirmar-soporte/` : `${API_URL}registrar-pago/`;
    const cuerpo = {
      aplicaciones: [{ cuenta_pagar_uuid: uuid, valor: (parseFloat(monto) || 0).toFixed(2) }],
      observaciones: observaciones || ''
    };
    if (soporte) cuerpo.soporte_uuid = soporte;
    if (extra && extra.medio) cuerpo.medio = extra.medio;
    if (extra && extra.referencia) cuerpo.referencia = extra.referencia;
    if (extra && extra.fecha) cuerpo.fecha = extra.fecha;
    try {
      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': w.Sintel?.CSRFToken || d.querySelector('[name=csrfmiddlewaretoken]')?.value || ''
        },
        body: JSON.stringify(cuerpo)
      });

      const data = await response.json();
      if (response.ok) {
        // D-P2: un OPERADOR no aplica el pago, lo pide (202) y un ADMIN lo aprueba en el Centro de Aprobaciones.
        const texto = response.status === 202
          ? "Pago enviado a aprobación: no baja el saldo hasta que un ADMIN lo apruebe en el Centro de Aprobaciones."
          : "Abono registrado correctamente.";
        if (w.UIManager?.notifySuccess) {
          w.UIManager.notifySuccess(texto);
        } else {
          alert(texto);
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
          w.UIManager.notifyError(mensajeError(data, "Error al registrar abono."));
        } else {
          alert(mensajeError(data, "Error al registrar abono."));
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
   * D-P4: evidencia segun el medio. Transferencia, PSE, consignacion y cheque exigen la referencia; efectivo y otro
   * exigen explicar el pago en observaciones. El servidor vuelve a validarlo.
   */
  d.addEventListener('change', (e) => {
    const medio = e.target.closest('#medio_abono_cuentas_pagar');
    if (!medio) return;
    const form = medio.closest('form');
    const referencia = form?.querySelector('#referencia_abono_cuentas_pagar');
    const observaciones = form?.querySelector('#observaciones_abono_cuentas_pagar');
    const pideReferencia = ['TRANSFERENCIA', 'PSE', 'CONSIGNACION', 'CHEQUE'].includes(medio.value);
    const pideObservacion = ['EFECTIVO', 'OTRO'].includes(medio.value);
    if (referencia) {
      referencia.required = pideReferencia;
      referencia.placeholder = medio.value === 'CHEQUE' ? 'Nº de cheque' : 'Nº de transacción';
    }
    if (observaciones) observaciones.required = pideObservacion;
    d.querySelector('#cxp-referencia-oblig')?.classList.toggle('d-none', !pideReferencia);
  });

  /** Aplana el cuerpo de error de la API (detail / error / errores por campo) en un texto. */
  function mensajeError(data, respaldo) {
    if (!data) return respaldo;
    if (typeof data === 'string') return data;
    if (data.error) return mensajeError(data.error, respaldo);
    if (data.detail) return mensajeError(data.detail, respaldo);
    const partes = [];
    Object.keys(data).forEach(function (k) {
      const v = data[k];
      partes.push(Array.isArray(v) ? v.join(' ') : String(v));
    });
    return partes.join(' ') || respaldo;
  }

  const fmtCOP = function (v) {
    return '$' + Math.round(Number(v) || 0).toLocaleString('es-CO');
  };

  /** Pinta el historial de pagos de la factura (textContent: nunca innerHTML con datos del servidor). */
  async function cargarHistorialPagos() {
    const cont = d.querySelector('#historial-pagos-cuentas-pagar');
    if (!cont) return;
    try {
      const r = await fetch(`${API_URL}${cont.dataset.cxpUuid}/historial-pagos/`, {
        headers: { Accept: 'application/json' }
      });
      const filas = await r.json();
      cont.textContent = '';
      if (!r.ok || !Array.isArray(filas) || !filas.length) {
        const vacio = d.createElement('span');
        vacio.className = 'text-muted';
        vacio.textContent = 'Aún no hay pagos registrados.';
        cont.appendChild(vacio);
        return;
      }
      const esAdmin = cont.dataset.rol === 'ADMIN';
      filas.forEach(function (p) {
        const fila = d.createElement('div');
        fila.className = 'd-flex justify-content-between align-items-start border-bottom py-2 gap-2';
        const info = d.createElement('div');
        const esReverso = Number(p.monto) < 0;
        const linea1 = d.createElement('div');
        linea1.className = esReverso ? 'text-danger fw-semibold' : 'fw-semibold';
        linea1.textContent = `${p.fecha} · ${fmtCOP(p.monto)}${esReverso ? ' (reverso)' : ''}${p.estado === 'REVERSADO' ? ' · reversado' : ''}`;
        const linea2 = d.createElement('div');
        linea2.className = 'text-muted';
        const medio = [p.medio, p.referencia].filter(Boolean).join(' ');
        linea2.textContent = [medio, p.registrado_por_nombre, p.motivo_reverso].filter(Boolean).join(' · ') || '—';
        info.appendChild(linea1);
        info.appendChild(linea2);
        if (p.historico_sin_respaldo && p.estado === 'CONFIRMADO') {
          const marca = d.createElement('div');
          marca.className = 'text-warning-emphasis';
          marca.textContent = 'Sin respaldo bancario: falta vincularlo con su débito del extracto.';
          info.appendChild(marca);
        }
        if (p.soporte_pdf) {
          const enlace = d.createElement('a');
          enlace.href = p.soporte_pdf;
          enlace.target = '_blank';
          enlace.rel = 'noopener';
          enlace.className = 'd-inline-block';
          enlace.textContent = 'Ver soporte del correo (PDF)';
          info.appendChild(enlace);
        }
        fila.appendChild(info);
        if (esAdmin && !esReverso && p.estado === 'CONFIRMADO' && p.origen !== 'BANCOS') {
          const b = d.createElement('button');
          b.type = 'button';
          b.className = 'btn btn-sm btn-outline-danger btn-reversar-pago-cxp flex-shrink-0';
          b.dataset.pagoUuid = p.uuid;
          b.textContent = 'Reversar';
          fila.appendChild(b);
        }
        cont.appendChild(fila);
      });
    } catch (err) {
      console.error(`${MOD} Error cargando historial:`, err);
      cont.textContent = 'No se pudo cargar el historial.';
    }
  }

  async function reversarPago(pagoUuid) {
    const motivo = (w.prompt('Motivo del reverso (obligatorio):') || '').trim();
    if (!motivo) return;
    try {
      const r = await fetch(`${API_URL}reversar-pago/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
        body: JSON.stringify({ pago_uuid: pagoUuid, motivo: motivo })
      });
      const data = await r.json().catch(function () { return {}; });
      if (r.ok) {
        w.UIManager?.notifySuccess?.('Pago reversado: la factura volvió a quedar con saldo.');
        w.Sintel.Proveedores.CuentasPagarList?.refresh?.();
        const el = d.querySelector(`${CONTAINER_ID} .offcanvas`);
        if (el) {
          w.UIManager?.handleOffcanvas ? w.UIManager.handleOffcanvas(el, 'hide') : bootstrap.Offcanvas.getInstance(el)?.hide();
        }
      } else {
        w.UIManager?.notifyError?.(mensajeError(data, 'No se pudo reversar el pago.'));
      }
    } catch (err) {
      console.error(`${MOD} Error de red:`, err);
      w.UIManager?.notifyError?.('Error de conexion de red.');
    }
  }

  function csrf() {
    return w.Sintel?.CSRFToken || d.querySelector('[name=csrfmiddlewaretoken]')?.value ||
      d.querySelector('meta[name="csrf-token"]')?.content || '';
  }

  async function llamarPagoLote(cuerpo) {
    const response = await fetch(`${API_URL}pagar-lote/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
      body: JSON.stringify(cuerpo)
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || data.detail || 'No se pudo registrar el pago.');
    return data;
  }

  function cop(v) {
    return '$ ' + Math.round(parseFloat(v) || 0).toLocaleString('es-CO');
  }

  /**
   * Pago rapido: simula, muestra cuantas facturas y cuanto suman y, al confirmar, las salda.
   * `uuids` = una factura; sin `uuids` = todas las pendientes.
   */
  async function pagoRapido(uuids) {
    const modalEl = d.getElementById('modal-pagar-cxp');
    if (!modalEl) return;
    const cuerpo = uuids ? { uuids: uuids } : {};
    let sim;
    try {
      sim = await llamarPagoLote(Object.assign({ modo: 'simular' }, cuerpo));
    } catch (err) {
      w.UIManager?.notifyError?.(err.message);
      return;
    }
    if (!sim.cantidad) {
      w.UIManager?.notifySuccess?.('No hay nada pendiente por pagar.');
      return;
    }
    modalEl.querySelector('#modal-pagar-cxp-resumen').textContent =
      sim.cantidad === 1
        ? `Vas a marcar 1 factura como pagada por ${cop(sim.total)}.`
        : `Vas a marcar ${sim.cantidad} facturas como pagadas por ${cop(sim.total)} en total.`;
    const lista = modalEl.querySelector('#modal-pagar-cxp-muestra');
    lista.textContent = '';
    sim.muestra.forEach(function (m) {
      const li = d.createElement('li');
      li.textContent = `${m.numero_factura} · ${m.proveedor} · ${cop(m.saldo)}`;
      lista.appendChild(li);
    });
    if (sim.cantidad > sim.muestra.length) {
      const li = d.createElement('li');
      li.textContent = `… y ${sim.cantidad - sim.muestra.length} más`;
      lista.appendChild(li);
    }
    modalEl.querySelector('#modal-pagar-cxp-nota').value = '';
    modalEl.querySelector('#modal-pagar-cxp-fecha').value = new Date().toLocaleDateString('en-CA');
    modalEl.querySelector('#modal-pagar-cxp-contabilizar').checked = true;
    const btn = modalEl.querySelector('#modal-pagar-cxp-confirmar');
    btn.disabled = false;
    btn.onclick = async function () {
      btn.disabled = true;
      try {
        const r = await llamarPagoLote(Object.assign({
          modo: 'aplicar',
          observaciones: modalEl.querySelector('#modal-pagar-cxp-nota').value,
          fecha: modalEl.querySelector('#modal-pagar-cxp-fecha').value || undefined,
          contabilizar: modalEl.querySelector('#modal-pagar-cxp-contabilizar').checked
        }, cuerpo));
        bootstrap.Modal.getOrCreateInstance(modalEl).hide();
        if (r.errores.length) {
          w.UIManager?.notifyError?.(`Se pagaron ${r.pagadas}; ${r.errores.length} no se pudieron pagar.`);
        } else {
          w.UIManager?.notifySuccess?.(`Listo: ${r.pagadas} ${r.pagadas === 1 ? 'factura pagada' : 'facturas pagadas'}.`);
        }
        w.Sintel.Proveedores.CuentasPagarList?.refresh?.();
      } catch (err) {
        btn.disabled = false;
        w.UIManager?.notifyError?.(err.message);
      }
    };
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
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

      const btnPagarTotal = e.target.closest('.btn-pagar-total-cxp');
      if (btnPagarTotal) {
        e.stopPropagation();
        pagoRapido([btnPagarTotal.getAttribute('data-uuid')]);
      }

      if (e.target.closest('#btn-pagar-lote-cxp')) pagoRapido(null);

      // Evento click para abrir Offcanvas (Ver, solo lectura)
      const btnVer = e.target.closest('.btn-ver-cuentas-pagar');
      if (btnVer) {
        e.stopPropagation();
        const uuid = btnVer.getAttribute('data-uuid');
        if (uuid) openOffcanvas(uuid, 'ver');
      }

      // Registrar un pago (ADMIN/OPERADOR): abre el panel con el formulario de pago
      const btnPagar = e.target.closest('.btn-pagar-cuentas-pagar');
      if (btnPagar) {
        e.stopPropagation();
        const uuid = btnPagar.getAttribute('data-uuid');
        if (uuid) openOffcanvas(uuid);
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
          const inputFecha = form.querySelector('#fecha_abono_cuentas_pagar');
          const soporteUuid = form.querySelector('#soporte_correo_cuentas_pagar')?.value || '';
          // Con comprobante, la fecha solo se envia si la persona la cambio: si no, el servidor usa la del
          // comprobante (o la de recepcion del correo) y deja constancia de su origen.
          const fechaPropuesta = inputFecha?.dataset.propuesta;
          const enviarFecha = !soporteUuid || (inputFecha && inputFecha.value !== fechaPropuesta);
          registrarAbono(uuid, inputMonto.value, inputObservaciones ? inputObservaciones.value : '', btnGuardarAbono, {
            medio: form.querySelector('#medio_abono_cuentas_pagar')?.value || '',
            referencia: form.querySelector('#referencia_abono_cuentas_pagar')?.value || '',
            fecha: enviarFecha ? (inputFecha?.value || '') : '',
            soporte_uuid: soporteUuid
          });
        }
      }

      // Reversar un pago del historial (solo ADMIN; el servidor lo vuelve a exigir)
      const btnReversar = e.target.closest('.btn-reversar-pago-cxp');
      if (btnReversar && btnReversar.dataset.pagoUuid) {
        e.preventDefault();
        reversarPago(btnReversar.dataset.pagoUuid);
      }
    });

    // El panel llega por HTMX (openOffcanvas) y nada lo mostraba: el boton "Abonar" cargaba el HTML
    // pero no abria nada. Al terminar el swap se muestra, igual que hace el Directorio con su contenedor.
    d.body.addEventListener('htmx:afterSettle', function (ev) {
      const target = ev.detail && ev.detail.target;
      if (!target || ('#' + target.id) !== CONTAINER_ID) return;
      const offcanvasEl = target.querySelector('.offcanvas');
      if (!offcanvasEl) return;
      cargarHistorialPagos();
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
    pagoRapido: pagoRapido,
    eliminarCuentaPagar: eliminarCuentaPagar
  };

  // Delegar eventos al cargar
  initListEvents();

})(window, document);
