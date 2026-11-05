  /**
   * facturas.api.js - Wrapper de API Facturas v2.61.2
   * [INFO] Aislamiento Gradual: Capa de Datos - Retorna siempre {ok, status, data}
   * 
   * Consume exclusivamente DRF endpoints:
   * - GET /api/v1/facturas/ (listar con filtros)
   * - GET /api/v1/facturas/{id}/ (detalle)
   * - GET /api/v1/facturas/summary/ (resumen financiero)
   * - POST /api/v1/facturas/upload-ubl/?preview=true|false&async=false (subida XML UBL)
   *   [INFO] v2.61.2: Soporta batch processing con files[] (múltiples archivos)
   *   [INFO] v2.61.2: Si > 10 archivos, delega automáticamente a Celery (retorna 202 con task_id)
   * - GET /api/v1/facturas/{id}/xml/ (ver XML)
   * - DELETE /api/v1/facturas/{id}/ (eliminar factura)
   * - POST /api/v1/facturas/create-from-dto/ (persistir desde DTO, opcional)
   * - GET /api/v1/facturas/ingest/{task_id}/status/ (consultar estado de batch upload)
   * 
   * [INFO] v2.61.2: OPTIMIZACIONES:
   * - Batch processing: upload-ubl soporta files[] (múltiples archivos)
   * - Pre-validación de idempotencia: extrae CUFE/CUDE con regex antes del parsing completo
   * - Delegación automática a Celery: si > 10 archivos, procesa asíncronamente
   * - Silent Success: actualiza FacturaAnexos si XML nuevo es más completo
   */

