/**
 * Cartera por edades: cuanto debe cada cliente y desde cuando, a una fecha (offcanvas
 * #cartera-offcanvas-edades). Todo texto del servidor entra por textContent.
 */
(function(w, d) {
    'use strict';

    const URL_EDADES = '/api/v1/clientes/cartera/edades/';
    let datos = null;
    let pedido = 0; // solo se pinta la respuesta de la ultima fecha pedida

    const porId = (id) => d.getElementById(id);
    const numero = (v) => new Intl.NumberFormat('es-CO', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
        .format(Number(v || 0));
    const fecha = (iso) => String(iso || '').slice(0, 10).split('-').reverse().join('/');

    function el(tag, clase, texto, hijos = []) {
        const nodo = d.createElement(tag);
        if (clase) nodo.className = clase;
        if (texto != null) nodo.textContent = texto;
        hijos.forEach((h) => nodo.appendChild(h));
        return nodo;
    }

    function tabla(titulos, filas) {
        const celda = (tag, valor, i) => el(tag, i ? 'text-end text-nowrap' : '', valor);
        return el('div', 'table-responsive', null, [el('table', 'table table-sm align-middle small mb-2', null, [
            el('thead', '', null, [el('tr', '', null, titulos.map((t, i) => celda('th', t, i)))]),
            el('tbody', '', null, filas.map((f) => el('tr', '', null, f.map((v, i) => celda('td', v, i))))),
        ])]);
    }

    function pintar() {
        const caja = porId('cartera-edades-resultado');
        const nombres = Object.fromEntries(datos.tramos.map((t) => [t.clave, t.nombre]));
        const nodos = [el('p', 'small text-muted', datos.nota)];
        if (!datos.clientes.length) {
            nodos.push(el('div', 'alert alert-light border small', `Nadie debía nada al ${fecha(datos.corte)}.`));
        } else {
            nodos.push(el('p', 'fw-semibold mb-2',
                `Por cobrar ${numero(datos.total)} · vencido ${numero(datos.vencido)}`));
            nodos.push(tabla(['Atraso', 'Saldo', '%'],
                datos.tramos.map((t) => [t.nombre, numero(t.valor), numero(t.porcentaje)])));
            nodos.push(el('h3', 'h6 mt-3', 'Por cliente'));
            datos.clientes.forEach((c) => {
                const resumen = el('summary', 'small', null, [
                    el('strong', '', c.nombre),
                    d.createTextNode(` · ${numero(c.total)} (${numero(c.porcentaje)} % del total)`),
                ]);
                nodos.push(el('details', 'border rounded px-2 py-2 mb-2', null, [
                    resumen,
                    el('div', 'small text-muted my-1', `NIT ${c.nit}`),
                    tabla(['Factura', 'Vence', 'Días', 'Saldo'],
                        c.documentos.map((f) => [f.factura, fecha(f.vence), String(f.dias), numero(f.saldo)])),
                    el('div', 'small', datos.tramos.filter((t) => Number(c.tramos[t.clave]))
                        .map((t) => `${nombres[t.clave]}: ${numero(c.tramos[t.clave])}`).join(' · ')),
                ]));
            });
        }
        caja.replaceChildren(...nodos);
        porId('cartera-edades-csv').disabled = !datos.clientes.length;
    }

    async function cargar() {
        const caja = porId('cartera-edades-resultado');
        const corte = porId('cartera-edades-corte').value;
        const turno = ++pedido;
        datos = null;
        porId('cartera-edades-csv').disabled = true;
        caja.replaceChildren(el('div', 'text-muted small', 'Calculando…'));
        const res = await w.Sintel.Core.Http.get(corte ? `${URL_EDADES}?corte=${corte}` : URL_EDADES);
        if (turno !== pedido) return;
        if (!res.ok) {
            const detalle = res.data?.corte || res.data?.detail;
            caja.replaceChildren(el('div', 'alert alert-danger small',
                Array.isArray(detalle) ? detalle.join(' ') : detalle || 'No se pudo calcular la cartera por edades.'));
            return;
        }
        datos = res.data;
        porId('cartera-edades-corte').value = datos.corte;
        pintar();
    }

    function exportar() {
        if (!datos) return;
        // Un texto que empieza por =, +, - o @ se abriria como formula en la hoja de calculo.
        const texto = (v) => {
            const s = String(v ?? '');
            return `"${(/^[=+\-@]/.test(s) ? "'" + s : s).replace(/"/g, '""')}"`;
        };
        const nombres = Object.fromEntries(datos.tramos.map((t) => [t.clave, t.nombre]));
        const lineas = [['Cliente', 'NIT', 'Factura', 'Emisión', 'Vence', 'Días', 'Tramo', 'Saldo'].join(';')];
        datos.clientes.forEach((c) => c.documentos.forEach((f) => lineas.push([
            texto(c.nombre), texto(c.nit), texto(f.factura), f.emision, f.vence, f.dias, texto(nombres[f.tramo]),
            f.saldo,
        ].join(';'))));
        const enlace = d.createElement('a');
        enlace.href = URL.createObjectURL(new Blob(['\ufeff' + lineas.join('\r\n')], { type: 'text/csv' }));
        enlace.download = `cartera_por_edades_${datos.corte}.csv`;
        enlace.click();
        setTimeout(() => URL.revokeObjectURL(enlace.href), 1000);
    }

    d.addEventListener('click', (e) => {
        if (e.target.closest('#cartera-edades-csv')) { exportar(); return; }
        if (!e.target.closest('#cartera-btn-edades')) return;
        const panel = porId('cartera-offcanvas-edades');
        const hoy = new Date();
        porId('cartera-edades-corte').max = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, '0')}-`
            + String(hoy.getDate()).padStart(2, '0');
        if (w.UIManager?.handleOffcanvas) w.UIManager.handleOffcanvas(panel, 'show');
        else w.bootstrap.Offcanvas.getOrCreateInstance(panel).show();
        cargar();
    });

    d.addEventListener('change', (e) => {
        if (e.target.id === 'cartera-edades-corte') cargar();
    });
})(window, document);
