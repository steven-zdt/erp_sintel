/**
 * proveedores.api.js - Capa de Datos Proveedores v2.61
 * [INFO] Auditor ACE: Retorna siempre {ok, status, data} compatible con UIManager.
 */
(function (w) {
  'use strict';

  const API_URL = '/api/v1/proveedores/';

  /**
   * Normalización Zero Trust de Payloads
   */
  function normalizePayload(data) {
    const p = Object.assign({}, data || {});
    
    // Normalización de Identificación (SSoT: numero_documento)
    p.numero_documento = String(p.numero_documento || '').trim();
    
    // Normalización de booleanos
    ['responsable_iva', 'gran_contribuyente', 'autoretenedor', 'activo'].forEach(f => {
      if (p[f] !== undefined) {
        p[f] = (p[f] === true || p[f] === 'true' || p[f] === 'on' || p[f] === 1);
      }
    });

    return p;
  }

  const proveedoresAPI = {
    list: (params) => w.Sintel.Core.Http.request('GET', API_URL, params),
    get: (id) => w.Sintel.Core.Http.request('GET', `${API_URL}${id}/`),
    create: (data) => w.Sintel.Core.Http.request('POST', API_URL, normalizePayload(data)),
    // Alta desde el RUT leido (POST /api/v1/proveedores/desde-rut/): {datos, sobrescribir, ajustes, representante}
    createDesdeRut: (body) => w.Sintel.Core.Http.request('POST', `${API_URL}desde-rut/`, body),
    update: (id, data) => w.Sintel.Core.Http.request('PATCH', `${API_URL}${id}/`, normalizePayload(data)),
    delete: (id) => w.Sintel.Core.Http.request('DELETE', `${API_URL}${id}/`),
    // Importar/Exportar (PLAN_IMPORTAR_EXPORTAR_PROVEEDORES_EXCEL_CSV_LOOP.md)
    importExport: {
      preview:   `${API_URL}import/preview/`,
      validate:  `${API_URL}import/validate/`,
      commit:    `${API_URL}import/commit/`,
      detail:    (uuid) => `${API_URL}import/${uuid}/`,
      rows:      (uuid, status) => `${API_URL}import/${uuid}/rows/${status ? '?status=' + status : ''}`,
      plantilla: `${API_URL}import/plantilla/`,
      exportar:  `${API_URL}exportar/`,
    },
  };

  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  w.Sintel.Proveedores.API = proveedoresAPI;

})(window);
