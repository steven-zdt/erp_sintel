/**
 * activos_ficha.js - Ficha contable de un activo fijo (la API vive en Contabilidad).
 * El formulario lo entrega el servidor; aqui solo se abre y se guarda.
 */
(function (w, d) {
    'use strict';

    const MOD = '[activos.ficha]';
    const API = '/api/v1/contabilidad/activos-fijos';
    // Vacio en estos campos significa "sin registrar" (null), no cero.
    const OPCIONALES = ['vida_util_meses', 'valor_residual', 'fecha_inicio_depreciacion'];
    let _guardando = false;

    async function abrir(uuid) {
        await w.htmx.ajax('GET', `${API}/${encodeURIComponent(uuid)}/render-offcanvas/ficha/`, {
            target: '#offcanvas-container-activos',
            swap: 'innerHTML'
        });
        const el = d.getElementById('offcanvas-ficha-activo');
        if (el) {
            w.Sintel?.Core?.mostrarOffcanvasSeguro(el);
        } else {
            w.SintelFeedback?.error('No se pudo abrir la ficha del activo');
        }
    }

    function datos(form) {
        const payload = {};
        form.querySelectorAll('input[name], select[name]').forEach(function (campo) {
            if (campo.type === 'checkbox') {
                payload[campo.name] = campo.checked;
            } else {
                const valor = campo.value.trim();
                payload[campo.name] = valor === '' && OPCIONALES.includes(campo.name) ? null : valor;
            }
        });
        return payload;
    }

    async function guardar(boton) {
        const form = boton.closest('form');
        if (!form || _guardando) return;
        _guardando = true;
        boton.disabled = true;
        const feedback = d.getElementById('ficha-activo-feedback');
        feedback?.classList.add('d-none');
        try {
            const res = await w.Sintel.Core.Http.put(`${API}/${form.dataset.uuid}/`, datos(form));
            if (!res.ok) {
                w.UIManager?.handleError(res, MOD, {
                    modalSelector: '#offcanvas-ficha-activo',
                    errorContainerSelector: '#ficha-activo-feedback'
                });
                return;
            }
            w.SintelFeedback?.success('Ficha guardada');
            const el = d.getElementById('offcanvas-ficha-activo');
            if (el) w.bootstrap?.Offcanvas.getInstance(el)?.hide();
        } finally {
            _guardando = false;
            boton.disabled = false;
        }
    }

    d.body.addEventListener('click', function (e) {
        const abrirBtn = e.target.closest('.btn-ficha-activo');
        if (abrirBtn) {
            e.preventDefault();
            abrir(abrirBtn.dataset.uuid);
            return;
        }
        const guardarBtn = e.target.closest('#ficha-activo-guardar');
        if (guardarBtn) {
            e.preventDefault();
            guardar(guardarBtn);
        }
    });
})(window, document);
