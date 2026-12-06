// @ts-nocheck
/**
 * Prima de servicios - boton «Calcular prima de servicios» de la nomina del empleado.
 * Abre el offcanvas (HTML del servidor), calcula en vivo con la plantilla + ajustes manuales y guarda
 * la prima, sumandola a la nomina escogida («por liquidar»).
 * Namespace: window.Sintel.Empleados.PrimaServicios
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const MOD = '[PrimaServicios]';
    const API = '/api/v1/empleados/liquidaciones-prestaciones/prima-servicios/';
    const CONTAINER_ID = 'offcanvas-container-prima';
    const OC_ID = 'offcanvas-prima-servicios';

    const COP = (v) => new Intl.NumberFormat('es-CO', {
        style: 'currency', currency: 'COP', minimumFractionDigits: 0, maximumFractionDigits: 0,
    }).format(parseFloat(v) || 0);

    function aviso(texto, tipo) {
        const el = d.getElementById('prima-feedback');
        if (!el) return;
        el.textContent = texto || '';
        el.className = 'alert alert-' + (tipo || 'danger') + (texto ? '' : ' d-none');
    }

    function detalleError(res) {
        const data = res && res.data;
        if (!data) return 'No fue posible completar la operación.';
        if (typeof data === 'string') return data;
        const partes = [];
        Object.keys(data).forEach((k) => {
            const v = data[k];
            partes.push(Array.isArray(v) ? v.join(' ') : (typeof v === 'object' ? JSON.stringify(v) : String(v)));
        });
        return partes.join(' ') || 'No fue posible completar la operación.';
    }

    function cuerpo(oc) {
        const datos = { empleado_uuid: oc.dataset.empleadoUuid, contrato_uuid: oc.dataset.contratoUuid };
        oc.querySelectorAll('#prima-form input[name], #prima-form select[name]').forEach((el) => {
            if (el.value !== '') datos[el.name] = el.value;
        });
        return datos;
    }

    function pintarResultado(r) {
        const caja = d.getElementById('prima-resultado');
        if (!caja) return;
        caja.textContent = '';
        const legal = r.detalle && r.detalle.prima_legal;
        const extra = r.detalle && r.detalle.prima_extralegal;

        const total = d.createElement('div');
        total.className = 'd-flex align-items-baseline justify-content-between border rounded p-3 mb-2 bg-white';
        const t1 = d.createElement('div');
        t1.innerHTML = '<div class="text-muted small">Prima a pagar</div>';
        const t2 = d.createElement('div');
        t2.className = 'fs-3 fw-bold text-success';
        t2.textContent = COP(r.valor_prima);
        total.append(t1, t2);
        caja.appendChild(total);

        const resumen = d.createElement('div');
        resumen.className = 'small text-muted mb-2';
        resumen.textContent = r.dias + ' días (desde ' + (r.fecha_inicio || '—') + ' hasta ' + r.fecha_corte + ')'
            + ' · prima legal ' + COP(legal) + (parseFloat(extra) > 0 ? ' · prima extralegal ' + COP(extra) : '');
        caja.appendChild(resumen);

        // «Total a pagar» repite el recuadro de arriba: solo se listan los pasos de la prima.
        const pasos = (r.pasos || []).filter((p) => !/^total/i.test(p.concepto));
        if (pasos.length) {
            const tabla = d.createElement('table');
            tabla.className = 'table table-sm table-borderless small mb-0';
            const tb = d.createElement('tbody');
            pasos.forEach((p) => {
                const tr = d.createElement('tr');
                const a = d.createElement('td'); a.textContent = p.concepto;
                const b = d.createElement('td'); b.className = 'text-muted'; b.textContent = p.formula;
                const c = d.createElement('td'); c.className = 'text-end fw-semibold'; c.textContent = COP(p.valor);
                tr.append(a, b, c);
                tb.appendChild(tr);
            });
            tabla.appendChild(tb);
            caja.appendChild(tabla);
        }
    }

    async function calcular(oc) {
        aviso('');
        const caja = d.getElementById('prima-resultado');
        const datos = cuerpo(oc);
        if (!datos.fecha_corte) {
            if (caja) caja.textContent = 'Escoja la fecha de corte.';
            return null;
        }
        const res = await w.Sintel.Core.Http.request('POST', API + 'calcular/', datos);
        if (!res.ok) {
            if (caja) caja.textContent = '';
            aviso(detalleError(res));
            return null;
        }
        pintarResultado(res.data);
        return res.data;
    }

    async function guardar(oc) {
        const resultado = await calcular(oc);
        if (!resultado) return;
        const datos = cuerpo(oc);
        const nomina = d.getElementById('prima-nomina');
        if (nomina && nomina.value) datos.devengo_uuid = nomina.value;
        const btn = d.getElementById('prima-btn-guardar');
        if (btn) btn.disabled = true;
        const res = await w.Sintel.Core.Http.request('POST', API + 'generar/', datos);
        if (btn) btn.disabled = false;
        if (!res.ok) {
            aviso(detalleError(res));
            return;
        }
        const enNomina = res.data.en_nomina;
        const msg = 'Prima guardada: ' + COP(res.data.valor_total) + (enNomina ? '. ' + enNomina + '.' : '. Queda pendiente de sumar a una nómina.');
        if (w.UIManager && w.UIManager.notifySuccess) w.UIManager.notifySuccess(msg);
        w.dispatchEvent(new CustomEvent('nomina-actualizada'));
        if (typeof w.refreshNominasTable === 'function') w.refreshNominasTable();
        const inst = w.bootstrap && w.bootstrap.Offcanvas.getInstance(oc);
        if (inst) inst.hide();
    }

    function configurar(oc) {
        if (oc.dataset.primaConfigurado) return;
        oc.dataset.primaConfigurado = '1';
        let temporizador = null;
        const pronto = () => { clearTimeout(temporizador); temporizador = setTimeout(() => calcular(oc), 350); };

        const semestre = d.getElementById('prima-semestre');
        const fecha = d.getElementById('prima-fecha-corte');
        if (semestre && fecha) {
            semestre.addEventListener('change', () => {
                if (semestre.value) fecha.value = semestre.value;
                const opt = semestre.selectedOptions[0];
                if (opt && opt.dataset.liquidado === '1') {
                    aviso('A este semestre ya se le liquidó prima: el cálculo solo traerá los días que falten.', 'warning');
                } else { aviso(''); }
                calcular(oc);
            });
            fecha.addEventListener('change', () => calcular(oc));
        }
        oc.querySelectorAll('#prima-manual input').forEach((el) => el.addEventListener('input', pronto));
        const bc = d.getElementById('prima-btn-calcular');
        const bg = d.getElementById('prima-btn-guardar');
        if (bc) bc.addEventListener('click', () => calcular(oc));
        if (bg) bg.addEventListener('click', () => guardar(oc));
        calcular(oc);
    }

    function open(empleadoUuid) {
        if (!empleadoUuid) return;
        let cont = d.getElementById(CONTAINER_ID);
        if (!cont) {
            cont = d.createElement('div');
            cont.id = CONTAINER_ID;
            d.body.appendChild(cont);
        }
        htmx.ajax('GET', API + 'render-offcanvas/?empleado_uuid=' + encodeURIComponent(empleadoUuid),
            { target: '#' + CONTAINER_ID, swap: 'innerHTML' });
    }

    if (!d.body.dataset.primaServiciosInit) {
        d.body.dataset.primaServiciosInit = 'true';
        d.body.addEventListener('htmx:afterSettle', function (evt) {
            const target = evt.detail && evt.detail.target;
            if (!target || target.id !== CONTAINER_ID) return;
            const oc = target.querySelector('#' + OC_ID);
            if (!oc) return;
            w.Sintel.Core.mostrarOffcanvasSeguro(oc);
            configurar(oc);
        });
        // Boton «Calcular prima de servicios» (delegado: vive en el historial de nominas del empleado).
        d.addEventListener('click', function (e) {
            const b = e.target.closest('[data-prima-servicios]');
            if (b) { e.preventDefault(); open(b.getAttribute('data-prima-servicios')); }
        });
    }

    w.Sintel.Empleados.PrimaServicios = { open };
    console.log(MOD + ' listo');
})(window, document);