(function() {
  'use strict';

  // F32.7: Asegurar que Sintel.Core.Http este disponible (antes: window.http,
  // ver F32_7_TRANSPORT_CONSOLIDATION_AUDIT.md).
  if (!window.Sintel || !window.Sintel.Core || !window.Sintel.Core.Http) {
    console.error('[facturas.api] Sintel.Core.Http no esta disponible. Cargar core-http.js primero.');
    return;
  }
  const Http = window.Sintel.Core.Http;

  const API_BASE = '/api/v1';
  // [INFO] v2.61.2: Base URL directa para facturas (Gateway Directo)
  const FACTURAS_API_BASE = '/api/v1/facturas';

  /**
   * Lista facturas con filtros
   * ⚠️ v2.61.1: Actualizado para usar Core API facade
   * @param {Object} params - Parámetros de filtro
   * @param {string} [params.naturaleza] - VENTA o COMPRA
   * @param {string} [params.nit] - NIT de emisor o receptor
   * @param {string} [params.fecha_emision__date__gte] - Fecha desde (YYYY-MM-DD)
   * @param {string} [params.fecha_emision__date__lte] - Fecha hasta (YYYY-MM-DD)
   * @param {string} [params.search] - Búsqueda general
   * @param {string} [params.ordering] - Ordenamiento
   * @param {number} [params.page] - Página (si hay paginación)
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function listFacturas(params = {}) {
    const queryParams = new URLSearchParams();
    Object.keys(params).forEach(key => {
      if (params[key] !== null && params[key] !== undefined && params[key] !== '') {
        queryParams.append(key, params[key]);
      }
    });
    
    // ⚠️ v2.61.1: Usar Core API facade
    const url = queryParams.toString() 
      ? `${FACTURAS_API_BASE}/?${queryParams.toString()}`
      : `${FACTURAS_API_BASE}/`;
    
    return await Http.request('GET', url);
  }

  /**
   * Obtiene detalle de una factura
   * ⚠️ v2.61.1: Actualizado para usar Core API facade
   * @param {number} id - ID de la factura
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function getFactura(id) {
    // ⚠️ v2.61.1: Usar Core API facade
    return await Http.request('GET', `${FACTURAS_API_BASE}/${id}/`);
  }

  /**
   * Sube un documento XML al endpoint universal (parse-only)
   * ⚠️ v2.61.2: Actualizado para usar Core API facade de facturas con soporte de batch processing
   * @param {File|FormData|File[]} fileOrFormDataOrFiles - Archivo, FormData o array de archivos
   * @param {boolean} preview - Si true, solo parsea (no persiste)
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   * 
   * ⚠️ v2.61.2: BATCH PROCESSING:
   * - Si se proporciona un array de File, se envía como files[] para batch processing
   * - Si hay > 10 archivos, el servidor delega automáticamente a Celery (retorna 202 con task_id)
   * - Para consultar estado de batch > 10 archivos, use getBatchUploadStatus(task_id)
   */
  async function uploadDocumento(fileOrFormDataOrFiles, preview = true) {
    let formData;
    
    if (fileOrFormDataOrFiles instanceof FormData) {
      formData = fileOrFormDataOrFiles;
    } else if (Array.isArray(fileOrFormDataOrFiles)) {
      // ⚠️ v2.61.2: BATCH PROCESSING - Múltiples archivos
      formData = new FormData();
      fileOrFormDataOrFiles.forEach((file) => {
        if (file instanceof File) {
          formData.append('files[]', file);
        }
      });
    } else if (fileOrFormDataOrFiles instanceof File) {
      formData = new FormData();
      formData.append('file', fileOrFormDataOrFiles);
    } else {
      throw new Error('Debe proporcionar un File, FormData o array de Files');
    }

    // ⚠️ v2.61.2: Usar Core API facade - endpoint upload-ubl de facturas
    // Soporta batch processing: files[] para múltiples archivos
    const url = `${FACTURAS_API_BASE}/upload-ubl/?preview=${preview ? 'true' : 'false'}&async=false`;
    return await Http.request('POST', url, formData);
  }

  /**
   * Consulta el estado de una tarea de batch upload
   * ⚠️ v2.61.2: Nueva función para consultar estado de procesamiento asíncrono
   * @param {string} taskId - ID de la tarea Celery retornado por uploadDocumento cuando hay > 10 archivos
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   * 
   * Retorna:
   * - state: PENDING | STARTED | SUCCESS | FAILURE | UNKNOWN
   * - result: resumen con {"creados": X, "duplicados": Y, "errores": Z, "resultados": [...]} si SUCCESS
   */
  async function getBatchUploadStatus(taskId) {
    if (!taskId) {
      throw new Error('taskId es requerido');
    }
    // ⚠️ v2.61.2: Usar Core API facade - endpoint ingest status
    return await Http.request('GET', `${FACTURAS_API_BASE}/ingest/${taskId}/status/`);
  }

  /**
   * [LOOP 13] Sube un listado DIAN (CSV/XLS/XLSX) para previsualizacion.
   * No persiste ninguna Factura -- solo parsea y crea el expediente
   * (FacturaImportBatch) en estado PREVIEW. Flujo completo: preview ->
   * validate -> commit. NUNCA se mezcla con uploadDocumento() (XML/PDF).
   * @param {File} file - Archivo .csv, .xls o .xlsx
   * @param {string} [sheetName] - Hoja a usar si es Excel con varias hojas
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function importListPreview(file, sheetName) {
    if (!(file instanceof File)) {
      throw new Error('Debe proporcionar un File');
    }
    const formData = new FormData();
    formData.append('file', file);
    if (sheetName) {
      formData.append('sheet_name', sheetName);
    }
    return await Http.request('POST', `${FACTURAS_API_BASE}/import-list/preview/`, formData);
  }

  /**
   * [LOOP 13] Corre matching + deteccion de duplicados sobre un lote ya
   * previsualizado. No crea Facturas. Puede responder 202 (queued) si el
   * lote supera el umbral async -- en ese caso, usar importListDetail()
   * para hacer polling del progreso.
   * @param {string} batchUuid
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function importListValidate(batchUuid) {
    return await Http.request('POST', `${FACTURAS_API_BASE}/import-list/validate/`, { batch_uuid: batchUuid });
  }

  /**
   * [LOOP 13] Confirma la importacion -- unico paso que puede crear
   * Facturas reales (solo para filas con evidencia suficiente). El lote
   * debe estar READY (ya validado). Puede responder 202 (queued).
   * @param {string} batchUuid
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function importListCommit(batchUuid) {
    return await Http.request('POST', `${FACTURAS_API_BASE}/import-list/commit/`, { batch_uuid: batchUuid });
  }

  /**
   * [LOOP 13] Consulta estado + contadores de progreso de un lote de
   * importacion de listado DIAN. Usar para polling cuando el lote fue
   * delegado a Celery (respuesta 202 de validate/commit).
   * @param {string} batchUuid
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function importListDetail(batchUuid) {
    return await Http.request('GET', `${FACTURAS_API_BASE}/import-list/${encodeURIComponent(batchUuid)}/`);
  }

  /**
   * [LOOP 13] Lista las filas de un lote de importacion, con su estado de
   * matching/validacion individual (coincidencias, duplicados, pendientes,
   * errores).
   * @param {string} batchUuid
   * @param {Object} [params] - {status, page}
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function importListRows(batchUuid, params = {}) {
    const queryParams = new URLSearchParams();
    Object.keys(params).forEach((key) => {
      if (params[key] !== null && params[key] !== undefined && params[key] !== '') {
        queryParams.append(key, params[key]);
      }
    });
    const qs = queryParams.toString() ? `?${queryParams.toString()}` : '';
    return await Http.request('GET', `${FACTURAS_API_BASE}/import-list/${encodeURIComponent(batchUuid)}/rows/${qs}`);
  }

  /**
   * Obtiene el XML de una factura
   * ⚠️ v2.61.1: Actualizado para usar Core API facade de facturas
   * @param {number} facturaId - ID de la factura
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function getDocumentXML(facturaId) {
    // ⚠️ v2.61.1: Usar Core API facade - endpoint xml de facturas
    // El endpoint puede retornar XML directo o JSON con campo xml
    const response = await fetch(`${FACTURAS_API_BASE}/${facturaId}/xml/`, {
      method: 'GET',
      headers: {
        'Accept': 'application/xml, application/json, text/xml',
        'X-CSRFToken': Http.csrf() || '',
      },
      credentials: 'same-origin',
    });

    const contentType = response.headers.get('content-type') || '';
    let data = null;
    
    if (contentType.includes('application/xml') || contentType.includes('text/xml')) {
      const text = await response.text();
      return { ok: response.ok, status: response.status, data: { xml: text } };
    } else {
      const text = await response.text();
      // ⚠️ v2.60: Simplificar try/catch
      try {
        data = JSON.parse(text);
      } catch {
        data = { xml: text };
      }
    }

    return { ok: response.ok, status: response.status, data };
  }

  /**
   * Obtiene resumen financiero (ventas/compras)
   * ⚠️ v2.61.1: Actualizado para usar Core API facade
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function getSummary() {
    // ⚠️ v2.61.1: Usar Core API facade
    return await Http.request('GET', `${FACTURAS_API_BASE}/summary/`);
  }

  /**
   * Elimina una factura
   * ⚠️ v2.61.1: Actualizado para usar Core API facade
   * @param {number} id - ID de la factura
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function deleteFactura(id) {
    // ⚠️ v2.61.1: Usar Core API facade
    return await Http.request('DELETE', `${FACTURAS_API_BASE}/${id}/`);
  }

  /**
   * Registra un abono parcial sobre esta factura.
   * POST /api/v1/facturas/{uuid}/abonar/ -- FacturaViewSet.abonar() (SSoT de
   * pago: FacturaBusinessService.registrar_abono()). Existia a nivel de API
   * sin boton que lo disparara (AUDITORIA_DOMINIOS_FACTURACION.md opcion C) --
   * usado desde Compras (2026-11-05) para gestionar el pago de una factura de
   * compra directo desde su propio registro, sin pasar por una Orden.
   * @param {string} uuid
   * @param {string|number} monto
   * @param {string} [observaciones]
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function abonarFactura(uuid, monto, observaciones) {
    return await Http.request('POST', `${FACTURAS_API_BASE}/${uuid}/abonar/`, {
      monto,
      observaciones: observaciones || '',
    });
  }

  /**
   * Liquida el saldo restante de esta factura de una sola vez.
   * POST /api/v1/facturas/{uuid}/pagar-completamente/
   * @param {string} uuid
   * @param {string} [observaciones]
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function pagarCompletamenteFactura(uuid, observaciones) {
    return await Http.request('POST', `${FACTURAS_API_BASE}/${uuid}/pagar-completamente/`, {
      observaciones: observaciones || '',
    });
  }

  /**
   * Elimina una factura (alias de deleteFactura para compatibilidad)
   * ⚠️ v2.61.1: DEPRECATED - Usar deleteFactura() en su lugar
   * @param {number} facturaId - ID de la factura
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function deleteDocument(facturaId) {
    // ⚠️ v2.61.1: Redirigir a deleteFactura
    return await deleteFactura(facturaId);
  }

  /**
   * Crea una factura desde DTO (persistencia en app)
   * ⚠️ v2.61.1: Actualizado para usar Core API facade
   * ⚠️ v2.60: Soporta file_bytes y file_type para anexos (XML/PDF)
   * @param {Object} dto - DTO del documento parseado
   * @param {boolean} persistAnexos - Si true, persiste anexos también
   * @param {string} [fileBytesB64] - Archivo codificado en base64 (opcional)
   * @param {string} [fileType] - Tipo de archivo ('xml' o 'pdf', default: 'xml')
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function createFacturaFromDTO(dto, persistAnexos = true, fileBytesB64 = null, fileType = 'xml') {
    const payload = {
      dto: dto,
      persist_anexos: persistAnexos,
    };
    
    // ⚠️ v2.60: Incluir file_bytes y file_type si están disponibles
    if (fileBytesB64) {
      payload.file_content_bytes = fileBytesB64;
      payload.file_type = fileType;
    }
    
    // ⚠️ v2.61.1: Usar Core API facade
    return await Http.request('POST', `${FACTURAS_API_BASE}/create-from-dto/`, payload);
  }

  /**
   * Encola una ejecucion asincrona (Celery) de ingesta de correo -> Document Intake Service.
   * ⚠️ MAIL-18 BUGFIX: apuntaba a /api/v1/core/maildigester/run/, un endpoint que nunca
   * llego a existir (comentado "No existe" en apps/core/api/urls.py) -- 404 garantizado.
   * El endpoint real, vivo, es POST /api/v1/facturas/ingesta-correo/run/.
   * @param {string} configId - uuid de la configuración de buzón
   * @param {number} limitMessages - Límite de mensajes a procesar (default: 50)
   * @param {string|null} dateFrom - Fecha inicial ISO "YYYY-MM-DD" (opcional -- rango de fechas)
   * @param {string|null} dateTo - Fecha final ISO "YYYY-MM-DD" (opcional -- rango de fechas)
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function syncMailbox(configId, limitMessages = 50, dateFrom = null, dateTo = null) {
    return await Http.request('POST', `${API_BASE}/facturas/ingesta-correo/run/`, {
      config_uuid: configId,
      limit_messages: limitMessages,
      date_from: dateFrom,
      date_to: dateTo,
    });
  }

  /**
   * Lista configuraciones activas de buzones de correo.
   * ⚠️ Endpoint real de MailInboxConfig (empresa), no el "core/maildigester" comentado.
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function listMailConfigs() {
    return await Http.request('GET', `${API_BASE}/empresas/mail-inbox-config/?is_active=true&page_size=100`);
  }

  /**
   * Lista ejecuciones recientes de sincronización de correo (MailIngestionRun).
   * ⚠️ MAIL-18 BUGFIX: mismo problema que syncMailbox() -- apuntaba a un endpoint
   * "core/maildigester/runs/" nunca implementado. El real es
   * GET /api/v1/facturas/ingesta-correo/runs/.
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function listMailRuns() {
    return await Http.request('GET', `${API_BASE}/facturas/ingesta-correo/runs/`);
  }

  /**
   * PDF de factura/nota que llegaron al correo sin su XML (nunca crean una factura,
   * solo se listan para pedirle el XML real al emisor). GET ingesta-correo/pdf-sin-xml/,
   * config_uuid del buzon es obligatorio.
   * @param {string} configId - uuid de MailInboxConfig
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function listPdfSinXml(configId) {
    return await Http.request(
      'GET',
      `${API_BASE}/facturas/ingesta-correo/pdf-sin-xml/?config_uuid=${encodeURIComponent(configId)}&page_size=200`
    );
  }

  /**
   * MAIL-18: detalle por documento de una ejecucion de ingesta (DocumentProcessing).
   * @param {string} runId - uuid de MailIngestionRun
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function listRunDocuments(runId) {
    return await Http.request('GET', `${API_BASE}/facturas/ingesta-correo/runs/${runId}/documents/`);
  }

  /**
   * Inicia una busqueda por rango de fechas (staging de candidatos, async).
   * ⚠️ DISTINTO de syncMailbox(): esa encola el flujo que auto-importa todo
   * sin revision ("Procesar Bandeja Completa"). Esta encola una busqueda que
   * NUNCA persiste Facturas directamente -- solo deja candidatos listos para
   * seleccion manual. date_from/date_to son obligatorios aqui.
   * @param {string} configId - uuid de la configuración de buzón
   * @param {string} dateFrom - Fecha inicial ISO "YYYY-MM-DD"
   * @param {string} dateTo - Fecha final ISO "YYYY-MM-DD"
   * @param {number} limitMessages - Tamaño de lote interno (default: 50)
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function searchMailCandidates(configId, dateFrom, dateTo, limitMessages = 50, afterUid = null) {
    const body = {
      config_uuid: configId,
      date_from: dateFrom,
      date_to: dateTo,
      limit_messages: limitMessages,
    };
    // Siguiente lote de un rango: continua despues del ultimo correo completado (summary.resume_after_uid).
    if (afterUid !== null && afterUid !== undefined) body.after_uid = afterUid;
    return await Http.request('POST', `${API_BASE}/facturas/ingesta-correo/search/`, body);
  }

  /**
   * Escaneo completo por periodos (meses): el MOTOR del Mail Digester parte el rango, recorre cada mes en lotes de
   * hasta 20 archivos nuevos y encadena solo el siguiente lote/periodo. Responde 202 con scan_id.
   */
  async function startMailScan(configId, dateFrom, dateTo, tipo = 'mes') {
    return await Http.request('POST', `${API_BASE}/facturas/ingesta-correo/scan/`, {
      config_uuid: configId,
      date_from: dateFrom,
      date_to: dateTo,
      tipo,
    });
  }

  /** Progreso agregado de un escaneo: estado, periodos completados/total, periodo actual, lotes y totales. */
  async function getMailScan(scanId) {
    return await Http.request('GET', `${API_BASE}/facturas/ingesta-correo/scans/${scanId}/`);
  }

  /**
   * LA BANDEJA: solo documentos PENDIENTES de accion (de cualquier busqueda), paginada.
   * @param {{status?: string, page?: number, page_size?: number, config_uuid?: string}} params
   */
  async function listPendingCandidates(params = {}) {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') qs.set(k, v); });
    const q = qs.toString();
    return await Http.request('GET', `${API_BASE}/facturas/ingesta-correo/pending/${q ? '?' + q : ''}`);
  }

  /** Contadores reales por estado sobre el registro duradero. */
  async function getPendingSummary() {
    return await Http.request('GET', `${API_BASE}/facturas/ingesta-correo/pending/summary/`);
  }

  /** Cargar a Facturas los elegidos de la bandeja (el servidor revalida elegibilidad y duplicados). */
  async function importPendingCandidates(candidateIds) {
    return await Http.request('POST', `${API_BASE}/facturas/ingesta-correo/pending/import-selected/`, {
      candidate_uuids: candidateIds,
    });
  }

  /** Eliminar de la bandeja: la huella se conserva, el documento no vuelve a aparecer como pendiente. */
  async function ignoreCandidate(candidateId) {
    return await Http.request('POST', `${API_BASE}/facturas/ingesta-correo/candidates/${candidateId}/ignore/`, {});
  }

  /** Procesar/Validar: el servidor vuelve a analizar el XML guardado. */
  async function revalidateCandidate(candidateId) {
    return await Http.request('POST', `${API_BASE}/facturas/ingesta-correo/candidates/${candidateId}/revalidate/`, {});
  }

  /**
   * Detalle de un run (status/counts/summary/search_criteria) -- para sondear
   * el progreso de una busqueda en curso (mismo patron de polling que ya usa
   * procesarBandejaCompleta() sobre listMailRuns(), pero por ID directo).
   * @param {string} runId - uuid de MailIngestionRun
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function getMailRunDetail(runId) {
    return await Http.request('GET', `${API_BASE}/facturas/ingesta-correo/runs/${runId}/`);
  }

  /**
   * Lista paginada de candidatos de un run de busqueda (staging). Nunca
   * incluye xml_text/dto -- ver getCandidateXML() para ver/descargar el XML
   * de un candidato individual.
   * @param {string} runId - uuid de MailIngestionRun
   * @param {{status?: string, page?: number, page_size?: number}} params
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function listRunCandidates(runId, params = {}) {
    const queryParams = new URLSearchParams();
    Object.keys(params).forEach((key) => {
      if (params[key] !== null && params[key] !== undefined && params[key] !== '') {
        queryParams.append(key, params[key]);
      }
    });
    const qs = queryParams.toString() ? `?${queryParams.toString()}` : '';
    return await Http.request('GET', `${API_BASE}/facturas/ingesta-correo/runs/${runId}/candidates/${qs}`);
  }

  /**
   * Ve/descarga el XML de un candidato individual.
   * ⚠️ Mismo patron que getDocumentXML(): fetch manual (no Http.request) para
   * poder ramificar por content-type real de la respuesta.
   * @param {string} candidateId - uuid de MailIngestionCandidate
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function getCandidateXML(candidateId) {
    const response = await fetch(`${API_BASE}/facturas/ingesta-correo/candidates/${candidateId}/xml/`, {
      method: 'GET',
      headers: {
        'Accept': 'application/xml, application/json, text/xml',
        'X-CSRFToken': Http.csrf() || '',
      },
      credentials: 'same-origin',
    });
    const contentType = response.headers.get('content-type') || '';
    const text = await response.text();
    if (contentType.includes('application/xml') || contentType.includes('text/xml')) {
      return { ok: response.ok, status: response.status, data: { xml: text } };
    }
    let data;
    try {
      data = JSON.parse(text);
    } catch {
      data = { xml: text };
    }
    return { ok: response.ok, status: response.status, data };
  }

  /**
   * Importa los candidatos seleccionados por el usuario (re-validados en
   * servidor) -- nunca manda XML/DTO/totales, solo los IDs seleccionados.
   * @param {string} runId - uuid de MailIngestionRun
   * @param {string[]} candidateIds - uuids de MailIngestionCandidate a importar
   * @returns {Promise<{ok: boolean, status: number, data: any}>}
   */
  async function importSelectedCandidates(runId, candidateIds) {
    return await Http.request(
      'POST',
      `${API_BASE}/facturas/ingesta-correo/runs/${runId}/import-selected/`,
      { candidate_uuids: candidateIds }
    );
  }

  // Exportar para uso global
  if (typeof window !== 'undefined') {
    window.facturasAPI = {
      listFacturas,
      getFactura,
      getSummary,
      uploadDocumento,
      getBatchUploadStatus,  // ⚠️ v2.61.2: Nueva función para consultar estado de batch upload
      getDocumentXML,
      deleteDocument,
      deleteFactura,
      abonarFactura,
      pagarCompletamenteFactura,
      createFacturaFromDTO,
      syncMailbox,
      listMailConfigs,
      listMailRuns,
      listRunDocuments,  // MAIL-18: detalle por documento de una ejecucion
      listPdfSinXml,  // 2026-10-31: facturas/notas que llegaron en PDF sin su XML
      // Busqueda por rango de fechas sin truncamiento + staging de candidatos
      searchMailCandidates,
      getMailRunDetail,
      listRunCandidates,
      getCandidateXML,
      importSelectedCandidates,
      // La bandeja de pendientes (registro duradero) y sus acciones
      startMailScan,
      getMailScan,
      listPendingCandidates,
      getPendingSummary,
      importPendingCandidates,
      ignoreCandidate,
      revalidateCandidate,
      // [LOOP 13] Importar Listado DIAN (CSV/XLS/XLSX) -- flujo propio,
      // separado de uploadDocumento() (XML/PDF)
      importListPreview,
      importListValidate,
      importListCommit,
      importListDetail,
      importListRows,
      // [v3.7.0] Buscador de cuentas PUC vinculadas a facturas
      searchCuentas: (search = '') => {
        const url = `/api/v1/contabilidad/cuentas-contables/?search=${encodeURIComponent(search)}&app_origen=facturas&solo_auxiliares=true`;
        return Http.request('GET', url);
      },
      // [v3.7.0] Resolver nombre de cuenta por UUID — §18: consumo HTTP, no import Python
      getCuentaByUuid: (uuid = '') => {
        const url = `/api/v1/contabilidad/cuentas-contables/?uuid=${encodeURIComponent(uuid)}&app_origen=facturas`;
        return Http.request('GET', url);
      }
    };
  }
})();
