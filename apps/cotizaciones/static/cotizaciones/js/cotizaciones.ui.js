/**
 * cotizaciones.ui.js - DOM Shield, Offcanvas lifecycle y forms v2.61.8
 * Namespace: window.Sintel.Cotizaciones.ui
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Cotizaciones = w.Sintel.Cotizaciones || {};

  var MOD = '[cotizaciones.ui]';
  var OFFCANVAS_ID = 'offcanvas-container';
  var _deleteUuid = null;
  var _eventsBound = false;

  /**
   * Abre el offcanvas Bootstrap 5 usando UIManager (Safe Patterns).
   */
  function showOffcanvas() {
    if (w.UIManager && typeof w.UIManager.handleOffcanvas === 'function') {
      w.UIManager.handleOffcanvas('#' + OFFCANVAS_ID, 'show');
    }
  }

  /**
   * Cierra el offcanvas activo usando UIManager.
   */
  function hideOffcanvas() {
    if (w.UIManager && typeof w.UIManager.handleOffcanvas === 'function') {
      w.UIManager.handleOffcanvas('#' + OFFCANVAS_ID, 'hide');
    }
  }

  /**
   * Bind generico de formulario con DOM Shield.
   * Inyecta JWT Bearer + CSRF en el fetch.
   */
  function bindForm(formId) {
    var form = d.getElementById(formId);
    if (!form) return;
    if (form.dataset.bound === 'true') return;
    form.dataset.bound = 'true';

    form.addEventListener('submit', function (e) {
      e.preventDefault();

      // DOM Shield: remover name de selects visibles
      Array.from(form.querySelectorAll('select')).forEach(function (sel) {
        if (!sel.classList.contains('d-none')) sel.removeAttribute('name');
      });

      var endpoint = form.dataset.endpoint;
      var method = form.dataset.method || 'POST';
      if (!endpoint) return;

      var api = w.Sintel.Cotizaciones.api;
      var headers = api && typeof api.getHeaders === 'function'
        ? api.getHeaders()
        : { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' };

      // Recopilar payload basico (los templates definiran los campos)
      var payload = {};
      var fd = new FormData(form);
      fd.forEach(function (val, key) { payload[key] = val; });

      // Convertir IDs numericos (solo si consisten puramente en digitos)
      ['cliente', 'configuracion'].forEach(function (k) {
        if (payload[k] && /^\d+$/.test(payload[k])) {
          payload[k] = parseInt(payload[k], 10) || payload[k];
        }
      });

      fetch(endpoint, {
        method: method,
        headers: headers,
        credentials: 'same-origin',
        body: JSON.stringify(payload)
      })
        .then(function (response) {
          return response.json().catch(function () { return {}; }).then(function (data) {
            if (!response.ok) throw data;
            return data;
          });
        })
        .then(function () {
          hideOffcanvas();
          if (w.Sintel.Cotizaciones.table && typeof w.Sintel.Cotizaciones.table.refresh === 'function') {
            w.Sintel.Cotizaciones.table.refresh();
          }
          if (w.UIManager && typeof w.UIManager.notifySuccess === 'function') {
            w.UIManager.notifySuccess('Cotizacion guardada correctamente');
          }
        })
        .catch(function (error) {
          if (w.UIManager && typeof w.UIManager.handleError === 'function') {
            w.UIManager.handleError(error);
          } else {
            console.error(MOD + ' Error guardando cotizacion', error);
          }
        });
    });
  }

  /**
   * Confirmar eliminacion (muestra modal Bootstrap)
   */
  function confirmarEliminar(uuid, data) {
    var estado = data ? data.estado : 'BORRADOR';
    var codigo = data ? (data.codigo_unico || data.numero_cotizacion) : 'N/A';

    // Borrado seguro -- regla real: CotizacionService.eliminar_cotizacion()
    // solo admite BORRADOR/ENVIADA (APROBADA/RECHAZADA/ARCHIVADA nunca se
    // borran, la trazabilidad se conserva via esos estados). Hallazgo real
    // (2026-09-25): esta condicion comparaba contra 'CANCELADA', el nombre
    // de estado anterior al rename de COTIZACIONES-02 -- nunca coincidia
    // con un valor real.
    if (estado !== 'BORRADOR' && estado !== 'ENVIADA') {
      if (w.UIManager && typeof w.UIManager.notifyError === 'function') {
        w.UIManager.notifyError('La cotización "' + codigo + '" está en estado ' + estado + ' y ya no admite eliminación.');
      } else {
        alert('La cotización ya no admite eliminación en este estado.');
      }
      return;
    }

    _deleteUuid = uuid;
    if (w.UIManager && typeof w.UIManager.handleModal === 'function') {
      w.UIManager.handleModal('#modal-eliminar-cotizacion', 'show');
    }
  }

  /**
   * Ejecutar eliminacion via DELETE
   */
  function ejecutarEliminar() {
    if (!_deleteUuid) return;
    var api = w.Sintel.Cotizaciones.api;
    if (!api) return;

    var url = api.deleteUrl(_deleteUuid);
    var headers = typeof api.getHeaders === 'function' ? api.getHeaders() : {};

    var btnConfirmar = d.getElementById('btn-confirmar-eliminar-cotizacion');
    if (btnConfirmar) btnConfirmar.disabled = true;

    fetch(url, { method: 'DELETE', headers: headers, credentials: 'same-origin' })
      .then(function (r) {
        if (r.ok) {
          if (w.UIManager && typeof w.UIManager.handleModal === 'function') {
            w.UIManager.handleModal('#modal-eliminar-cotizacion', 'hide');
          }
          if (w.UIManager && typeof w.UIManager.notifySuccess === 'function') {
            w.UIManager.notifySuccess('Cotizacion eliminada correctamente');
          }
          if (w.Sintel.Cotizaciones.table && typeof w.Sintel.Cotizaciones.table.refresh === 'function') {
            w.Sintel.Cotizaciones.table.refresh();
          }
        } else {
          return r.json().then(function (err) { throw err; });
        }
      })
      .catch(function (err) {
        console.error(MOD + ' Error eliminando:', err);
        if (w.UIManager && typeof w.UIManager.notifyError === 'function') {
          w.UIManager.notifyError(err.error || 'Error al eliminar cotizacion');
        }
      })
      .finally(function () {
        _deleteUuid = null;
        var btnConfirmar = d.getElementById('btn-confirmar-eliminar-cotizacion');
        if (btnConfirmar) btnConfirmar.disabled = false;
      });
  }

  // ── Maquina de estados (2026-09-25) ──────────────────────────────────
  // BORRADOR->ENVIADA (generar-pdf, gated por PDF exitoso)->RECHAZADA (con
  // motivo obligatorio). La aprobacion del cliente esta mas abajo.

  /**
   * POST rechazar/.
   */
  function _rechazar(uuid, payload) {
    var api = w.Sintel.Cotizaciones.api;
    if (!api) return;
    var url = api.rechazarUrl(uuid);
    var headers = typeof api.getHeaders === 'function' ? api.getHeaders() : { 'Content-Type': 'application/json' };

    fetch(url, { method: 'POST', headers: headers, credentials: 'same-origin', body: JSON.stringify(payload || {}) })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          if (!r.ok) throw data;
          return data;
        });
      })
      .then(function () {
        if (w.UIManager && typeof w.UIManager.notifySuccess === 'function') {
          w.UIManager.notifySuccess('Cotizacion rechazada correctamente.');
        }
        if (w.Sintel.Cotizaciones.table && typeof w.Sintel.Cotizaciones.table.refresh === 'function') {
          w.Sintel.Cotizaciones.table.refresh();
        }
      })
      .catch(function (err) {
        console.error(MOD + ' Error rechazando cotizacion:', err);
        if (w.UIManager && typeof w.UIManager.handleError === 'function') {
          w.UIManager.handleError(err);
        } else if (w.UIManager && typeof w.UIManager.notifyError === 'function') {
          var detail = (err && err.estado && err.estado[0]) || err.message || err.detail || 'Error al cambiar estado';
          w.UIManager.notifyError(detail);
        }
      });
  }

  /**
   * Enviar (BORRADOR -> ENVIADA): genera el PDF real (POST generar-pdf/,
   * mismo endpoint que descarga el archivo) y solo si tiene exito
   * transiciona el estado -- exactamente el contrato de
   * CotizacionService.generar_pdf_y_enviar(). El PDF se abre en una
   * pestana nueva, misma UX que el boton "Descargar PDF" ya existente.
   */
  function confirmarEnviar(uuid) {
    var doEnviar = function () {
      var api = w.Sintel.Cotizaciones.api;
      if (!api) return;
      var headers = typeof api.getHeaders === 'function' ? api.getHeaders() : {};

      fetch(api.generarPdfUrl(uuid), { method: 'POST', headers: headers, credentials: 'same-origin' })
        .then(function (r) {
          // Bug real (pruebas de humo CRUD 2026-10-07): mismo patron ya
          // corregido en cotizacion_editor.js -- lanzar el body JSON crudo
          // en vez de {ok,status,data} hacia que UIManager.handleError
          // mostrara siempre "Error desconocido", ocultando el mensaje real
          // del gate de aprobacion (#5 LOOP).
          if (!r.ok) return r.json().catch(function () { return {}; }).then(function (e) {
            throw { ok: false, status: r.status, data: e };
          });
          return r.blob();
        })
        .then(function (blob) {
          var url = URL.createObjectURL(blob);
          window.open(url, '_blank');
          setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
          if (w.UIManager && typeof w.UIManager.notifySuccess === 'function') {
            w.UIManager.notifySuccess('Cotizacion enviada correctamente (PDF generado).');
          }
          if (w.Sintel.Cotizaciones.table && typeof w.Sintel.Cotizaciones.table.refresh === 'function') {
            w.Sintel.Cotizaciones.table.refresh();
          }
        })
        .catch(function (err) {
          console.error(MOD + ' Error enviando cotizacion:', err);
          if (w.UIManager && typeof w.UIManager.handleError === 'function') {
            w.UIManager.handleError(err);
          } else if (w.UIManager && typeof w.UIManager.notifyError === 'function') {
            w.UIManager.notifyError(err.message || err.detail || 'Error al enviar cotizacion');
          }
        });
    };

    if (w.UIManager && typeof w.UIManager.confirm === 'function') {
      w.UIManager.confirm('Se generara el PDF y la cotizacion pasara a estado Enviada.', 'Enviar cotizacion?')
        .then(function (ok) { if (ok) doEnviar(); });
    } else if (w.confirm('Enviar esta cotizacion? Se generara el PDF y pasara a estado Enviada.')) {
      doEnviar();
    }
  }

  // ── Aprobacion del cliente (2026-11-30) ──────────────────────────────
  // Los formularios viven en el panel de detalle (partials/aprobacion_cliente.html):
  // POST aprobar-cliente/ (BORRADOR|ENVIADA -> APROBADA) y soportes-aprobacion/.

  function _mensajeDeError(data) {
    var textos = [];
    (function recorrer(valor) {
      if (typeof valor === 'string') textos.push(valor);
      else if (valor && typeof valor === 'object') Object.keys(valor).forEach(function (k) { recorrer(valor[k]); });
    })(data);
    return textos.join(' ') || 'No se pudo guardar.';
  }

  function enviarFormularioAprobacion(form) {
    var api = w.Sintel.Cotizaciones.api;
    if (!api) return;
    var error = form.querySelector('[data-cot-error]');
    var boton = form.querySelector('button[type="submit"]');
    var archivo = form.querySelector('input[type="file"]');
    var tipo = form.querySelector('select[name="tipo"]');
    var mostrar = function (texto) {
      error.textContent = texto;
      error.classList.toggle('d-none', !texto);
    };
    mostrar('');
    // Elegir el tipo sin adjuntar el archivo dejaria creer que el documento quedo guardado.
    if (tipo.value && !archivo.files.length) return mostrar('Selecciona el archivo del documento.');
    if (!tipo.value && archivo.files.length) return mostrar('Indica qué documento estás anexando.');

    var datos = new FormData(form);
    if (!archivo.files.length) datos.delete('archivo');
    var headers = Object.assign({}, api.getHeaders());
    delete headers['Content-Type']; // el navegador pone el multipart con su separador
    var esAprobacion = form.dataset.cotForm === 'aprobar';
    boton.disabled = true;

    fetch(form.dataset.url, { method: 'POST', headers: headers, credentials: 'same-origin', body: datos })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          if (!r.ok) throw data;
          return data;
        });
      })
      .then(function () {
        if (w.UIManager && typeof w.UIManager.notifySuccess === 'function') {
          w.UIManager.notifySuccess(esAprobacion ? 'Cotización aprobada por el cliente.' : 'Documento anexado.');
        }
        if (w.Sintel.Cotizaciones.table) w.Sintel.Cotizaciones.table.refresh();
        w.htmx.ajax('GET', api.offcanvasDetalleUrl(form.dataset.uuid), { target: '#' + OFFCANVAS_ID, swap: 'innerHTML' });
      })
      .catch(function (err) {
        console.error(MOD + ' Error en la aprobacion del cliente:', err);
        boton.disabled = false;
        mostrar(_mensajeDeError(err));
      });
  }

  // ── Factura de venta (el ERP no las emite: se asocia una ya cargada) ──

  function _cambiarFactura(uuid, url, cuerpo, mensaje) {
    var api = w.Sintel.Cotizaciones.api;
    fetch(url, { method: 'POST', headers: api.getHeaders(), credentials: 'same-origin', body: JSON.stringify(cuerpo) })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          if (!r.ok) throw { ok: false, status: r.status, data: data };
        });
      })
      .then(function () {
        if (w.UIManager && typeof w.UIManager.notifySuccess === 'function') w.UIManager.notifySuccess(mensaje);
        if (w.Sintel.Cotizaciones.table) w.Sintel.Cotizaciones.table.refresh();
        w.htmx.ajax('GET', api.offcanvasDetalleUrl(uuid), { target: '#' + OFFCANVAS_ID, swap: 'innerHTML' });
      })
      .catch(function (err) {
        console.error(MOD + ' Error con la factura de venta:', err);
        if (w.UIManager && typeof w.UIManager.handleError === 'function') w.UIManager.handleError(err);
      });
  }

  function _confirmar(texto, titulo, hacer) {
    if (w.UIManager && typeof w.UIManager.confirm === 'function') {
      w.UIManager.confirm(texto, titulo).then(function (ok) { if (ok) hacer(); });
    } else if (w.confirm(texto)) {
      hacer();
    }
  }

  function confirmarAsociarFactura(uuid, facturaUuid, numero) {
    _confirmar('La factura ' + numero + ' quedará asociada a esta cotización.', 'Asociar factura?', function () {
      var api = w.Sintel.Cotizaciones.api;
      _cambiarFactura(uuid, api.vincularFacturaUrl(uuid), { factura_uuid: facturaUuid }, 'Factura ' + numero + ' asociada.');
    });
  }

  function confirmarQuitarFactura(uuid, numero) {
    _confirmar('La cotización dejará de estar asociada a la factura ' + numero + '. Sigue aprobada.', 'Quitar la factura?', function () {
      var api = w.Sintel.Cotizaciones.api;
      _cambiarFactura(uuid, api.desvincularFacturaUrl(uuid), {}, 'Factura ' + numero + ' desasociada.');
    });
  }

  function _mostrarListaFacturas() {
    var lista = d.getElementById('cot-factura-lista');
    if (!lista || lista.classList.contains('d-none')) return;
    lista.scrollIntoView({ behavior: 'smooth', block: 'center' });
    var buscar = lista.querySelector('[data-cot-buscar-factura]');
    if (buscar) buscar.focus({ preventScroll: true });
  }

  // ── Requisicion de compra (opcional): se crea y se consulta en Compras ──

  function _abrirEnCompras(url) {
    var enlace = d.querySelector('#nav a[data-tab="compras"]');
    if (!enlace) {
      if (w.showError) w.showError('Tu usuario no tiene acceso a Compras.');
      return;
    }
    hideOffcanvas();
    // Esperar a que cierre el panel de la cotizacion antes de cambiar de modulo.
    setTimeout(function () {
      enlace.click();
      var pestana = d.getElementById('subtab-requisiciones-btn');
      if (pestana) pestana.click();
      w.htmx.ajax('GET', url, { target: '#offcanvas-container-requisiciones', swap: 'innerHTML' });
    }, 350);
  }

  function generarRequisicion(uuid) {
    _abrirEnCompras('/api/v1/compras/requisiciones/render-offcanvas/crear/?cotizacion=' + encodeURIComponent(uuid));
  }

  function verRequisicion(uuid) {
    _abrirEnCompras('/api/v1/compras/requisiciones/render-offcanvas/detalle/?uuid=' + encodeURIComponent(uuid));
  }

  /**
   * G8-01: APROBADA -> Proyecto (items SERVICIO). Idempotente en el servidor: repetirlo devuelve
   * el mismo proyecto.
   */
  function confirmarCrearProyecto(uuid) {
    var api = w.Sintel.Cotizaciones.api;
    if (!api) return;
    var crear = function () {
      var headers = typeof api.getHeaders === 'function' ? api.getHeaders() : { 'Content-Type': 'application/json' };
      fetch(api.convertirProyectoUrl(uuid), { method: 'POST', headers: headers, credentials: 'same-origin', body: '{}' })
        .then(function (r) {
          return r.json().catch(function () { return {}; }).then(function (data) {
            if (!r.ok) throw data;
            return data;
          });
        })
        .then(function (data) {
          if (w.UIManager && typeof w.UIManager.notifySuccess === 'function') {
            w.UIManager.notifySuccess('Proyecto ' + (data.codigo || '') + ' listo. Lo encuentras en el módulo Proyectos.');
          }
        })
        .catch(function (err) {
          console.error(MOD + ' Error creando proyecto:', err);
          if (w.UIManager && typeof w.UIManager.handleError === 'function') w.UIManager.handleError(err);
        });
    };
    if (w.UIManager && typeof w.UIManager.confirm === 'function') {
      w.UIManager.confirm('Se creará un proyecto con los servicios de esta cotización (si ya existe, se reutiliza).', 'Crear proyecto?')
        .then(function (ok) { if (ok) crear(); });
    } else if (w.confirm('Crear proyecto con los servicios de esta cotizacion?')) {
      crear();
    }
  }

  /**
   * Rechazar (ENVIADA -> RECHAZADA) -- exige un motivo (concepto de por
   * que no se aplico), guardado en CotizacionHistorialEstado.motivo via
   * cambiar_estado(). Usa SweetAlert2 (input: 'textarea') cuando esta
   * disponible (mismo lib que UIManager.confirm ya usa); fallback a
   * window.prompt si no.
   */
  function confirmarRechazar(uuid) {
    if (typeof Swal !== 'undefined') {
      Swal.fire({
        title: 'Rechazar cotizacion',
        text: 'Indica el motivo por el que no se aplico (obligatorio).',
        input: 'textarea',
        inputPlaceholder: 'Ej: el cliente eligio otro proveedor por precio...',
        showCancelButton: true,
        confirmButtonText: 'Rechazar',
        cancelButtonText: 'Cancelar',
        confirmButtonColor: '#dc3545',
        reverseButtons: true,
        inputValidator: function (value) {
          if (!value || !value.trim()) return 'El motivo es obligatorio.';
        },
      }).then(function (result) {
        if (result.isConfirmed) {
          _rechazar(uuid, { motivo: result.value.trim() });
        }
      });
      return;
    }

    var motivo = w.prompt('Motivo del rechazo (obligatorio):', '');
    if (motivo === null) return;
    motivo = motivo.trim();
    if (!motivo) {
      if (w.UIManager && typeof w.UIManager.notifyError === 'function') {
        w.UIManager.notifyError('El motivo es obligatorio para rechazar.');
      }
      return;
    }
    _rechazar(uuid, { motivo: motivo });
  }

  /**
   * Bind global de eventos UI (botones crear, confirmar eliminar, htmx afterSwap)
   * Solo se ejecuta UNA VEZ en toda la sesion
   */
  function bindEvents() {
    // Guard global: solo ejecutar una vez
    if (_eventsBound) return;
    _eventsBound = true;

    // Panel de detalle: aprobacion del cliente, factura de venta, requisicion y proyecto.
    d.addEventListener('submit', function (e) {
      var form = e.target.closest('form[data-cot-form]');
      if (!form) return;
      e.preventDefault();
      enviarFormularioAprobacion(form);
    });
    d.addEventListener('click', function (e) {
      var boton = e.target.closest('[data-cot-accion]');
      if (!boton) return;
      var accion = boton.dataset.cotAccion;
      if (accion === 'abrir-aprobacion') {
        var bloque = d.getElementById('cot-aprobar-form');
        if (!bloque) return;
        bloque.classList.remove('d-none');
        bloque.scrollIntoView({ behavior: 'smooth', block: 'center' });
        bloque.querySelector('input[name="fecha_aprobacion"]').focus({ preventScroll: true });
        return;
      }
      if (accion === 'abrir-factura') {
        var lista = d.getElementById('cot-factura-lista');
        if (lista) lista.classList.remove('d-none');
        _mostrarListaFacturas();
        return;
      }
      if (accion === 'asociar-factura') {
        confirmarAsociarFactura(boton.dataset.uuid, boton.dataset.factura, boton.dataset.numero);
        return;
      }
      if (accion === 'quitar-factura') {
        confirmarQuitarFactura(boton.dataset.uuid, boton.dataset.numero);
        return;
      }
      if (accion === 'generar-requisicion') {
        generarRequisicion(boton.dataset.uuid);
        return;
      }
      if (accion === 'ver-requisicion') {
        verRequisicion(boton.dataset.requisicion);
        return;
      }
      hideOffcanvas();
      if (accion === 'crear-proyecto') confirmarCrearProyecto(boton.dataset.uuid);
    });
    d.addEventListener('input', function (e) {
      if (!e.target.matches('[data-cot-buscar-factura]')) return;
      var texto = e.target.value.trim().toLowerCase();
      e.target.parentElement.querySelectorAll('[data-cot-factura]').forEach(function (fila) {
        fila.classList.toggle('d-none', fila.textContent.toLowerCase().indexOf(texto) === -1);
      });
    });

    // Delegación de eventos para el botón confirmar eliminación
    d.addEventListener('click', function (e) {
      if (e.target && e.target.id === 'btn-confirmar-eliminar-cotizacion') {
        ejecutarEliminar();
      }
    });

    // HTMX afterSettle: mostrar offcanvas tras inyeccion de HTML
    d.body.addEventListener('htmx:afterSettle', function (evt) {
      var target = evt.detail.target;
      if (target && target.id === OFFCANVAS_ID) {
        showOffcanvas();
        // Abierto desde la lista para asociar la factura: llevar a la lista cuando el panel ya se ve.
        setTimeout(_mostrarListaFacturas, 400);
        // Bind forms dentro del offcanvas (cada formulario chequea si ya esta bound).
        // form-cotizacion-crear/-editar removidos (auditoria de
        // modernizacion, 2026-08-27): sus templates
        // (offcanvas_crear_cotizacion.html/offcanvas_editar_cotizacion.html)
        // eran huerfanos -- ningun view los renderizaba, el flujo real de
        // Cotizacion usa editor_cotizacion.html + cotizacion_editor.js.
        bindForm('form-configuracion-crear');
        bindForm('form-configuracion-editar');
        // Procesar HTMX en contenido nuevo
        if (typeof htmx !== 'undefined' && typeof htmx.process === 'function') {
          htmx.process(target);
        }
      }
    });
  }

  // Exponer en namespace
  w.Sintel.Cotizaciones.ui = {
    bindForm: bindForm,
    bindEvents: bindEvents,
    showOffcanvas: showOffcanvas,
    hideOffcanvas: hideOffcanvas,
    confirmarEliminar: confirmarEliminar,
    ejecutarEliminar: ejecutarEliminar,
    confirmarEnviar: confirmarEnviar,
    confirmarRechazar: confirmarRechazar,
    confirmarCrearProyecto: confirmarCrearProyecto,
    generarRequisicion: generarRequisicion
  };

})(window, document);
