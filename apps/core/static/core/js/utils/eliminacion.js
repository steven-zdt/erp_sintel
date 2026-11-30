/**
 * Eliminacion en cascada (decision del usuario 2026-11-30): muestra lo que se va a borrar, pide confirmacion
 * y borra. Uso: await Sintel.Core.Eliminacion.confirmar(urlDetalle, 'el contrato') -> true si se elimino.
 */
(function (w) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Core = w.Sintel.Core || {};

    function escapar(texto) {
        var nodo = document.createElement('div');
        nodo.textContent = String(texto == null ? '' : texto);
        return nodo.innerHTML;
    }

    function mensaje(respuesta) {
        var data = respuesta && respuesta.data;
        var detalle = data && (data.detail || data.error || data);
        if (!detalle) return 'No se pudo completar la eliminación.';
        return typeof detalle === 'object' ? Object.values(detalle).flat().join(' ') : String(detalle);
    }

    function lista(resumen) {
        var filas = (resumen.registros || []).map(function (r) {
            var ejemplos = (r.ejemplos || []).slice(0, 3).map(escapar).join('<br>');
            var resto = r.cantidad > 3 ? '<br>y ' + (r.cantidad - 3) + ' más' : '';
            return '<li class="mb-1"><strong>' + escapar(r.nombre) + ': ' + Number(r.cantidad) + '</strong>' +
                '<div class="small text-muted">' + ejemplos + resto + '</div></li>';
        }).join('');
        var avisos = (resumen.avisos || []).map(function (a) {
            return '<div class="alert alert-warning py-2 px-3 small mb-2">' + escapar(a) + '</div>';
        }).join('');
        return '<div class="text-start">' + avisos +
            '<p class="mb-2">Se borrarán <strong>' + Number(resumen.total) + '</strong> registro(s):</p>' +
            '<ul class="mb-2" style="max-height:40vh;overflow:auto">' + filas + '</ul>' +
            '<p class="text-danger small mb-0">No se puede deshacer desde el sistema (queda una copia de respaldo).</p></div>';
    }

    async function confirmar(urlDetalle, nombre) {
        var http = w.Sintel.Core.Http;
        var previa = await http.request('GET', urlDetalle + 'vista-previa-eliminacion/');
        if (!previa.ok) {
            w.UIManager?.notifyError(mensaje(previa));
            return false;
        }
        var respuesta = await w.Swal.fire({
            title: '¿Eliminar ' + (nombre || 'el registro') + '?',
            html: lista(previa.data),
            icon: 'warning',
            showCancelButton: true,
            confirmButtonColor: '#d33',
            confirmButtonText: 'Sí, eliminar todo',
            cancelButtonText: 'Cancelar',
            reverseButtons: true,
            focusCancel: true,
        });
        if (!respuesta.isConfirmed) return false;
        var borrado = await http.request('DELETE', urlDetalle);
        if (!borrado.ok) {
            w.UIManager?.notifyError(mensaje(borrado));
            return false;
        }
        w.UIManager?.notifySuccess('Eliminado: ' + borrado.data.total + ' registro(s).');
        return true;
    }

    w.Sintel.Core.Eliminacion = { confirmar: confirmar };
})(window);
