/**
 * Mis solicitudes (G7-04 / D4): seguimiento de solo lectura de lo que el OPERADOR envio a
 * aprobacion. Los textos del servidor se escriben con textContent, nunca innerHTML.
 */
(function (w, d) {
    'use strict';

    var BADGE = {
        PENDIENTE: 'bg-warning bg-opacity-10 text-warning-emphasis border-warning border-opacity-25',
        APROBADA: 'bg-success bg-opacity-10 text-success border-success border-opacity-25',
        DEVUELTA_CORRECCION: 'bg-danger bg-opacity-10 text-danger border-danger border-opacity-25',
        CANCELADA: 'bg-dark bg-opacity-10 text-dark border-dark border-opacity-25'
    };

    function fmtValor(v) {
        var n = parseFloat(v);
        return isNaN(n) ? '' : '$ ' + n.toLocaleString('es-CO', { maximumFractionDigits: 0 });
    }

    function fmtFecha(iso) {
        if (!iso) return '';
        var f = new Date(iso);
        return isNaN(f) ? '' : f.toLocaleDateString('es-CO');
    }

    function celda(tr, texto, clase) {
        var td = d.createElement('td');
        td.textContent = texto || '';
        if (clase) td.className = clase;
        tr.appendChild(td);
        return td;
    }

    function pintar(filas) {
        var tbody = d.querySelector('#tabla-mis-solicitudes tbody');
        var vacio = d.getElementById('mis-solicitudes-vacio');
        if (!tbody) return;
        tbody.textContent = '';
        filas.forEach(function (s) {
            var tr = d.createElement('tr');
            celda(tr, s.tipo_documento_display);
            celda(tr, s.numero);
            celda(tr, fmtValor(s.valor), 'text-end');
            celda(tr, fmtFecha(s.fecha_envio));
            var td = d.createElement('td');
            var badge = d.createElement('span');
            badge.className = 'badge border ' + (BADGE[s.estado] || 'bg-secondary text-white');
            badge.textContent = s.estado_display;
            td.appendChild(badge);
            tr.appendChild(td);
            celda(tr, s.aprobador_nombre ? s.aprobador_nombre + (s.fecha_decision ? ' (' + fmtFecha(s.fecha_decision) + ')' : '') : '');
            celda(tr, s.comentario_devolucion);
            tbody.appendChild(tr);
        });
        if (vacio) vacio.hidden = filas.length > 0;
    }

    async function cargar() {
        var seccion = d.getElementById('mis-solicitudes-section');
        if (!seccion || !w.Sintel?.Approvals?.API?.misSolicitudes) return;
        try {
            pintar(await w.Sintel.Approvals.API.misSolicitudes());
            seccion.hidden = false;
        } catch (err) {
            console.error('[MisSolicitudes] Error cargando:', err);
        }
    }

    function setup() {
        var btn = d.getElementById('btn-refrescar-mis-solicitudes');
        if (btn && !btn.dataset.bound) {
            btn.dataset.bound = 'true';
            btn.addEventListener('click', cargar);
        }
        cargar();
    }

    if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', setup);
    else setup();

    d.body.addEventListener('tab-activated', function (evt) {
        if (evt?.detail?.tabName === 'dashboard') cargar();
    });
})(window, document);
