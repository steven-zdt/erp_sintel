/**
 * sincronizar_facturas.js -- boton «Sincronizar con Facturas» de Cartera, Cuentas por pagar y Compras.
 * Namespace: window.Sintel.Core.SincronizarFacturas
 *
 *   Sintel.Core.SincronizarFacturas.ejecutar(url, boton, { modulo })
 *     POST a la ruta de sincronizacion del modulo, muestra el resumen (con lo que no pudo resolver) y
 *     avisa a los demas modulos con el evento 'sintel:facturas-actualizadas' para que recarguen.
 *
 * Refresco AUTOMATICO: cuando la app Facturas guarda, importa o elimina una factura ('facturaGuardada' /
 * 'facturaEliminada' en document) se emite el mismo evento, asi Ventas, Compras, Cartera y Cuentas por pagar
 * se actualizan sin pulsar nada. Los textos del servidor se insertan con textContent (nunca innerHTML crudo).
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Core = w.Sintel.Core || {};

    var EVENTO = 'sintel:facturas-actualizadas';
    var MOTIVOS = {
        proveedor_no_registrado: 'sin proveedor registrado',
        cliente_no_registrado: 'sin cliente registrado',
        sin_fecha_emision: 'sin fecha de emisión',
        valor_cero: 'valor cero',
        error: 'con error',
    };

    function esc(txt) {
        var el = d.createElement('div');
        el.textContent = txt == null ? '' : String(txt);
        return el.innerHTML;
    }

    function linea(etiqueta, valor) {
        return '<li>' + esc(etiqueta) + ': <strong>' + esc(valor) + '</strong></li>';
    }

    function bloqueFaltantes(titulo, filas, campoNombre) {
        if (!filas || !filas.length) return '';
        var items = filas.map(function (f) {
            return '<li>' + esc(f.numero) + ' — ' + esc(f.nit || f.proveedor || '') + ' ' +
                esc(f[campoNombre] || '') + '</li>';
        }).join('');
        return '<p class="mt-2 mb-1 small fw-semibold">' + esc(titulo) + '</p>' +
            '<ul class="small text-start mb-0">' + items + '</ul>';
    }

    function omitidasAccionables(omitidas) {
        // Solo lo que una persona puede resolver; anuladas, notas crédito o anteriores al corte no son pendientes.
        var html = '';
        Object.keys(omitidas || {}).forEach(function (motivo) {
            if (!MOTIVOS[motivo]) return;
            html += linea('Facturas ' + MOTIVOS[motivo], omitidas[motivo]);
        });
        return html;
    }

    function resumenCxP(r) {
        return '<ul class="text-start mb-0">' +
            linea('Facturas de compra revisadas', r.revisadas) +
            linea('Cuentas por pagar creadas', r.creadas) +
            linea('Proveedores vinculados', r.proveedores_vinculados) +
            omitidasAccionables(r.omitidas) + '</ul>' +
            bloqueFaltantes('Registra estos proveedores y vuelve a sincronizar:', r.sin_proveedor, 'razon_social');
    }

    function construirResumen(data) {
        if (data.modulo === 'cartera') {
            return '<ul class="text-start mb-0">' +
                linea('Facturas de venta revisadas', data.revisadas) +
                linea('Clientes vinculados', data.clientes_vinculados) +
                linea('Vencidas registradas en cartera', data.vencidas_registradas) +
                linea('Pagos sincronizados', data.pagos_sincronizados) +
                omitidasAccionables(data.omitidas) + '</ul>' +
                bloqueFaltantes('Registra estos clientes y vuelve a sincronizar:', data.sin_cliente, 'razon_social');
        }
        if (data.modulo === 'cuentas_por_pagar') return resumenCxP(data);
        if (data.modulo === 'compras') {
            var cxp = data.cuentas_por_pagar || {};
            return resumenCxP(cxp) +
                '<ul class="text-start mt-2 mb-0">' +
                linea('Facturas de compra con orden vinculada', data.facturas_con_orden) +
                linea('Facturas de compra sin orden vinculada', data.facturas_sin_orden) + '</ul>';
        }
        return '<p class="mb-0">Sincronización terminada.</p>';
    }

    function notificarActualizacion() {
        d.dispatchEvent(new CustomEvent(EVENTO));
    }

    function mensajeError(resp) {
        var data = (resp && resp.data) || {};
        return data.detail || data.message || 'No se pudo sincronizar con Facturas.';
    }

    async function ejecutar(url, boton) {
        var http = w.Sintel.Core.Http;
        if (!http) return null;
        var original = boton ? boton.innerHTML : null;
        if (boton) {
            boton.disabled = true;
            boton.setAttribute('aria-busy', 'true');
            boton.innerHTML = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>Sincronizando…';
        }
        try {
            var resp = await http.post(url, {});
            if (!resp.ok) {
                w.UIManager?.notifyError(mensajeError(resp));
                return null;
            }
            notificarActualizacion();
            if (w.Swal) {
                await w.Swal.fire({
                    icon: 'success',
                    title: 'Sincronizado con Facturas',
                    html: construirResumen(resp.data),
                    confirmButtonText: 'Entendido',
                });
            } else {
                w.UIManager?.notifySuccess('Sincronizado con Facturas.');
            }
            return resp.data;
        } finally {
            if (boton) {
                boton.disabled = false;
                boton.removeAttribute('aria-busy');
                if (original != null) boton.innerHTML = original;
            }
        }
    }

    /** Enlaza todos los botones [data-sincronizar-facturas="<url>"] (idempotente; delegado en document). */
    function enlazarBotones() {
        if (d.body && d.body.dataset.sincronizarFacturasBound) return;
        if (d.body) d.body.dataset.sincronizarFacturasBound = 'true';
        d.addEventListener('click', function (e) {
            var boton = e.target.closest('[data-sincronizar-facturas]');
            if (!boton || boton.disabled) return;
            e.preventDefault();
            ejecutar(boton.getAttribute('data-sincronizar-facturas'), boton);
        });
    }

    // Refresco automatico: lo que Facturas guarda/importa/elimina se refleja en los demas modulos.
    function enlazarRefrescoAutomatico() {
        var pendiente = null;
        function programar() {
            clearTimeout(pendiente);
            // Una carga masiva dispara muchos eventos seguidos: se agrupan en una sola actualizacion.
            pendiente = setTimeout(function () {
                notificarActualizacion();
            }, 600);
        }
        d.addEventListener('facturaGuardada', programar);
        d.addEventListener('facturaEliminada', programar);
    }

    // Los modulos con HTMX se refrescan por sus eventos de body (los mismos que ya usan al crear/editar).
    function enlazarModulosHtmx() {
        d.addEventListener(EVENTO, function () {
            ['venta-updated', 'compra-updated', 'requisicion-updated'].forEach(function (nombre) {
                if (d.body) d.body.dispatchEvent(new CustomEvent(nombre));
            });
        });
    }

    w.Sintel.Core.SincronizarFacturas = { ejecutar: ejecutar, EVENTO: EVENTO };

    function init() {
        enlazarBotones();
        enlazarRefrescoAutomatico();
        enlazarModulosHtmx();
    }
    if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', init);
    else init();
})(window, document);
