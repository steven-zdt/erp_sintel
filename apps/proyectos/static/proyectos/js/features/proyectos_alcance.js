/**
 * Ficha de alcance de la Fase 1 (PLAN_ALCANCE_PROYECTO_ERP_SINTEL).
 * Solo transporta datos: las reglas (obligatorios, catalogos, versiones) viven en el backend.
 *  - preparar(form, formData): sincroniza las listas de casillas con su campo JSON y, con el
 *    alcance confirmado, retira la ficha del guardado normal (los cambios van por alcance-cambio/).
 *  - Registro de cambio: POST /api/v1/proyectos/{uuid}/alcance-cambio/ con tipo, motivo y referencia.
 */
(function (w, d) {
    'use strict';
    const MOD = '[ProyectosAlcance]';
    const API = '/api/v1/proyectos/';

    function sincronizarListas(root) {
        root.querySelectorAll('[data-lista-json]').forEach((grupo) => {
            const hidden = grupo.querySelector('input[type="hidden"]');
            if (!hidden) return;
            const valores = Array.from(grupo.querySelectorAll('input[type="checkbox"]:checked')).map((c) => c.value);
            hidden.value = JSON.stringify(valores);
        });
    }

    function camposFicha() {
        return Array.from(d.querySelectorAll('#pry-alcance-ficha [name]')).map((el) => el.name);
    }

    function preparar(form, formData) {
        const wrap = form.querySelector('#pry-alcance-ficha-wrap');
        if (!wrap) return;
        sincronizarListas(wrap);
        if (wrap.dataset.confirmado === '1') {
            // Confirmado: el guardado normal no toca el alcance (el backend lo rechazaria).
            camposFicha().forEach((n) => formData.delete(n));
            return;
        }
        // Las listas vacias se envian como [] (el limpiador de campos vacios no las quita).
        wrap.querySelectorAll('[data-lista-json] input[type="hidden"]').forEach((h) => formData.set(h.name, h.value));
    }

    function valoresFicha(wrap) {
        sincronizarListas(wrap);
        const datos = {};
        wrap.querySelectorAll('#pry-alcance-ficha [name]').forEach((el) => {
            let v = el.value;
            if (el.dataset && el.closest('[data-lista-json]')) v = JSON.parse(v || '[]');
            else if (v === 'true') v = true;
            else if (v === 'false') v = false;
            else if (v === '') v = (el.type === 'number' || el.type === 'time' || el.type === 'date' || el.name === 'requiere_permisos_especiales') ? null : '';
            datos[el.name] = v;
        });
        return datos;
    }

    function mensaje(texto, error) {
        const el = d.querySelector('#pry-alcance-cambio-msg');
        if (!el) return;
        el.textContent = texto;
        el.className = 'small ' + (error ? 'text-danger' : 'text-success');
    }

    function textoError(res) {
        const data = res.data || {};
        const partes = [];
        if (data.detail) partes.push(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail));
        Object.keys(data).filter((k) => k !== 'detail' && k !== 'error').forEach((k) => {
            const v = data[k];
            partes.push(`${k}: ${Array.isArray(v) ? v.join(' ') : v}`);
        });
        return partes.join(' · ') || 'No se pudo registrar el cambio.';
    }

    async function guardarCambio(wrap) {
        const uuid = wrap.dataset.uuid;
        const body = valoresFicha(wrap);
        // Solo los campos de la ficha; las fechas de inicio no se tocan desde aqui.
        body.tipo_cambio = d.querySelector('#pry-alc-tipo-cambio').value;
        body.motivo = d.querySelector('#pry-alc-motivo').value.trim();
        body.referencia_aprobacion = d.querySelector('#pry-alc-referencia').value.trim();
        const res = await w.Sintel.Core.Http.request('POST', `${API}${uuid}/alcance-cambio/`, body);
        if (!res.ok) {
            mensaje(textoError(res), true);
            return;
        }
        mensaje(`Cambio registrado: versión ${res.data.version}.`, false);
        const ver = d.querySelector('#pry-alcance-version');
        if (ver) ver.textContent = res.data.version;
        d.querySelector('#pry-alcance-ficha').disabled = true;
        d.querySelector('#pry-alcance-cambio').classList.add('d-none');
        d.querySelector('#pry-alc-motivo').value = '';
        d.querySelector('#pry-alc-referencia').value = '';
        const lista = d.querySelector('#pry-alcance-historial-lista');
        if (lista) {
            const li = d.createElement('li');
            li.className = 'mb-1';
            li.textContent = `v${res.data.version} · ${res.data.tipo_cambio} — ${res.data.motivo}`;
            lista.prepend(li);
        }
    }

    function init() {
        const wrap = d.querySelector('#pry-alcance-ficha-wrap');
        if (!wrap || wrap.dataset.alcanceInit) return;
        wrap.dataset.alcanceInit = '1';
        const panel = d.querySelector('#pry-alcance-cambio');
        const ficha = d.querySelector('#pry-alcance-ficha');
        d.querySelector('#pry-alcance-btn-cambiar')?.addEventListener('click', () => {
            ficha.disabled = false;
            panel.classList.remove('d-none');
        });
        d.querySelector('#pry-alcance-btn-cancelar')?.addEventListener('click', () => {
            ficha.disabled = true;
            panel.classList.add('d-none');
        });
        d.querySelector('#pry-alcance-btn-guardar-cambio')?.addEventListener('click', () => guardarCambio(wrap));
    }

    w.Sintel = w.Sintel || {};
    w.Sintel.ProyectosAlcance = { preparar, init };
    d.addEventListener('shown.bs.offcanvas', init);
    d.addEventListener('htmx:afterSwap', init);
    console.debug(`${MOD} listo`);
})(window, document);
