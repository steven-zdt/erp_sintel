/**
 * proveedor_clasificacion.js -- «Clasificar por archivo»: sube el CSV de tipos de suministro, muestra la
 * vista previa y solo aplica al confirmar. Los textos del servidor se escapan antes de insertarlos.
 */
(function (w, d) {
    'use strict';

    var URL = '/api/v1/proveedores/clasificacion-suministro/';
    var MAX_LINEAS = 50;

    function esc(txt) {
        var el = d.createElement('div');
        el.textContent = txt == null ? '' : String(txt);
        return el.innerHTML;
    }

    function lista(titulo, filas, formato) {
        if (!filas.length) return '';
        var resto = filas.length - MAX_LINEAS;
        return '<p class="mt-2 mb-1 small fw-semibold">' + esc(titulo) + ' (' + filas.length + ')</p>' +
            '<ul class="small text-start mb-0" style="max-height: 30vh; overflow-y: auto;">' +
            filas.slice(0, MAX_LINEAS).map(function (f) { return '<li>' + esc(formato(f)) + '</li>'; }).join('') +
            (resto > 0 ? '<li>… y ' + resto + ' más</li>' : '') + '</ul>';
    }

    function resumen(r) {
        return '<p class="small mb-1">' + esc(r.filas) + ' filas leídas · ' + esc(r.sin_marcas) +
            ' sin marcas (no cambian) · ' + esc(r.sin_cambios) + ' ya estaban así</p>' +
            lista('Se actualizan', r.cambios, function (c) {
                return c.razon_social + ': ' + (c.antes.join(', ') || 'sin clasificar') + ' → ' + c.despues.join(', ');
            }) +
            lista('Filas con error (no se aplican)', r.errores, function (e) {
                return 'Fila ' + e.fila + ' (' + e.documento + '): ' + e.motivo;
            });
    }

    async function enviar(archivo, aplicar) {
        var datos = new FormData();
        datos.append('file', archivo);
        datos.append('aplicar', aplicar ? 'true' : 'false');
        var res = await w.Sintel.Core.Http.upload('POST', URL, datos);
        if (!res.ok) {
            var data = res.data || {};
            var msg = Object.values(data).flat().join(' ') || ('Error ' + res.status);
            w.UIManager?.notifyError(msg);
            return null;
        }
        return res.data;
    }

    async function procesar(archivo) {
        var previa = await enviar(archivo, false);
        if (!previa) return;
        var hayCambios = previa.cambios.length > 0;
        var decision = await w.Swal.fire({
            title: hayCambios ? 'Revisar antes de aplicar' : 'No hay nada que actualizar',
            html: resumen(previa),
            showCancelButton: hayCambios,
            confirmButtonText: hayCambios ? 'Aplicar ' + previa.cambios.length : 'Entendido',
            cancelButtonText: 'Cancelar',
        });
        if (!hayCambios || !decision.isConfirmed) return;
        var hecho = await enviar(archivo, true);
        if (!hecho) return;
        var n = hecho.cambios.length;
        w.UIManager?.notifySuccess(n + (n === 1 ? ' proveedor clasificado.' : ' proveedores clasificados.'));
        d.body.dispatchEvent(new Event('proveedor-updated'));
        d.getElementById('btn-refresh-proveedores')?.click();
    }

    d.addEventListener('change', function (e) {
        var input = e.target.closest('#prov-clasificacion-file');
        if (!input || !input.files.length) return;
        var archivo = input.files[0];
        input.value = '';
        procesar(archivo);
    });

    d.addEventListener('click', function (e) {
        if (!e.target.closest('[data-prov-clasificar]')) return;
        e.preventDefault();
        d.getElementById('prov-clasificacion-file')?.click();
    });
})(window, document);
