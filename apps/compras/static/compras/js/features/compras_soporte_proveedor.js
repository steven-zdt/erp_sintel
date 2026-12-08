/**
 * Detalle de la orden: guardar el PDF de la cotizacion del proveedor y su costo real
 * (POST /api/v1/compras/{uuid}/cotizacion-proveedor/) y volver a cargar el detalle.
 */
(function (w, d) {
    'use strict';

    d.addEventListener('submit', async function (e) {
        const form = e.target;
        if (!form || form.getAttribute('id') !== 'cmp-oc-soporte-form') return;
        e.preventDefault();

        const error = form.querySelector('#cmp-oc-soporte-error');
        const boton = form.querySelector('button[type="submit"]');
        const datos = new FormData();
        const archivo = form.querySelector('#cmp-oc-soporte-archivo').files[0];
        if (archivo) datos.append('archivo', archivo);
        datos.append('costo_real', form.querySelector('#cmp-oc-soporte-costo').value);
        datos.append('observacion', form.querySelector('#cmp-oc-soporte-obs').value);
        form.closest('.offcanvas-body').querySelectorAll('[data-cmp-oc-costo-item]').forEach((inp, i) => {
            // Formato de lista anidada en multipart; vacio = quitar el costo de la linea.
            datos.append('costos[' + i + ']item_uuid', inp.dataset.cmpOcCostoItem);
            datos.append('costos[' + i + ']costo_unitario', inp.value);
        });

        error.textContent = '';
        boton.disabled = true;
        const uuid = form.dataset.uuid;
        try {
            const res = await w.Sintel.Core.Http.upload('POST', '/api/v1/compras/' + uuid + '/cotizacion-proveedor/', datos);
            if (!res.ok) {
                const info = res.data || {};
                error.textContent = info.message || info.detail || 'No se pudo guardar (HTTP ' + res.status + ').';
                return;
            }
            w.UIManager?.notifySuccess('Cotización del proveedor guardada');
            // Actualiza el panel abierto sin reabrirlo.
            const html = await (await fetch('/api/v1/compras/render-offcanvas/detalle/?uuid=' + uuid, {
                credentials: 'same-origin', headers: { 'HX-Request': 'true' },
            })).text();
            const nuevo = new DOMParser().parseFromString(html, 'text/html').querySelector('.offcanvas-body');
            const actual = form.closest('.offcanvas-body');
            if (nuevo && actual) actual.innerHTML = nuevo.innerHTML;
        } finally {
            boton.disabled = false;
        }
    });
})(window, document);
