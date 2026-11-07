/**
 * Approvals API - SSoT de URLs y endpoints del Centro de Aprobaciones.
 *
 * Namespace: window.Sintel.Approvals.API
 * Mismo patron que compras.api.js (Http centralizado, nunca fetch directo).
 */
(function() {
    'use strict';

    window.Sintel = window.Sintel || {};
    window.Sintel.Approvals = window.Sintel.Approvals || {};

    const API_ROOT = '/api/v1/dashboard/aprobaciones/';

    async function _fetch(method, url, data) {
        const res = await window.Sintel.Core.Http.request(method, url, data);
        if (!res.ok) {
            const error = new Error(`[Approvals.API] ${method} ${url} -> ${res.status}`);
            error.status = res.status;
            error.data = res.data || { detail: `HTTP ${res.status}` };
            throw error;
        }
        if (res.status === 204) return { success: true };
        return res.data;
    }

    const API = {
        list: API_ROOT,
        dtUrl: `${API_ROOT}dt/`,
        detail: (uuid) => `${API_ROOT}${uuid}/`,
        resumen: () => _fetch('GET', `${API_ROOT}resumen/`),
        // G7-04: lo que el propio usuario envio a aprobacion (solo lectura, cualquier rol).
        misSolicitudes: () => _fetch('GET', '/api/v1/dashboard/mis-solicitudes/'),
        trazabilidad: (uuid) => _fetch('GET', `${API_ROOT}${uuid}/trazabilidad/`),
        aprobar: (uuid, observacion) => _fetch('POST', `${API_ROOT}${uuid}/aprobar/`, { observacion: observacion || '' }),
        devolverCorreccion: (uuid, comentario) => _fetch('POST', `${API_ROOT}${uuid}/devolver-correccion/`, { comentario: comentario }),
    };

    window.Sintel.Approvals.API = API;

})();
