/**
 * facturas_ui.js - Módulo Centralizado de UI para Facturas v2.60
 * ⚠️ Feature-Sliced Architecture: Capa de Presentación - Lógica de interacción con Offcanvas
 * ⚠️ Vanilla JS: Sin dependencias de jQuery
 * ⚠️ API-First: Consume DRF REST API vía facturasAPI
 * ⚠️ HTMX Integration: Maneja carga dinámica de Offcanvas
 * ⚠️ Zero Trust: Validaciones de seguridad en cliente
 * 
 * Responsabilidades:
 * - Inicialización y gestión del Offcanvas de facturas
 * - Subida de archivos XML/PDF
 * - Visualización de facturas (detalle)
 * - Eliminación de facturas
 * - Integración con módulos list y editor
 * 
 * Dependencias globales requeridas:
 * - window.facturasAPI (definido en facturas.api.js) - Capa de Datos
 * - Sintel.Core.Http (F32.7, core-http.js) - Helper HTTP
 * - window.SintelFeedback (definido en sintel-feedback.js) - Feedback visual
 * - window.UIManager (definido en ui-manager.js) - Error Boundary
 * - htmx (global) - HTMX library
 * - bootstrap (global) - Bootstrap 5
 */
(function(w, d) {
    'use strict';

    const MOD = '[facturas.ui]';
    const OFFCANVAS_ID = 'offcanvas-factura'; // ⚠️ Sincronizado con templates: offcanvas_factura.html y offcanvas_form.html
    const OFFCANVAS_CONTAINER_ID = 'offcanvas-container-facturas';
    const GESTOR_OFFCANVAS_URL = '/api/v1/facturas/gestor-offcanvas/';

    // ⚠️ Singleton: Instancia del Offcanvas
    let offcanvasInstance = null;

    // ⚠️ CRÍTICO v2.60: Exponer AppFacturas INMEDIATAMENTE (antes de definir funciones)
    // Esto permite que los eventos onclick en el HTML funcionen incluso si el módulo aún no está completamente inicializado
    // Las funciones se asignarán más adelante, pero el objeto debe existir desde el principio
    // Usaremos funciones que se auto-actualizan cuando las funciones reales estén disponibles
    if (!w.AppFacturas) {
        w.AppFacturas = {};
        console.log(`${MOD} AppFacturas expuesto inmediatamente (se actualizará con funciones reales)`);
    }

    /**
     * Inicializar el Offcanvas de Bootstrap
     * @param {HTMLElement} element - Elemento del Offcanvas
     * @returns {bootstrap.Offcanvas|null} Instancia del Offcanvas o null
     */
    function initOffcanvas(element) {
        if (!element) {
            console.warn(`${MOD} Elemento Offcanvas no encontrado`);
            return null;
        }

        if (typeof bootstrap === 'undefined' || !bootstrap.Offcanvas) {
            console.error(`${MOD} Bootstrap Offcanvas no está disponible`);
            return null;
        }

        try {
            // Dispose instancia previa antes de crear (AGENTS.md §26 — evita backdrops acumulados)
            const prev = bootstrap.Offcanvas.getInstance(element);
            if (prev) prev.dispose();
            d.querySelectorAll('.offcanvas-backdrop').forEach(b => b.remove());
            d.body.style.overflow = '';
            offcanvasInstance = new bootstrap.Offcanvas(element);
            console.log(`${MOD} Offcanvas inicializado`);
            return offcanvasInstance;
        } catch (error) {
            console.error(`${MOD} Error al inicializar Offcanvas:`, error);
            return null;
        }
    }

    /**
     * Mostrar el Offcanvas
     * @param {HTMLElement} element - Elemento del Offcanvas
     */
    function showOffcanvas(element) {
        const instance = initOffcanvas(element);
        if (instance) {
            instance.show();
        }
    }

    /**
     * Ocultar el Offcanvas
     */
    function hideOffcanvas() {
        if (offcanvasInstance) {
            try {
                offcanvasInstance.hide();
            } catch (error) {
                console.warn(`${MOD} Error al ocultar Offcanvas:`, error);
            }
        }
    }

    /**
     * Cargar el Offcanvas desde el servidor vía HTMX
     * @param {number|null} facturaId - ID de la factura (null para nueva)
     * @param {boolean} simple - Si true, usa template simple (default: true)
     * @returns {Promise<void>}
     */
    async function cargarOffcanvas(facturaId = null, simple = true) {
        const container = d.getElementById(OFFCANVAS_CONTAINER_ID);
        if (!container) {
            console.error(`${MOD} Contenedor #${OFFCANVAS_CONTAINER_ID} no encontrado`);
            if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error('Error: Contenedor de Offcanvas no encontrado');
            }
            return;
        }

        // Construir URL con parámetros
        const url = facturaId 
            ? `${GESTOR_OFFCANVAS_URL}?id=${facturaId}&simple=${simple ? 'true' : 'false'}`
            : `${GESTOR_OFFCANVAS_URL}?simple=${simple ? 'true' : 'false'}`;

        try {
            // ⚠️ HTMX: Cargar HTML desde el servidor
            await htmx.ajax('GET', url, {
                target: `#${OFFCANVAS_CONTAINER_ID}`,
                swap: 'innerHTML'
            });

            // ⚠️ Safeguard: Esperar un momento para que el DOM se actualice
            await new Promise(resolve => setTimeout(resolve, 50));

            // Inicializar y mostrar el Offcanvas
            const offcanvasEl = d.getElementById(OFFCANVAS_ID);
            if (offcanvasEl) {
                showOffcanvas(offcanvasEl);
            } else {
                console.warn(`${MOD} Offcanvas cargado pero elemento #${OFFCANVAS_ID} no encontrado`);
            }
        } catch (error) {
            console.error(`${MOD} Error al cargar Offcanvas:`, error);
            if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                w.UIManager.handleError({ ok: false, status: 500, data: { detail: 'Error al cargar el formulario' } }, MOD);
            } else {
                alert('Error al cargar el formulario de factura');
            }
        }
    }

    /**
     * Ver detalle de una factura
     * @param {number} facturaId - ID de la factura
     * @param {boolean} simple - Si true, usa template simple (default: true)
     */
    async function ver(facturaId, simple = true) {
        if (!facturaId) {
            console.warn(`${MOD} ID de factura no proporcionado`);
            return;
        }

        await cargarOffcanvas(facturaId, simple);
    }

    /**
     * Abrir formulario para subir nueva factura
     * ⚠️ v2.61.2: Protección contra llamadas simultáneas
     */
    let _subirNuevaEnProceso = false;
    async function subirNueva() {
        // ⚠️ v2.61.2: Prevenir múltiples llamadas simultáneas
        if (_subirNuevaEnProceso) {
            console.warn(`${MOD} subirNueva() ya está en proceso, ignorando llamada duplicada`);
            return;
        }
        
        _subirNuevaEnProceso = true;
        try {
            await cargarOffcanvas(null, true);
        } finally {
            // ⚠️ Resetear flag después de un breve delay para permitir que el offcanvas se abra
            setTimeout(() => {
                _subirNuevaEnProceso = false;
            }, 1000);
        }
    }

    /**
     * Eliminar una factura
     * @param {number} facturaId - ID de la factura
     * @returns {Promise<boolean>} true si se eliminó correctamente
     */
    async function eliminar(facturaId) {
        if (!facturaId) {
            console.warn(`${MOD} ID de factura no proporcionado`);
            return false;
        }

        // Confirmación
        if (!(await w.UIManager?.confirm('¿Está seguro de eliminar esta factura? Esta acción no se puede deshacer.'))) {
            return false;
        }

        // ⚠️ Aislamiento Gradual: Usar facturasAPI (Capa de Datos)
        let res;
        if (w.facturasAPI && typeof w.facturasAPI.deleteFactura === 'function') {
            res = await w.facturasAPI.deleteFactura(facturaId);
        } else if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
            res = await w.Sintel.Core.Http.request('DELETE', `/api/v1/facturas/${facturaId}/`);
        } else {
            console.error(`${MOD} No hay API disponible para eliminar factura`);
            if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error('Error: API no disponible');
            }
            return false;
        }

        // ⚠️ Error Boundary: Manejar errores
        if (!res.ok) {
            if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                w.UIManager.handleError(res, MOD);
            } else {
                alert(res.data?.detail || 'Error al eliminar la factura');
            }
            return false;
        }

        // ⚠️ Éxito: Cerrar Offcanvas si está abierto y recargar tabla
        hideOffcanvas();

        // Feedback visual
        if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
            w.SintelFeedback.success('Factura eliminada correctamente');
        }

        // Recargar tabla de facturas
        recargar();

        return true;
    }

    // ⚠️ CRÍTICO v2.60: Exponer función INMEDIATAMENTE después de definirla
    if (w.AppFacturas) {
        w.AppFacturas.eliminar = eliminar;
    }

    /**
     * Recargar la tabla de facturas
     * Integración con módulos list y editor
     */
    function recargar() {
        // Intentar recargar vía FacturasListModule
        if (w.FacturasListModule && typeof w.FacturasListModule.refresh === 'function') {
            w.FacturasListModule.refresh(); // ⚠️ Ya incluye loadSummary() internamente
            console.log(`${MOD} Tabla recargada vía FacturasListModule`);
            return;
        }

        // Fallback: Disparar evento personalizado
        d.dispatchEvent(new CustomEvent('facturaEliminada', { detail: { timestamp: Date.now() } }));
        console.log(`${MOD} Evento facturaEliminada disparado`);
        
        // ⚠️ Cargar summary manualmente si FacturasListModule no está disponible
        if (w.FacturasListModule && typeof w.FacturasListModule.loadSummary === 'function') {
            w.FacturasListModule.loadSummary();
        }
    }

    // ⚠️ CRÍTICO v2.60: Exponer función INMEDIATAMENTE después de definirla
    if (w.AppFacturas) {
        w.AppFacturas.recargar = recargar;
    }

    /**
     * Refrescar el grid de facturas (alias para recargar)
     * @alias recargar
     */
    function refreshGrid() {
        recargar();
    }

    // ⚠️ CRÍTICO v2.60: Exponer función INMEDIATAMENTE después de definirla
    if (w.AppFacturas) {
        w.AppFacturas.refreshGrid = refreshGrid;
    }

    /**
     * Sincronizar facturas desde el buzón de correo
     * ⚠️ v2.60: Flujo de dos etapas - Pre-visualización y Materialización
     * 
     * Flujo:
     * 1. Obtener configuraciones activas de buzones
     * 2. Llamar al endpoint de pre-visualización (solo metadatos, sin persistir)
     * 3. Mostrar lista de facturas pendientes en modal/offcanvas
     * 4. Usuario selecciona cuáles procesar
     * 5. Enviar facturas seleccionadas al endpoint create-from-dto/
     */
    /**
     * Resuelve la configuración de buzón a usar: lista las activas y, si hay
     * más de una, deja elegir explícitamente (Swal select -- ya cargado por
     * assets_core.html, mismo componente que usa UIManager.confirm()).
     * Compartido por sincronizarCorreo() y la bandeja de pendientes -- una
     * sola implementación de "cuál buzón uso", no dos copias divergentes.
     *
     * @returns {Promise<{config: Object, configId: number}|null>} null si el
     *   usuario canceló o no hay configuraciones (ya se mostró feedback).
     */
    async function resolverConfigBuzonActivo() {
        let configsRes;
        if (w.facturasAPI && typeof w.facturasAPI.listMailConfigs === 'function') {
            // T-9: delega a la SSoT de endpoints (facturas.api.js).
            configsRes = await w.facturasAPI.listMailConfigs();
        } else if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
            configsRes = await w.Sintel.Core.Http.request('GET', '/api/v1/empresas/mail-inbox-config/?is_active=true&page_size=100');
        } else if (w.mailinboxAPI && typeof w.mailinboxAPI.list === 'function') {
            configsRes = await w.mailinboxAPI.list({ is_active: true, page_size: 100 });
        } else {
            console.error(`${MOD} No hay API disponible para listar configuraciones`);
            if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error('Error: API no disponible. Asegúrese de que http() esté cargado.');
            }
            return null;
        }

        if (!configsRes.ok) {
            console.error(`${MOD} Error al obtener configuraciones:`, configsRes);
            if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                w.UIManager.handleError(configsRes, MOD);
            } else {
                alert('Error al obtener configuraciones de buzón. Verifique que haya configurado al menos un buzón en "Configuraciones de Correo".');
            }
            return null;
        }

        const configs = configsRes.data?.results || configsRes.data || [];

        if (configs.length === 0) {
            if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                w.SintelFeedback.warning('No hay configuraciones de buzón activas. Configure un buzón primero en "Configuraciones de Correo".');
            } else {
                alert('No hay configuraciones de buzón activas. Configure un buzón primero en "Configuraciones de Correo".');
            }
            return null;
        }

        if (configs.length === 1) {
            return { config: configs[0], configId: configs[0].uuid };
        }

        // ⚠️ Múltiples buzones activos: exigir selección explícita, nunca asumir el primero.
        if (typeof Swal === 'undefined') {
            // Sin SweetAlert2 disponible (no debería pasar en el workspace real):
            // degradar a la primera config en vez de bloquear el flujo por completo.
            console.warn(`${MOD} Swal no disponible, usando la primera configuración activa`);
            return { config: configs[0], configId: configs[0].uuid };
        }

        const inputOptions = {};
        configs.forEach((c) => {
            inputOptions[c.uuid] = `${c.nombre || 'Sin nombre'} (${c.email_address || 'N/A'})`;
        });

        const { value: selectedId, isDismissed } = await Swal.fire({
            title: 'Seleccione el buzón de correo',
            input: 'select',
            inputOptions: inputOptions,
            inputPlaceholder: 'Elija una configuración activa',
            showCancelButton: true,
            confirmButtonText: 'Continuar',
            cancelButtonText: 'Cancelar',
        });

        if (isDismissed || !selectedId) {
            return null;
        }

        const config = configs.find((c) => c.uuid === selectedId);
        return { config, configId: config.uuid };
    }

    /**
     * Pregunta (opcional) un rango de fechas para acotar la busqueda de
     * facturas en el buzon -- feature pedida explicitamente por el usuario
     * para buzones con mucho historico (ver smoke test real documentado en
     * docs/maildigester/MAILDIGESTER_AUDIT.md §10.6: un buzon de 19,446
     * mensajes donde recorrer desde el principio no es practico).
     *
     * Dejar ambos campos vacios preserva el comportamiento de siempre
     * (cursor incremental / historico completo) -- el rango de fechas es
     * una busqueda puntual fuera de banda, nunca mueve ese cursor (ver
     * preview_mail_ingestion()/enqueue_mail_ingestion() en el backend).
     *
     * @returns {Promise<{dateFrom: string|null, dateTo: string|null}|null>}
     *   null si el usuario cancelo el flujo completo (no solo el rango).
     */
    async function preguntarRangoFechas() {
        if (typeof Swal === 'undefined') {
            console.warn(`${MOD} Swal no disponible, continuando sin rango de fechas`);
            return { dateFrom: null, dateTo: null };
        }

        const { value, isDismissed } = await Swal.fire({
            title: 'Rango de fechas (opcional)',
            html:
                '<p class="text-muted small mb-3">Deje ambos campos vacíos para usar el comportamiento normal ' +
                '(histórico completo o el punto donde quedó la última ejecución, según corresponda).</p>' +
                '<div class="mb-2 text-start">' +
                '<label class="form-label small fw-bold" for="swal-mail-date-from">Desde</label>' +
                '<input type="date" id="swal-mail-date-from" class="swal2-input form-control" style="margin:0">' +
                '</div>' +
                '<div class="text-start">' +
                '<label class="form-label small fw-bold" for="swal-mail-date-to">Hasta</label>' +
                '<input type="date" id="swal-mail-date-to" class="swal2-input form-control" style="margin:0">' +
                '</div>',
            showCancelButton: true,
            confirmButtonText: 'Continuar',
            cancelButtonText: 'Cancelar',
            focusConfirm: false,
            preConfirm: () => {
                const dateFrom = document.getElementById('swal-mail-date-from').value || null;
                const dateTo = document.getElementById('swal-mail-date-to').value || null;
                if (dateFrom && dateTo && dateFrom > dateTo) {
                    Swal.showValidationMessage('La fecha "Hasta" debe ser igual o posterior a "Desde".');
                    return false;
                }
                return { dateFrom, dateTo };
            },
        });

        if (isDismissed || !value) {
            return null;
        }
        return value;
    }

    /**
     * Version OBLIGATORIA de preguntarRangoFechas() -- para el flujo nuevo de
     * busqueda por rango de fechas (search_billing_mail_candidates), donde
     * ambas fechas son requeridas (a diferencia del flujo viejo de
     * preview/run, donde son opcionales). Dialogo/copy distintos a proposito
     * -- no se reutiliza preguntarRangoFechas() con un flag, para no mezclar
     * semanticas de dos flujos distintos en una sola funcion.
     *
     * @returns {Promise<{dateFrom: string, dateTo: string}|null>} null si el
     *   usuario canceló.
     */
    async function preguntarRangoFechasObligatorio() {
        if (typeof Swal === 'undefined') {
            console.warn(`${MOD} Swal no disponible, no se puede pedir el rango de fechas`);
            return null;
        }

        const { value, isDismissed } = await Swal.fire({
            title: 'Buscar facturas por rango de fechas',
            html:
                '<p class="text-muted small mb-3">Se revisará TODO el rango solicitado, sin límite oculto. ' +
                'Si hay muchos correos, la búsqueda corre en segundo plano y usted revisa y selecciona qué importar.</p>' +
                '<div class="mb-2 text-start">' +
                '<label class="form-label small fw-bold" for="swal-mail-date-from">Desde <span class="text-danger">*</span></label>' +
                '<input type="date" id="swal-mail-date-from" class="swal2-input form-control" style="margin:0" required>' +
                '</div>' +
                '<div class="text-start">' +
                '<label class="form-label small fw-bold" for="swal-mail-date-to">Hasta <span class="text-danger">*</span></label>' +
                '<input type="date" id="swal-mail-date-to" class="swal2-input form-control" style="margin:0" required>' +
                '</div>',
            showCancelButton: true,
            confirmButtonText: 'Buscar',
            cancelButtonText: 'Cancelar',
            focusConfirm: false,
            preConfirm: () => {
                const dateFrom = document.getElementById('swal-mail-date-from').value || null;
                const dateTo = document.getElementById('swal-mail-date-to').value || null;
                if (!dateFrom || !dateTo) {
                    Swal.showValidationMessage('Debe indicar ambas fechas.');
                    return false;
                }
                if (dateFrom > dateTo) {
                    Swal.showValidationMessage('La fecha "Hasta" debe ser igual o posterior a "Desde".');
                    return false;
                }
                return { dateFrom, dateTo };
            },
        });

        if (isDismissed || !value) {
            return null;
        }
        return value;
    }

    /**
     * "Sincronizar Buzón" -- busca facturas por rango de fechas SIN límite
     * silencioso (ver search_billing_mail_candidates()/MD-06) y abre un
     * offcanvas paginado para seleccionar cuáles importar.
     *
     * ⚠️ HISTORIA: esta funcion antes llamaba a preview_mail_ingestion()
     * (sincronico, trunca a 50 mensajes sin avisar -- el hallazgo real que
     * el usuario reporto como "el sistema no busca de verdad en el correo").
     * Ahora encola una busqueda asincrona (search_billing_mail_candidates)
     * que recorre TODO el rango en lotes y deja los resultados en
     * MailIngestionCandidate (staging) -- ver mostrarCandidatosPendientes().
     * El preview sincronico (mostrarListaPendientes) se retiro en la Fase 6 del ERP.
     */
    async function sincronizarCorreo() {
        const btnSync = d.getElementById('btn-sync-mail');
        const spinner = d.getElementById('sync-spinner');

        if (!btnSync) {
            console.warn(`${MOD} Botón de sincronización no encontrado`);
            return;
        }

        btnSync.disabled = true;
        if (spinner) {
            spinner.classList.remove('d-none');
        }

        try {
            // 1. Resolver qué buzón usar (selector si hay más de uno activo)
            const resolved = await resolverConfigBuzonActivo();
            if (!resolved) {
                return;
            }
            const { configId } = resolved;

            // 2. Rango de fechas OBLIGATORIO para este flujo (ver docstring)
            const rango = await preguntarRangoFechasObligatorio();
            if (!rango) {
                return;
            }
            const { dateFrom, dateTo } = rango;

            // 3 y 4. Encolar la busqueda y sondear su progreso
            const run = await ejecutarBusqueda(configId, dateFrom, dateTo, null);
            if (run === null) return;       // error ya informado
            if (run) {
                await mostrarBandejaPendientes({ configId, dateFrom, dateTo, run });
                return;
            }

            if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                w.SintelFeedback.warning('La búsqueda sigue en curso -- revise "Historial de Ingestas" en un momento.');
            }

        } catch (error) {
            console.error(`${MOD} Error al sincronizar correo:`, error);
            if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                w.UIManager.handleError({ ok: false, status: 500, data: { detail: String(error) } }, MOD);
            } else if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error('Error al sincronizar correo');
            } else {
                alert('Error al sincronizar correo');
            }
        } finally {
            btnSync.disabled = false;
            if (spinner) {
                spinner.classList.add('d-none');
            }
        }
    }

    /**
     * Encola una busqueda por rango (opcionalmente continuando un rango despues de `afterUid`) y sondea su
     * progreso. Cada busqueda registra como maximo 20 archivos NUEVOS; si hay mas, el run trae
     * summary.has_more y summary.resume_after_uid para pedir el siguiente lote.
     * @returns {Promise<object|null|undefined>} el run terminado; null si hubo error (ya informado);
     *          undefined si sigue en curso al agotar el sondeo.
     */
    async function ejecutarBusqueda(configId, dateFrom, dateTo, afterUid) {
        const searchRes = await w.facturasAPI.searchMailCandidates(configId, dateFrom, dateTo, 50, afterUid);
        if (!searchRes.ok) {
            if (searchRes.status === 409) {
                // Ya hay una busqueda en curso para este buzon: no se acepta otra hasta que termine.
                if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                    w.SintelFeedback.warning(searchRes.data?.message || 'Este buzón ya tiene una búsqueda en curso.');
                }
            } else if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                w.UIManager.handleError(searchRes, MOD);
            } else if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error(searchRes.data?.message || 'No se pudo iniciar la búsqueda.');
            }
            return null;
        }
        const runId = searchRes.data?.run_uuid;
        if (w.SintelFeedback && typeof w.SintelFeedback.info === 'function') {
            w.SintelFeedback.info('Buscando facturas en el correo, esto puede tardar unos segundos...');
        }
        const TERMINAL = new Set(['READY_FOR_REVIEW', 'SUCCESS', 'PARTIAL_SUCCESS', 'FAILED', 'CANCELED', 'ABORTED']);
        const MAX_INTENTOS = 90; // ~6 minutos a intervalos de 4s
        for (let intento = 0; intento < MAX_INTENTOS; intento++) {
            await new Promise((resolve) => setTimeout(resolve, 4000));
            let runRes;
            try {
                runRes = await w.facturasAPI.getMailRunDetail(runId);
            } catch (pollError) {
                console.warn(`${MOD} Error consultando progreso de la búsqueda:`, pollError);
                continue;
            }
            if (!runRes.ok) continue;
            const run = runRes.data || {};
            if (!TERMINAL.has(run.status)) continue;
            if (run.status !== 'READY_FOR_REVIEW') {
                const msg = run.summary?.error || `La búsqueda terminó con estado ${run.status}.`;
                if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                    w.SintelFeedback.error(msg);
                }
                return null;
            }
            const c = run.counts || {};
            let mensaje = `Se revisaron ${c.processed || 0} correo(s) y ${c.xml_detected || 0} archivo(s) XML: ` +
                `${c.files_registered || 0} nuevo(s) registrado(s), ${(c.still_pending || 0) + (c.already_registered || 0)} ya conocido(s).`;
            if (run.summary?.truncation_notice) mensaje += ` ${run.summary.truncation_notice}`;
            if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
                w.SintelFeedback.success(mensaje);
            }
            return run;
        }
        return undefined;
    }

    /**
     * Escaneo completo del buzon POR PERIODOS (meses) con el motor del Mail Digester: el servidor encadena los lotes
     * (tope de 20 archivos nuevos por lote) y los meses; aqui solo se pide el rango, se muestra el avance agregado y,
     * al terminar, se abre la bandeja. Solo lectura: no marca ni mueve correos y no carga nada a Facturas.
     */
    async function escanearPorPeriodos() {
        const resolved = await resolverConfigBuzonActivo();
        if (!resolved) return;
        const rango = await preguntarRangoFechasObligatorio();
        if (!rango) return;
        const { configId } = resolved;
        const { dateFrom, dateTo } = rango;
        const inicio = await w.facturasAPI.startMailScan(configId, dateFrom, dateTo);
        if (!inicio.ok) {
            if (inicio.status === 409) {
                if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                    w.SintelFeedback.warning(inicio.data?.message || 'Este buzón ya tiene una ingesta en curso.');
                }
            } else if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                w.UIManager.handleError(inicio, MOD);
            }
            return;
        }
        const scanId = inicio.data?.scan_id;
        if (w.SintelFeedback && typeof w.SintelFeedback.info === 'function') {
            w.SintelFeedback.info('Escaneo iniciado: el motor recorre el buzón mes por mes. Puede tardar varios minutos.');
        }
        const MAX_INTENTOS = 720; // ~1 hora a intervalos de 5 s
        for (let intento = 0; intento < MAX_INTENTOS; intento++) {
            await new Promise((resolve) => setTimeout(resolve, 5000));
            const res = await w.facturasAPI.getMailScan(scanId);
            if (!res.ok) continue;
            const e = res.data || {};
            const t = e.totales || {};
            if (e.estado === 'EN_CURSO') {
                if (intento % 6 === 0 && w.SintelFeedback && typeof w.SintelFeedback.info === 'function') {
                    w.SintelFeedback.info(
                        `Escaneando ${(e.periodo_actual || [])[0] || ''}: periodo ${Math.min(e.periodos_completados + 1, e.periodos_total)} de ${e.periodos_total}, ` +
                        `${t.processed || 0} correos revisados, ${t.files_registered || 0} XML registrados.`
                    );
                }
                continue;
            }
            const resumen = `${t.processed || 0} correos revisados, ${t.files_registered || 0} XML nuevos registrados en ${e.lotes} lote(s).`;
            if (e.estado === 'TERMINADO') {
                if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
                    w.SintelFeedback.success(`Escaneo terminado: ${resumen}`);
                }
                await mostrarBandejaPendientes({ configId, dateFrom, dateTo });
            } else if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error(
                    `El escaneo se detuvo en el periodo ${(e.periodo_actual || []).join(' a ')}: ${e.ultimo_run?.error || 'sin detalle'}. ${resumen}`
                );
            }
            return;
        }
        if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
            w.SintelFeedback.warning('El escaneo sigue en curso: revise la bandeja o el historial de ingestas en un momento.');
        }
    }

    /**
     * LA BANDEJA de facturas del correo (offcanvas #offcanvas-facturas-pendientes): muestra SOLO los
     * documentos que siguen pendientes de accion, de cualquier busqueda (importados, ya existentes y retirados
     * no aparecen: su huella queda en el registro y no reaparecen). Acciones por documento: Ver XML, Validar
     * (el servidor re-analiza el XML) y Retirar de la bandeja. Se seleccionan SOLO los cargables y "Cargar"
     * los manda a Facturas; el servidor revalida elegibilidad y duplicados y responde documento por documento.
     *
     * @param {{configId?: string, dateFrom?: string, dateTo?: string, run?: object}} contexto
     *        run = ultimo run de busqueda (para avisar si hay otro lote y pedirlo con after_uid).
     */
    async function mostrarBandejaPendientes(contexto = {}) {
        const offcanvasEl = d.getElementById('offcanvas-facturas-pendientes');
        if (!offcanvasEl) {
            console.error(`${MOD} Offcanvas de facturas pendientes no encontrado en el DOM`);
            if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error('Error interno: no se encontró el panel de facturas pendientes.');
            }
            return;
        }

        const PAGE_SIZE = 20;
        const estado = {
            page: 1,
            statusFilter: '',
            seleccionados: new Set(),
            totalCount: 0,
            resumen: null,
            run: contexto.run || null,
            resultados: [],
        };

        const fecha = (v) => {
            if (!v) return 'N/A';
            try {
                return new Date(v).toLocaleDateString('es-CO', { year: 'numeric', month: '2-digit', day: '2-digit' });
            } catch (e) {
                return v;
            }
        };
        const moneda = (valor, mon = 'COP') => {
            const num = parseFloat(valor);
            if (valor === null || valor === undefined || valor === '' || isNaN(num)) return '$ 0,00';
            return new Intl.NumberFormat('es-CO', {
                style: 'currency', currency: mon || 'COP', minimumFractionDigits: 0, maximumFractionDigits: 2,
            }).format(num);
        };
        const esc = (t) => _escapeHtml(t === null || t === undefined ? '' : String(t));
        // Tipo de documento: sale del mensaje de validacion del servidor (VENTA/COMPRA); nunca se inventa.
        const tipoDe = (c) => {
            const m = String(c.validation_message || '');
            if (/^VENTA/.test(m)) return 'Venta';
            if (/^COMPRA/.test(m)) return 'Compra';
            return '—';
        };
        const badgeEstado = (c) => {
            if (c.status === 'READY') {
                return '<span class="badge bg-success"><i class="bi bi-check-circle me-1"></i>Lista</span>';
            }
            if (c.status === 'FAILED') {
                return `<span class="badge bg-danger" title="${esc(c.validation_message)}"><i class="bi bi-x-circle me-1"></i>Error</span>`;
            }
            return `<span class="badge bg-warning text-dark" title="${esc(c.validation_message)}"><i class="bi bi-exclamation-triangle me-1"></i>Revisar</span>`;
        };

        function actualizarBotonCargar() {
            const btn = offcanvasEl.querySelector('#btn-procesar-seleccionadas');
            if (!btn) return;
            btn.innerHTML = `<i class="bi bi-check-circle me-2"></i>Cargar seleccionadas (${estado.seleccionados.size})`;
            btn.disabled = estado.seleccionados.size === 0;
        }

        function resumenHtml() {
            const r = estado.resumen;
            if (!r) return '';
            const pe = r.por_estado || {};
            const ya = (pe.ALREADY_IMPORTED || 0) + (pe.DUPLICATE || 0);
            return `<p class="text-muted small mb-2">
                <strong>${r.pendientes}</strong> pendiente(s) · ${pe.IMPORTED || 0} importada(s) ·
                ${ya} ya existían · ${pe.IGNORED || 0} retirada(s) · ${pe.REJECTED || 0} rechazada(s)
            </p>`;
        }

        function avisoLoteHtml() {
            const sm = estado.run && estado.run.summary;
            if (!sm || !sm.has_more) return '';
            return `<div class="alert alert-info py-2 small d-flex justify-content-between align-items-center gap-2" role="status">
                <span>${esc(sm.batch_notice || 'Hay más correos en el rango por revisar.')}</span>
                <button type="button" class="btn btn-sm btn-outline-primary flex-shrink-0" id="btn-siguiente-lote">
                    <i class="bi bi-skip-forward me-1"></i>Buscar siguiente lote
                </button>
            </div>`;
        }

        function resultadosHtml() {
            if (!estado.resultados.length) return '';
            const filas = estado.resultados.map((r) => {
                const ok = r.status === 'IMPORTED';
                const clase = ok ? 'text-success' : (r.status === 'DUPLICATE' ? 'text-info' : 'text-danger');
                return `<li class="${clase}"><strong>${esc(r.numero || r.candidate_uuid.slice(0, 8))}</strong>: ${esc(r.status)}${r.error ? ' — ' + esc(r.error) : ''}</li>`;
            }).join('');
            return `<div class="alert alert-light border small" role="status"><strong>Resultado de la carga (por documento):</strong>
                <ul class="mb-0 mt-1">${filas}</ul></div>`;
        }

        function renderPagina(results) {
            const contenedor = offcanvasEl.querySelector('#sync-container');
            if (!contenedor) return;
            const totalPages = Math.max(1, Math.ceil(estado.totalCount / PAGE_SIZE));
            const filtros = { '': 'Todos', READY: 'Listos', REQUIRES_REVIEW: 'En revisión', FAILED: 'Con error' };
            const filtrosHtml = Object.entries(filtros).map(([f, label]) => `
                <button type="button" class="btn btn-sm ${estado.statusFilter === f ? 'btn-primary' : 'btn-outline-secondary'}" data-filtro="${f}">${label}</button>
            `).join('');

            const filasHtml = results.map((c) => {
                const checked = estado.seleccionados.has(c.uuid) ? 'checked' : '';
                const motivo = (c.motivo_no_cargable || c.aviso) ? ` title="${esc(c.motivo_no_cargable || c.aviso)}"` : '';
                return `
                    <tr ${(c.cargable && !c.aviso) ? '' : 'class="table-warning"'}>
                        <td><input type="checkbox" class="form-check-input candidato-checkbox" data-uuid="${c.uuid}" ${checked} ${c.cargable ? '' : 'disabled'}${motivo}></td>
                        <td>${fecha(c.received_at)}</td>
                        <td>${esc(c.source_filename || 'N/A')}</td>
                        <td>${esc(c.numero || 'N/A')}</td>
                        <td>${fecha(c.fecha_emision)}</td>
                        <td>${esc(c.emisor_razon_social || 'N/A')}<div class="text-muted small">${esc(c.emisor_nit || '')}</div>${c.aviso ? `<div class="text-muted small">Receptor: ${esc(c.receptor_razon_social || 'N/A')} ${esc(c.receptor_nit || '')}</div>` : ''}</td>
                        <td>${tipoDe(c)}</td>
                        <td class="text-end">${moneda(c.total, c.moneda)}</td>
                        <td>${badgeEstado(c)}${(c.motivo_no_cargable || c.aviso) ? `<div class="small text-muted">${esc(c.motivo_no_cargable || c.aviso)}</div>` : ''}</td>
                        <td class="text-nowrap text-end">
                            <button type="button" class="btn btn-sm btn-outline-secondary btn-ver-xml" data-uuid="${c.uuid}" title="Ver XML"><i class="bi bi-file-earmark-code"></i></button>
                            <button type="button" class="btn btn-sm btn-outline-primary btn-validar" data-uuid="${c.uuid}" title="Procesar / validar de nuevo"><i class="bi bi-arrow-repeat"></i></button>
                            <button type="button" class="btn btn-sm btn-outline-danger btn-retirar" data-uuid="${c.uuid}" title="Eliminar de la bandeja (no vuelve a aparecer)"><i class="bi bi-trash"></i></button>
                        </td>
                    </tr>`;
            }).join('');

            contenedor.innerHTML = `
                ${avisoLoteHtml()}
                ${resultadosHtml()}
                ${resumenHtml()}
                <div class="d-flex flex-wrap gap-2 mb-3">${filtrosHtml}</div>
                <div class="table-responsive" style="max-height: 380px;">
                    <table class="table table-hover table-sm align-middle">
                        <thead class="table-light sticky-top">
                            <tr>
                                <th width="40"></th><th>Recibido</th><th>Archivo</th><th>Número</th><th>Emisión</th>
                                <th>Emisor</th><th>Tipo</th><th class="text-end">Total</th><th>Estado</th><th></th>
                            </tr>
                        </thead>
                        <tbody>${filasHtml || '<tr><td colspan="10" class="text-center text-muted py-4"><i class="bi bi-inbox d-block fs-3 mb-1"></i>No hay documentos pendientes.</td></tr>'}</tbody>
                    </table>
                </div>
                <div class="d-flex justify-content-between align-items-center mt-2">
                    <small class="text-muted">Página ${estado.page} de ${totalPages}</small>
                    <div class="btn-group">
                        <button type="button" class="btn btn-sm btn-outline-secondary" id="btn-candidatos-prev" ${estado.page <= 1 ? 'disabled' : ''}><i class="bi bi-chevron-left"></i> Anterior</button>
                        <button type="button" class="btn btn-sm btn-outline-secondary" id="btn-candidatos-next" ${estado.page >= totalPages ? 'disabled' : ''}>Siguiente <i class="bi bi-chevron-right"></i></button>
                    </div>
                </div>`;

            contenedor.querySelectorAll('[data-filtro]').forEach((btn) => btn.addEventListener('click', () => {
                estado.statusFilter = btn.getAttribute('data-filtro');
                estado.page = 1;
                cargarPagina();
            }));
            contenedor.querySelectorAll('.candidato-checkbox').forEach((cb) => cb.addEventListener('change', (e) => {
                const id = cb.getAttribute('data-uuid');
                if (e.target.checked) estado.seleccionados.add(id); else estado.seleccionados.delete(id);
                actualizarBotonCargar();
            }));
            contenedor.querySelectorAll('.btn-ver-xml').forEach((btn) => btn.addEventListener('click', async () => {
                const res = await w.facturasAPI.getCandidateXML(btn.getAttribute('data-uuid'));
                if (!res.ok) {
                    if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                        w.SintelFeedback.error('No se pudo obtener el XML de este documento (puede haberse liberado).');
                    }
                    return;
                }
                // Blob + Object URL (nunca document.write/innerHTML con XML crudo): contenido derivado de un correo.
                const url = URL.createObjectURL(new Blob([res.data.xml || ''], { type: 'application/xml' }));
                window.open(url, '_blank');
                setTimeout(() => URL.revokeObjectURL(url), 60000);
            }));
            contenedor.querySelectorAll('.btn-validar').forEach((btn) => btn.addEventListener('click', async () => {
                btn.disabled = true;
                const res = await w.facturasAPI.revalidateCandidate(btn.getAttribute('data-uuid'));
                if (!res.ok) {
                    if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                        w.SintelFeedback.warning(res.data?.message || 'No se pudo validar el documento.');
                    }
                } else if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
                    w.SintelFeedback.success(`Documento validado: ${res.data.status}.`);
                }
                await cargarPagina();
            }));
            contenedor.querySelectorAll('.btn-retirar').forEach((btn) => btn.addEventListener('click', async () => {
                const mensaje = 'Se retirará este documento de la bandeja y no volverá a aparecer en búsquedas futuras. ¿Continuar?';
                const ok = (w.UIManager && typeof w.UIManager.confirm === 'function')
                    ? await w.UIManager.confirm(mensaje, 'Eliminar de la bandeja')
                    : w.confirm(mensaje);
                if (!ok) return;
                const id = btn.getAttribute('data-uuid');
                const res = await w.facturasAPI.ignoreCandidate(id);
                if (!res.ok) {
                    if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                        w.SintelFeedback.warning(res.data?.message || 'No se pudo retirar el documento.');
                    }
                } else {
                    estado.seleccionados.delete(id);
                }
                await cargarPagina();
            }));
            const siguiente = contenedor.querySelector('#btn-siguiente-lote');
            if (siguiente) siguiente.addEventListener('click', buscarSiguienteLote);
            const btnPrev = contenedor.querySelector('#btn-candidatos-prev');
            const btnNext = contenedor.querySelector('#btn-candidatos-next');
            if (btnPrev) btnPrev.addEventListener('click', () => { if (estado.page > 1) { estado.page--; cargarPagina(); } });
            if (btnNext) btnNext.addEventListener('click', () => { if (estado.page < totalPages) { estado.page++; cargarPagina(); } });
            actualizarBotonCargar();
        }

        async function cargarPagina() {
            const contenedor = offcanvasEl.querySelector('#sync-container');
            if (contenedor && !contenedor.children.length) {
                contenedor.innerHTML = '<div class="text-center py-4"><div class="spinner-border text-primary mb-2"></div>' +
                    '<p class="text-muted small">Cargando la bandeja...</p></div>';
            }
            const [res, resumen] = await Promise.all([
                w.facturasAPI.listPendingCandidates({
                    status: estado.statusFilter || undefined, page: estado.page, page_size: PAGE_SIZE,
                    config_uuid: contexto.configId || undefined,
                }),
                w.facturasAPI.getPendingSummary(),
            ]);
            if (!res.ok) {
                if (w.UIManager && typeof w.UIManager.handleError === 'function') w.UIManager.handleError(res, MOD);
                return;
            }
            estado.resumen = resumen.ok ? resumen.data : null;
            const data = res.data || {};
            const results = data.results || [];
            estado.totalCount = typeof data.count === 'number' ? data.count : results.length;
            const cuenta = offcanvasEl.querySelector('#count-xml-detected');
            if (cuenta) cuenta.textContent = String(estado.resumen ? estado.resumen.pendientes : estado.totalCount);
            // Lo ya no pendiente (cargado, retirado) sale de la seleccion.
            const visibles = new Set(results.map((c) => c.uuid));
            estado.seleccionados.forEach((id) => { if (!visibles.has(id)) estado.seleccionados.delete(id); });
            renderPagina(results);
        }

        async function buscarSiguienteLote() {
            const afterUid = estado.run && estado.run.summary ? estado.run.summary.resume_after_uid : null;
            const run = await ejecutarBusqueda(contexto.configId, contexto.dateFrom, contexto.dateTo, afterUid);
            if (run) {
                estado.run = run;
                estado.page = 1;
                await cargarPagina();
            }
        }

        // Botones estaticos (persisten entre aperturas): clonar antes de reatar evita acumular handlers duplicados.
        let btnCargar = offcanvasEl.querySelector('#btn-procesar-seleccionadas');
        if (btnCargar) {
            const fresco = btnCargar.cloneNode(true);
            btnCargar.replaceWith(fresco);
            btnCargar = fresco;
        }
        let btnVolver = offcanvasEl.querySelector('#btn-volver-a-buscar');
        if (btnVolver) {
            const fresco = btnVolver.cloneNode(true);
            btnVolver.replaceWith(fresco);
            btnVolver = fresco;
            btnVolver.classList.remove('d-none');
        }

        if (btnCargar) {
            btnCargar.addEventListener('click', async () => {
                const ids = Array.from(estado.seleccionados);
                if (ids.length === 0) return;
                btnCargar.disabled = true;
                btnCargar.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Cargando...';
                try {
                    const res = await w.facturasAPI.importPendingCandidates(ids);
                    if (!res.ok) {
                        if (w.UIManager && typeof w.UIManager.handleError === 'function') w.UIManager.handleError(res, MOD);
                        return;
                    }
                    const data = res.data || {};
                    let mensaje = `Cargadas: ${data.imported || 0}`;
                    if (data.duplicates) mensaje += `, Ya existían: ${data.duplicates}`;
                    if (data.errors) mensaje += `, Con error: ${data.errors}`;
                    if (data.skipped) mensaje += `, Omitidas: ${data.skipped}`;
                    if (w.SintelFeedback) {
                        const metodo = (data.errors || data.skipped) ? 'warning' : 'success';
                        if (typeof w.SintelFeedback[metodo] === 'function') w.SintelFeedback[metodo](mensaje);
                    }
                    estado.resultados = data.results || [];
                    estado.seleccionados.clear();
                    recargar();
                    await cargarPagina();
                } catch (error) {
                    console.error(`${MOD} Error al cargar los documentos seleccionados:`, error);
                    if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                        w.SintelFeedback.error('Error al cargar las facturas seleccionadas.');
                    }
                } finally {
                    actualizarBotonCargar();
                }
            });
        }
        if (btnVolver) {
            btnVolver.addEventListener('click', () => {
                if (w.Sintel && w.Sintel.Core && typeof w.Sintel.Core.mostrarOffcanvasSeguro === 'function') {
                    w.Sintel.Core.mostrarOffcanvasSeguro(offcanvasEl, { action: 'hide' });
                }
                sincronizarCorreo();
            });
        }

        if (w.Sintel && w.Sintel.Core && typeof w.Sintel.Core.mostrarOffcanvasSeguro === 'function') {
            w.Sintel.Core.mostrarOffcanvasSeguro(offcanvasEl);
        } else {
            console.error(`${MOD} Sintel.Core.mostrarOffcanvasSeguro no está disponible`);
        }
        await cargarPagina();
    }

    // Compatibilidad con llamadas anteriores (runId ya no se necesita: la bandeja es global).
    async function mostrarCandidatosPendientes() {
        return mostrarBandejaPendientes({});
    }

    // mostrarListaPendientes() (preview sincronico + create-from-dto + update-inbox-state)
    // se retiro en la Fase 6 del ERP: no tenia llamadores desde que "Sincronizar Buzon"
    // usa la busqueda con staging (mostrarCandidatosPendientes()).

    // ⚠️ CRÍTICO v2.60: Exponer función INMEDIATAMENTE después de definirla
    if (w.AppFacturas) {
        w.AppFacturas.sincronizarCorreo = sincronizarCorreo;
        w.AppFacturas.mostrarBandejaPendientes = mostrarBandejaPendientes;
        w.AppFacturas.escanearPorPeriodos = escanearPorPeriodos;
    }

    /**
     * Validar calidad de extracción de datos del DTO
     * ⚠️ Zero Waste: Detecta datos sospechosos que indican extracción incorrecta
     * 
     * @param {Object} dto - DTO extraído
     * @param {Object} metadata - Metadata del archivo
     * @returns {Object} {calidad: 'alta'|'media'|'baja', advertencias: Array, sugerirXML: boolean}
     */
    function validarCalidadExtraccion(dto, metadata) {
        const advertencias = [];
        let calidad = 'alta';
        let sugerirXML = false;

        // Detectar si es PDF
        const esPDF = metadata?.file_type === 'pdf' || metadata?.mime_type?.includes('pdf');

        // Validar número de factura
        const numero = dto.numero || dto.identificadores?.numero || '';
        if (numero) {
            // Detectar números sospechosos (muy cortos, fragmentos de texto)
            if (numero.length < 3) {
                advertencias.push('El número de factura parece incompleto o incorrecto');
                calidad = 'baja';
                sugerirXML = true;
            } else if (/^[a-z]{1,5}$/i.test(numero) && !/^[A-Z]{2,4}\d+/.test(numero)) {
                // Detectar fragmentos de texto (ej: "imiento" en lugar de "FST-000001")
                advertencias.push('El número de factura parece ser un fragmento de texto extraído incorrectamente');
                calidad = 'baja';
                sugerirXML = true;
            }
        }

        // Validar totales
        const totales = dto.totales || {};
        const total = parseFloat(totales.total || dto.total || 0);
        const subtotal = parseFloat(totales.subtotal || dto.subtotal || 0);
        const impuestos = parseFloat(totales.impuestos || dto.impuestos || 0);

        if (total === 0 && esPDF) {
            advertencias.push('El total de la factura es $0,00 - La extracción del PDF puede ser incorrecta');
            calidad = calidad === 'alta' ? 'media' : 'baja';
            sugerirXML = true;
        }

        if (subtotal === 0 && total > 0 && esPDF) {
            advertencias.push('El subtotal es $0,00 pero el total no - Posible error en la extracción');
            calidad = calidad === 'alta' ? 'media' : 'baja';
        }

        // Validar razón social del emisor (debe tener al menos 3 caracteres)
        const emisorRazonSocial = dto.emisor?.razon_social || '';
        if (emisorRazonSocial && emisorRazonSocial.length < 3) {
            advertencias.push('La razón social del emisor parece incompleta');
            calidad = calidad === 'alta' ? 'media' : 'baja';
        }

        // Validar confidence_score si está disponible
        const confidenceScore = dto.mapping_metadata?.average_confidence || metadata?.confidence_score;
        if (confidenceScore !== undefined && confidenceScore < 0.7) {
            advertencias.push(`La confianza de extracción es baja (${(confidenceScore * 100).toFixed(0)}%)`);
            calidad = calidad === 'alta' ? 'media' : 'baja';
            if (confidenceScore < 0.5) {
                sugerirXML = true;
            }
        }

        // Determinar calidad final
        if (advertencias.length >= 2 || sugerirXML) {
            calidad = 'baja';
        } else if (advertencias.length === 1) {
            calidad = 'media';
        }

        return {
            calidad,
            advertencias,
            sugerirXML,
            esPDF
        };
    }

    /**
     * Mapear campos faltantes a etiquetas legibles y rutas en el DTO
     * @param {string} field - Campo faltante (ej: "emisor.razon_social")
     * @returns {Object} {label: string, path: Array}
     */
    function mapearCampoFaltante(field) {
        const map = {
            'emisor.razon_social': { label: 'Razón Social del Emisor', path: ['emisor', 'razon_social'] },
            'emisor.nit': { label: 'NIT del Emisor', path: ['emisor', 'nit'] },
            'emisor.direccion': { label: 'Dirección del Emisor', path: ['emisor', 'direccion'] },
            'emisor.telefono': { label: 'Teléfono del Emisor', path: ['emisor', 'telefono'] },
            'emisor.email': { label: 'Email del Emisor', path: ['emisor', 'email'] },
            'receptor.razon_social': { label: 'Razón Social del Receptor', path: ['receptor', 'razon_social'] },
            'receptor.nit': { label: 'NIT del Receptor', path: ['receptor', 'nit'] },
            'receptor.direccion': { label: 'Dirección del Receptor', path: ['receptor', 'direccion'] },
            'numero': { label: 'Número de Factura', path: ['numero'] },
            'fecha_emision': { label: 'Fecha de Emisión', path: ['fecha_emision'] },
            'naturaleza': { label: 'Naturaleza (Venta/Compra)', path: ['naturaleza'], type: 'select' },
        };
        
        return map[field] || { label: field.replace(/\./g, ' ').replace(/_/g, ' '), path: field.split('.') };
    }

    /**
     * Obtener valor del DTO desde una ruta anidada
     * @param {Object} dto - DTO
     * @param {Array} path - Ruta al campo (ej: ['emisor', 'razon_social'])
     * @returns {any} Valor del campo o null
     */
    function obtenerValorDTO(dto, path) {
        let current = dto;
        for (const key of path) {
            if (current && typeof current === 'object' && key in current) {
                current = current[key];
            } else {
                return null;
            }
        }
        return current || null;
    }

    /**
     * Establecer valor en el DTO en una ruta anidada
     * @param {Object} dto - DTO
     * @param {Array} path - Ruta al campo (ej: ['emisor', 'razon_social'])
     * @param {any} value - Valor a establecer
     */
    function establecerValorDTO(dto, path, value) {
        let current = dto;
        for (let i = 0; i < path.length - 1; i++) {
            const key = path[i];
            if (!current[key] || typeof current[key] !== 'object') {
                current[key] = {};
            }
            current = current[key];
        }
        current[path[path.length - 1]] = value;
    }

    /**
     * Mostrar formulario dinámico para completar campos faltantes
     * ⚠️ v2.60: Extiende error_injector.js para casos específicos de facturas
     * Permite al usuario completar manualmente campos faltantes antes de persistir
     * 
     * @param {Object} dto - DTO original
     * @param {Array} missingFields - Array de campos faltantes (ej: ['emisor.razon_social'])
     * @param {Object} metadata - Metadata del archivo (para incluir file_content_bytes)
     * @param {Object} calidadExtraccion - Resultado de validarCalidadExtraccion (opcional)
     */
    function mostrarFormularioCamposFaltantes(dto, missingFields, metadata, calidadExtraccion = null) {
        const resultDiv = d.getElementById('upload-result');
        if (!resultDiv) {
            console.error(`${MOD} Contenedor #upload-result no encontrado`);
            return;
        }

        // Si no se proporciona calidadExtraccion, calcularla
        if (!calidadExtraccion) {
            calidadExtraccion = validarCalidadExtraccion(dto, metadata || {});
        }

        // Crear formulario dinámico con advertencias de calidad
        let formHTML = `
            <div class="alert alert-warning mb-3">
                <h6 class="alert-heading">
                    <i class="bi bi-exclamation-triangle me-2"></i>Campos Faltantes Detectados
                </h6>
                <p class="mb-0">El archivo PDF no contiene toda la información necesaria. Por favor, complete los siguientes campos:</p>
            </div>
        `;

        // ⚠️ Advertencia de calidad de extracción si es baja
        if (calidadExtraccion.calidad === 'baja' || calidadExtraccion.advertencias.length > 0) {
            formHTML += `
                <div class="alert alert-danger mb-3">
                    <h6 class="alert-heading">
                        <i class="bi bi-exclamation-circle me-2"></i>Advertencia: Calidad de Extracción Baja
                    </h6>
                    <ul class="mb-2">
                        ${calidadExtraccion.advertencias.map(adv => `<li>${adv}</li>`).join('')}
                    </ul>
                    ${calidadExtraccion.sugerirXML ? `
                        <p class="mb-0">
                            <strong>Recomendación:</strong> Para garantizar el 100% de precisión, 
                            use el botón <strong>"Importar XML"</strong> con el archivo XML UBL 2.1 de la DIAN. 
                            El XML contiene toda la información estructurada sin errores de lectura.
                        </p>
                    ` : ''}
                </div>
            `;
        } else if (calidadExtraccion.calidad === 'media') {
            formHTML += `
                <div class="alert alert-info mb-3">
                    <h6 class="alert-heading">
                        <i class="bi bi-info-circle me-2"></i>Calidad de Extracción Media
                    </h6>
                    <p class="mb-0">${calidadExtraccion.advertencias[0] || 'Algunos datos pueden requerir verificación manual.'}</p>
                </div>
            `;
        }

        formHTML += `<form id="form-campos-faltantes" class="needs-validation" novalidate>`;

        // Generar campos para cada campo faltante
        missingFields.forEach((field) => {
            const campoInfo = mapearCampoFaltante(field);
            const valorActual = obtenerValorDTO(dto, campoInfo.path) || '';
            const fieldId = `field-${field.replace(/\./g, '-')}`;
            
            // ⚠️ v2.61.2: Manejo especial para naturaleza (select) y campos normales (input)
            if (campoInfo.type === 'select' && field === 'naturaleza') {
                // Campo select para naturaleza
                formHTML += `
                    <div class="mb-3">
                        <label for="${fieldId}" class="form-label">
                            ${campoInfo.label} <span class="text-danger">*</span>
                        </label>
                        <select class="form-select" 
                                id="${fieldId}" 
                                name="${field}" 
                                data-path='${JSON.stringify(campoInfo.path)}'
                                required>
                            <option value="">Seleccione...</option>
                            <option value="VENTA" ${valorActual === 'VENTA' ? 'selected' : ''}>Venta (emitida por la empresa)</option>
                            <option value="COMPRA" ${valorActual === 'COMPRA' ? 'selected' : ''}>Compra (recibida por la empresa)</option>
                        </select>
                        <div class="invalid-feedback">
                            Por favor, seleccione la naturaleza de la factura.
                        </div>
                    </div>
                `;
            } else {
                // Campo input normal
                formHTML += `
                    <div class="mb-3">
                        <label for="${fieldId}" class="form-label">
                            ${campoInfo.label} <span class="text-danger">*</span>
                        </label>
                        <input type="text" 
                               class="form-control" 
                               id="${fieldId}" 
                               name="${field}" 
                               value="${valorActual}"
                               data-path='${JSON.stringify(campoInfo.path)}'
                               required>
                        <div class="invalid-feedback">
                            Por favor, complete el campo ${campoInfo.label}.
                        </div>
                    </div>
                `;
            }
        });

        formHTML += `
                <div class="d-flex gap-2">
                    <button type="submit" class="btn btn-primary">
                        <i class="bi bi-save me-2"></i>Guardar Factura
                    </button>
                    <button type="button" class="btn btn-outline-secondary" id="btn-cancelar-campos-faltantes">
                        <i class="bi bi-x me-2"></i>Cancelar
                    </button>
                </div>
            </form>
        `;

        resultDiv.innerHTML = formHTML;

        // Configurar event listener para el botón cancelar
        const btnCancelar = d.getElementById('btn-cancelar-campos-faltantes');
        if (btnCancelar) {
            btnCancelar.addEventListener('click', () => {
                resultDiv.innerHTML = '';
            });
        }

        // Configurar event listener para el formulario
        const form = d.getElementById('form-campos-faltantes');
        if (form) {
            form.addEventListener('submit', async (e) => {
                e.preventDefault();
                e.stopPropagation();

                // Validar formulario
                if (!form.checkValidity()) {
                    form.classList.add('was-validated');
                    return;
                }

                // Crear copia del DTO para no modificar el original
                const dtoCompleto = JSON.parse(JSON.stringify(dto));

                /**
                 * ⚠️ v2.61.2: Limpiar NIT - Eliminar caracteres especiales y dígito de verificación si es necesario
                 * @param {string} nit - NIT con posibles caracteres especiales
                 * @returns {string} NIT limpio
                 */
                function limpiarNIT(nit) {
                    if (!nit) return '';
                    // Eliminar espacios, guiones, puntos y otros caracteres especiales
                    let nitLimpio = nit.replace(/[\s\-\.]/g, '');
                    // Si el backend solo espera el número base (sin dígito de verificación),
                    // eliminar el último dígito si es numérico y el NIT tiene más de 9 caracteres
                    // Nota: Esta lógica puede ajustarse según los requisitos del backend
                    if (nitLimpio.length > 9 && /^\d+$/.test(nitLimpio)) {
                        // Opcional: eliminar último dígito (dígito de verificación)
                        // nitLimpio = nitLimpio.slice(0, -1);
                    }
                    return nitLimpio;
                }

                // ⚠️ v2.61.2: Recopilar valores del formulario y actualizar DTO
                // Asegurar que los objetos anidados (como emisor) se reconstruyan correctamente
                missingFields.forEach((field) => {
                    const fieldId = `field-${field.replace(/\./g, '-')}`;
                    const input = d.getElementById(fieldId);
                    if (input && input.value.trim()) {
                        const campoInfo = mapearCampoFaltante(field);
                        let valor = input.value.trim();
                        
                        // ⚠️ v2.61.2: Limpiar NIT si es un campo de NIT
                        if (field.includes('nit') || field.includes('NIT')) {
                            valor = limpiarNIT(valor);
                        }
                        
                        // ⚠️ v2.61.2: Asegurar que los objetos anidados existan antes de establecer valores
                        // Por ejemplo, si el path es ['emisor', 'nit'], asegurar que dtoCompleto.emisor existe
                        if (campoInfo.path.length > 1) {
                            let current = dtoCompleto;
                            for (let i = 0; i < campoInfo.path.length - 1; i++) {
                                const key = campoInfo.path[i];
                                if (!current[key] || typeof current[key] !== 'object') {
                                    current[key] = {};
                                }
                                current = current[key];
                            }
                        }
                        
                        establecerValorDTO(dtoCompleto, campoInfo.path, valor);
                    }
                });
                
                // ⚠️ v2.61.2: VALIDACIÓN FINAL - Asegurar que emisor y naturaleza estén definidos
                // ⚠️ Sincronización de Naturaleza: Detectar si es AttachedDocument y asignar naturaleza automáticamente
                const esAttachedDocument = metadata?.file_type === 'xml' && (
                    metadata?.document_type === 'AttachedDocument' ||
                    dtoCompleto.metadata?.document_type === 'AttachedDocument' ||
                    dtoCompleto.tipo_documento === 'AttachedDocument'
                );
                
                if (!dtoCompleto.naturaleza || (dtoCompleto.naturaleza !== 'VENTA' && dtoCompleto.naturaleza !== 'COMPRA')) {
                    // ⚠️ v2.61.2: Si es AttachedDocument de la DIAN, generalmente es COMPRA (recibida)
                    if (esAttachedDocument) {
                        dtoCompleto.naturaleza = 'COMPRA';
                        console.log(`${MOD} AttachedDocument detectado, asignando naturaleza: COMPRA`);
                    } else {
                        // Intentar inferir desde el contexto o asignar por defecto
                        // Si el DTO tiene información del receptor y coincide con la empresa, es COMPRA
                        // Por defecto, si no se puede inferir, usar VENTA (más común)
                        dtoCompleto.naturaleza = dtoCompleto.naturaleza || 'VENTA';
                        console.log(`${MOD} Naturaleza no definida, asignando por defecto: ${dtoCompleto.naturaleza}`);
                    }
                }
                
                // ⚠️ v2.61.2: ALINEACIÓN - Validar que emisor.nit y emisor.razon_social sean obligatorios
                if (!dtoCompleto.emisor) {
                    dtoCompleto.emisor = {};
                }
                
                // ⚠️ v2.61.2: Obtener referencia al botón antes de las validaciones
                const submitBtn = form.querySelector('button[type="submit"]');
                const originalBtnText = submitBtn ? submitBtn.innerHTML : '';
                
                // Validar que emisor tenga al menos nit o razon_social (ambos son recomendados)
                if (!dtoCompleto.emisor.nit && !dtoCompleto.emisor.razon_social) {
                    console.error(`${MOD} DTO incompleto: emisor no tiene nit ni razon_social`);
                    if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                        w.SintelFeedback.error('Error: El emisor debe tener al menos NIT o Razón Social');
                    }
                    if (submitBtn) {
                        submitBtn.disabled = false;
                        submitBtn.innerHTML = originalBtnText;
                    }
                    return;
                }
                
                // ⚠️ v2.61.2: ALINEACIÓN - Asegurar que ambos campos estén presentes antes de persistir
                // Si falta alguno, mostrar formulario de campos faltantes
                if (!dtoCompleto.emisor.nit || !dtoCompleto.emisor.razon_social) {
                    console.warn(`${MOD} Emisor incompleto: nit=${!!dtoCompleto.emisor.nit}, razon_social=${!!dtoCompleto.emisor.razon_social}`);
                    const camposFaltantes = [];
                    if (!dtoCompleto.emisor.nit) camposFaltantes.push('emisor.nit');
                    if (!dtoCompleto.emisor.razon_social) camposFaltantes.push('emisor.razon_social');
                    
                    if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                        w.SintelFeedback.warning('El emisor debe tener tanto NIT como Razón Social');
                    }
                    
                    // Mostrar formulario con campos faltantes
                    // ⚠️ v2.61.2: Obtener calidadExtraccion si no está disponible
                    let calidadExtraccionLocal = calidadExtraccion;
                    if (!calidadExtraccionLocal) {
                        calidadExtraccionLocal = validarCalidadExtraccion(dtoCompleto, metadata || {});
                    }
                    mostrarFormularioCamposFaltantes(dtoCompleto, camposFaltantes, metadata || {}, calidadExtraccionLocal);
                    if (submitBtn) {
                        submitBtn.disabled = false;
                        submitBtn.innerHTML = originalBtnText;
                    }
                    return;
                }

                // Mostrar loading
                if (submitBtn) {
                    submitBtn.disabled = true;
                    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Guardando...';
                }

                try {
                    // Enviar DTO completo al endpoint create-from-dto/
                    let persistRes;
                    if (w.facturasAPI && typeof w.facturasAPI.createFacturaFromDTO === 'function') {
                        const fileContentBytesB64 = metadata?.file_content_bytes || null;
                        const fileType = metadata?.file_type || 'pdf';
                        persistRes = await w.facturasAPI.createFacturaFromDTO(dtoCompleto, true, fileContentBytesB64, fileType);
                    } else if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
                        persistRes = await w.Sintel.Core.Http.request('POST', '/api/v1/facturas/create-from-dto/', {
                            dto: dtoCompleto,
                            persist_anexos: true,
                            file_content_bytes: metadata?.file_content_bytes || null,
                            file_type: metadata?.file_type || 'pdf',
                        });
                    } else {
                        console.error(`${MOD} No hay API disponible para persistir factura`);
                        if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                            w.SintelFeedback.error('Error: API no disponible para persistir');
                        }
                        submitBtn.disabled = false;
                        submitBtn.innerHTML = originalBtnText;
                        return;
                    }

                    if (!persistRes.ok) {
                        // Mostrar errores en el formulario
                        if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                            w.UIManager.handleError(persistRes, MOD, {
                                errorContainerSelector: '#upload-result'
                            });
                        } else {
                            alert(persistRes.data?.message || persistRes.data?.error || 'Error al guardar la factura');
                        }
                        submitBtn.disabled = false;
                        submitBtn.innerHTML = originalBtnText;
                        return;
                    }

                    // ⚠️ Éxito: Cerrar Offcanvas y recargar tabla
                    hideOffcanvas();

                    // Feedback visual
                    if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
                        const facturaNum = persistRes.data?.numero || persistRes.data?.id || 'N/A';
                        w.SintelFeedback.success(`Factura ${facturaNum} guardada con éxito`);
                    }

                    // Recargar tabla
                    recargar();
                } catch (error) {
                    console.error(`${MOD} Error al guardar factura con campos completados:`, error);
                    if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                        w.SintelFeedback.error('Error inesperado al guardar la factura');
                    }
                    submitBtn.disabled = false;
                    submitBtn.innerHTML = originalBtnText;
                }
            });
        }
    }

    /**
     * Manejar respuesta de subida de archivo vía HTMX
     * ⚠️ v2.60: Flujo completo - Parsear y persistir automáticamente
     * 
     * Flujo:
     * 1. Endpoint universal parsea el archivo (solo DTO, no persiste)
     * 2. Si hay campos faltantes, mostrar formulario dinámico
     * 3. Si no es preview y no hay campos faltantes, persistir automáticamente vía create-from-dto
     * 4. Cerrar Offcanvas y recargar tabla
     * 
     * @param {Event} event - Evento HTMX
     */
    async function manejarSubidaArchivo(event) {
        const target = event.detail.target;
        if (!target || target.id !== 'upload-result') {
            return;
        }

        const response = event.detail.xhr;
        if (!response) {
            return;
        }

        try {
            const data = typeof response.response === 'string' 
                ? JSON.parse(response.response) 
                : response.response;

            // ⚠️ v2.60: Manejar errores 422 con missing_fields - Mostrar formulario dinámico
            if (data.error && data.missing_fields && Array.isArray(data.missing_fields) && data.missing_fields.length > 0) {
                // Es un error de validación con campos faltantes - Mostrar formulario dinámico
                const dto = data.dto || {};
                const missingFields = data.missing_fields;
                
                console.log(`${MOD} Campos faltantes detectados en respuesta 422: ${missingFields.join(', ')}`);
                
                // Validar calidad de extracción antes de mostrar formulario
                const calidadExtraccion = validarCalidadExtraccion(dto, data.metadata || {});
                
                // Mostrar formulario de campos faltantes con advertencias de calidad
                // ⚠️ Pasar calidadExtraccion para que el formulario muestre las advertencias correctamente
                mostrarFormularioCamposFaltantes(dto, missingFields, data.metadata || {}, calidadExtraccion);
                
                // Mostrar advertencia en feedback si la calidad es muy baja
                if (calidadExtraccion.calidad === 'baja' && calidadExtraccion.sugerirXML) {
                    const errorDiv = d.getElementById('factura-feedback');
                    if (errorDiv) {
                        errorDiv.innerHTML = `
                            <strong>Advertencia:</strong> La extracción del PDF tiene problemas de calidad. 
                            Se recomienda usar el archivo XML UBL 2.1 para garantizar precisión del 100%.
                        `;
                        errorDiv.classList.remove('d-none');
                        errorDiv.classList.add('alert-warning');
                    }
                }
                
                return; // No procesar más, el formulario ya se mostró
            }

            if (data.error) {
                // Mostrar error genérico
                const errorDiv = d.getElementById('factura-feedback');
                if (errorDiv) {
                    errorDiv.textContent = data.message || data.error || 'Error al procesar el archivo';
                    errorDiv.classList.remove('d-none');
                }

                if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                    w.SintelFeedback.error(data.message || data.error || 'Error al procesar el archivo');
                }
                return;
            }

            // ⚠️ v2.61.3: El endpoint upload-ubl puede retornar {id, persisted:true} (persistencia directa)
            // o {dto, missing_fields} (parseo sin persistir). Se usa data.id como indicador fiable.
            // Si el usuario no marcó "preview" y no hay id devuelto, persistir automáticamente vía create-from-dto
            const previewMode = d.getElementById('previewMode')?.checked || false;
            const dto = data.dto || data;
            const missingFields = data.missing_fields || [];

            // ⚠️ Zero Waste: Validar calidad de extracción antes de procesar
            const calidadExtraccion = validarCalidadExtraccion(dto, data.metadata || {});
            
            // ⚠️ PRIORIDAD: Si hay campos faltantes, mostrar formulario dinámico para completarlos
            // El formulario ya incluye las advertencias de calidad, así que se muestra todo junto
            // ⚠️ v2.61.2 FIX: Usar !data.id en vez de !data.persisted para detectar si ya fue persistido
            if (!previewMode && dto && !data.id && missingFields.length > 0) {
                console.log(`${MOD} Campos faltantes detectados: ${missingFields.join(', ')}`);
                // Pasar calidadExtraccion para que el formulario muestre las advertencias correctamente
                mostrarFormularioCamposFaltantes(dto, missingFields, data.metadata || {}, calidadExtraccion);
                return; // No persistir automáticamente, esperar que el usuario complete el formulario
            }
            
            // Si la calidad es muy baja y sugiere XML, mostrar advertencia (solo si NO hay campos faltantes)
            // ⚠️ NOTA: Si hay campos faltantes, ya se mostró el formulario arriba con las advertencias
            if (calidadExtraccion.calidad === 'baja' && calidadExtraccion.sugerirXML && !previewMode && missingFields.length === 0) {
                const resultDiv = d.getElementById('upload-result');
                if (resultDiv) {
                    let advertenciaHTML = `
                        <div class="alert alert-danger mb-3">
                            <h6 class="alert-heading">
                                <i class="bi bi-exclamation-circle me-2"></i>Advertencia: Calidad de Extracción Muy Baja
                            </h6>
                            <ul class="mb-2">
                                ${calidadExtraccion.advertencias.map(adv => `<li>${adv}</li>`).join('')}
                            </ul>
                            <p class="mb-2">
                                <strong>Recomendación:</strong> El parser de PDF no pudo extraer correctamente los datos. 
                                Para garantizar el 100% de precisión, use el botón <strong>"Importar XML"</strong> 
                                con el archivo XML UBL 2.1 de la DIAN.
                            </p>
                            <div class="d-flex gap-2">
                                <button type="button" class="btn btn-outline-primary" onclick="document.getElementById('upload-result').innerHTML = ''; AppFacturas.subirNueva();">
                                    <i class="bi bi-file-code me-2"></i>Importar XML UBL 2.1
                                </button>
                                <button type="button" class="btn btn-outline-secondary" onclick="document.getElementById('upload-result').innerHTML = '';">
                                    <i class="bi bi-x me-2"></i>Cerrar
                                </button>
                            </div>
                        </div>
                    `;
                    resultDiv.innerHTML = advertenciaHTML;
                    return; // No persistir automáticamente si la calidad es muy baja
                }
            }

            if (!previewMode && dto && !data.id) {
                // ⚠️ v2.61.2 FIX: Usar !data.id (no !data.persisted) para detectar si aún no fue persistido
                // ⚠️ v2.61.2: VALIDACIÓN PREVENTIVA - Asegurar estructura mínima antes de persistir
                // La API requiere que emisor y naturaleza estén definidos para procesar la persistencia
                
                // ⚠️ v2.61.2: Validación de Etiquetas - Buscar NIT en rutas alternativas para AttachedDocument
                // Si es AttachedDocument y no se encuentra emisor.nit, intentar buscar en SenderParty
                const esAttachedDocument = data.metadata?.file_type === 'xml' && (
                    data.metadata?.document_type === 'AttachedDocument' ||
                    dto.metadata?.document_type === 'AttachedDocument' ||
                    dto.tipo_documento === 'AttachedDocument'
                );
                
                // Si es AttachedDocument y falta emisor.nit, intentar extraer desde metadata o rutas alternativas
                if (esAttachedDocument && (!dto.emisor || !dto.emisor.nit)) {
                    // Buscar NIT en metadata o rutas alternativas (SenderParty: cac:SenderParty//cbc:CompanyID)
                    const nitAlternativo = data.metadata?.sender_party_nit || 
                                         data.metadata?.emisor_nit ||
                                         data.metadata?.sender_company_id ||
                                         dto.metadata?.sender_party_nit ||
                                         dto.metadata?.emisor_nit ||
                                         dto.metadata?.sender_company_id;
                    
                    if (nitAlternativo) {
                        if (!dto.emisor) {
                            dto.emisor = {};
                        }
                        if (!dto.emisor.nit) {
                            dto.emisor.nit = nitAlternativo;
                            console.log(`${MOD} NIT encontrado en ruta alternativa (SenderParty/CompanyID): ${nitAlternativo}`);
                        }
                    }
                }
                
                const tieneEmisor = dto.emisor && (
                    dto.emisor.nit || 
                    dto.emisor.razon_social || 
                    (typeof dto.emisor === 'object' && Object.keys(dto.emisor).length > 0)
                );
                
                // ⚠️ v2.61.2: Sincronización de Naturaleza - Asignar automáticamente si es AttachedDocument
                let tieneNaturaleza = dto.naturaleza && (dto.naturaleza === 'VENTA' || dto.naturaleza === 'COMPRA');
                
                if (!tieneNaturaleza && esAttachedDocument) {
                    // AttachedDocument de la DIAN generalmente es COMPRA (recibida)
                    dto.naturaleza = 'COMPRA';
                    tieneNaturaleza = true;
                    console.log(`${MOD} AttachedDocument detectado, naturaleza asignada automáticamente: COMPRA`);
                }
                
                if (!tieneEmisor || !tieneNaturaleza) {
                    console.warn(`${MOD} DTO no tiene estructura mínima requerida. Emisor: ${tieneEmisor}, Naturaleza: ${tieneNaturaleza}`);
                    
                    // Si falta emisor o naturaleza, mostrar formulario de campos faltantes
                    const camposFaltantes = [];
                    if (!tieneEmisor) {
                        // ⚠️ v2.61.2: ALINEACIÓN - Ambos campos son obligatorios
                        camposFaltantes.push('emisor.nit', 'emisor.razon_social');
                    }
                    if (!tieneNaturaleza) {
                        camposFaltantes.push('naturaleza');
                    }
                    
                    // Agregar campos faltantes adicionales si existen
                    if (missingFields && Array.isArray(missingFields)) {
                        camposFaltantes.push(...missingFields.filter(f => !camposFaltantes.includes(f)));
                    }
                    
                    mostrarFormularioCamposFaltantes(dto, camposFaltantes, data.metadata || {}, calidadExtraccion);
                    return; // No persistir automáticamente, esperar que el usuario complete el formulario
                }
                
                // ⚠️ v2.61.2: ALINEACIÓN - Validación final antes de persistir
                // Asegurar que emisor.nit y emisor.razon_social estén presentes
                if (!dto.emisor.nit || !dto.emisor.razon_social) {
                    console.warn(`${MOD} Emisor incompleto antes de persistir: nit=${!!dto.emisor.nit}, razon_social=${!!dto.emisor.razon_social}`);
                    const camposFaltantes = [];
                    if (!dto.emisor.nit) camposFaltantes.push('emisor.nit');
                    if (!dto.emisor.razon_social) camposFaltantes.push('emisor.razon_social');
                    
                    mostrarFormularioCamposFaltantes(dto, camposFaltantes, data.metadata || {}, calidadExtraccion);
                    return;
                }
                
                // Persistir automáticamente vía create-from-dto (sin campos faltantes)
                console.log(`${MOD} Persistiendo factura desde DTO...`);
                
                let persistRes;
                if (w.facturasAPI && typeof w.facturasAPI.createFacturaFromDTO === 'function') {
                    const fileContentBytesB64 = data.metadata?.file_content_bytes || null;
                    const fileType = data.metadata?.file_type || 'xml';
                    persistRes = await w.facturasAPI.createFacturaFromDTO(dto, true, fileContentBytesB64, fileType);
                } else if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
                    persistRes = await w.Sintel.Core.Http.request('POST', '/api/v1/facturas/create-from-dto/', {
                        dto: dto,
                        persist_anexos: true,
                        file_content_bytes: data.metadata?.file_content_bytes || null,
                        file_type: data.metadata?.file_type || 'xml',
                    });
                } else {
                    console.error(`${MOD} No hay API disponible para persistir factura`);
                    if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                        w.SintelFeedback.error('Error: API no disponible para persistir');
                    }
                    return;
                }

                if (!persistRes.ok) {
                    if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                        w.UIManager.handleError(persistRes, MOD);
                    } else {
                        alert(persistRes.data?.message || persistRes.data?.error || 'Error al guardar la factura');
                    }
                    return;
                }

                // ⚠️ Éxito: Cerrar Offcanvas y recargar tabla
                hideOffcanvas();

                // Feedback visual
                if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
                    const facturaNum = persistRes.data?.numero || persistRes.data?.id || 'N/A';
                    w.SintelFeedback.success(`Factura ${facturaNum} procesada y guardada con éxito`);
                }

                // Recargar tabla
                recargar();
            } else if (previewMode) {
                // Solo preview: mostrar DTO sin persistir con validación de calidad
                const resultDiv = d.getElementById('upload-result');
                if (resultDiv && dto) {
                    const numero = dto.numero || dto.identificadores?.numero || 'N/A';
                    const total = dto.total || dto.totales?.total || '0.00';
                    const calidadExtraccion = validarCalidadExtraccion(dto, data.metadata || {});
                    
                    let previewHTML = `
                        <div class="alert alert-info">
                            <h6>Vista Previa del Documento</h6>
                            <p><strong>Número:</strong> ${numero}</p>
                            <p><strong>Total:</strong> $${total}</p>
                    `;

                    // Mostrar advertencias de calidad si existen
                    if (calidadExtraccion.calidad === 'baja' || calidadExtraccion.advertencias.length > 0) {
                        previewHTML += `
                            <hr class="my-2">
                            <div class="alert alert-warning mb-0">
                                <h6 class="alert-heading small">
                                    <i class="bi bi-exclamation-triangle me-2"></i>Advertencias de Calidad
                                </h6>
                                <ul class="mb-0 small">
                                    ${calidadExtraccion.advertencias.map(adv => `<li>${adv}</li>`).join('')}
                                </ul>
                                ${calidadExtraccion.sugerirXML ? `
                                    <p class="mb-0 mt-2 small">
                                        <strong>Recomendación:</strong> Use el archivo XML UBL 2.1 para garantizar precisión del 100%.
                                    </p>
                                ` : ''}
                            </div>
                        `;
                    }

                    previewHTML += `
                            <hr class="my-2">
                            <p class="mb-0"><small>Este documento no ha sido guardado. Desmarca "Modo preview" para guardarlo.</small></p>
                        </div>
                    `;

                    resultDiv.innerHTML = previewHTML;
                }
                
                if (w.SintelFeedback && typeof w.SintelFeedback.info === 'function') {
                    w.SintelFeedback.info('Documento parseado correctamente (modo preview - no persistido)');
                }
            } else if (data.id || data.numero || data.persisted) {
                // Ya persistido (endpoint alternativo)
                hideOffcanvas();

                if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
                    w.SintelFeedback.success('Factura procesada con éxito');
                }

                recargar();
            }
        } catch (error) {
            console.error(`${MOD} Error procesando respuesta de subida:`, error);
            if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                w.SintelFeedback.error('Error al procesar la respuesta del servidor');
            }
        }
    }

    /**
     * Manejar errores de HTMX en subida de archivo
     * ⚠️ v2.60: Extiende error_injector.js para casos específicos de facturas
     * ⚠️ CASO ESPECIAL: Si hay missing_fields, mostrar formulario dinámico en lugar de solo error
     * @param {Event} event - Evento HTMX (htmx:responseError)
     */
    function manejarErrorSubida(event) {
        const target = event.detail.target;
        if (!target || target.id !== 'upload-result') {
            return; // Solo manejar errores en el contenedor de resultados de subida
        }

        const xhr = event.detail.xhr;
        if (!xhr) {
            return;
        }

        // Intentar extraer datos del error
        let errorData = null;
        try {
            const responseText = xhr?.responseText || '';
            if (responseText) {
                errorData = JSON.parse(responseText);
            }
        } catch (e) {
            // Si no es JSON, dejar que error_injector.js maneje el error genérico
            return;
        }

        // ⚠️ CASO ESPECIAL: Si hay missing_fields, mostrar formulario dinámico
        // Esto extiende la funcionalidad de error_injector.js para casos específicos de facturas
        if (errorData && errorData.missing_fields && Array.isArray(errorData.missing_fields) && errorData.missing_fields.length > 0) {
            const dto = errorData.dto || {};
            const missingFields = errorData.missing_fields;
            
            console.log(`${MOD} Error 422 con campos faltantes: ${missingFields.join(', ')}`);
            
            // Ocultar el error básico de error_injector.js (ya que mostraremos el formulario)
            if (w.ErrorHandler && typeof w.ErrorHandler.reset === 'function') {
                w.ErrorHandler.reset();
            }
            
            // Validar calidad de extracción
            const calidadExtraccion = validarCalidadExtraccion(dto, errorData.metadata || {});
            
            // Mostrar formulario de campos faltantes con advertencias de calidad
            mostrarFormularioCamposFaltantes(dto, missingFields, errorData.metadata || {}, calidadExtraccion);
            
            // No procesar más, el formulario ya se mostró
            return;
        }
        
        // Para otros errores, dejar que error_injector.js los maneje
        // (no hacer nada aquí, error_injector.js ya los procesó)
    }

    /**
     * Configurar event listeners para HTMX
     */
    function initHTMXListeners() {
        // afterSettle: DOM estable tras swap — no usar afterSwap (skill htmx.md §12, AGENTS.md §26)
        d.body.addEventListener('htmx:afterSettle', manejarSubidaArchivo);

        // Errores de subida
        d.body.addEventListener('htmx:responseError', manejarErrorSubida);

        // Reinicializar Offcanvas cuando se carga via HTMX — afterSettle garantiza DOM listo
        d.body.addEventListener('htmx:afterSettle', (event) => {
            const target = event.detail.target;
            if (target && target.id === OFFCANVAS_CONTAINER_ID) {
                const offcanvasEl = d.getElementById(OFFCANVAS_ID);
                if (offcanvasEl) {
                    initOffcanvas(offcanvasEl);
                }
            }
        });

        console.log(`${MOD} Event listeners de HTMX configurados`);
    }

    /**
     * Configurar event delegation para botones en el Offcanvas
     */
    function initOffcanvasEvents() {
        // ⚠️ Event Delegation: Escuchar clics en el contenedor del Offcanvas
        const container = d.getElementById(OFFCANVAS_CONTAINER_ID);
        if (!container) {
            return;
        }

        container.addEventListener('click', (e) => {
            // Botón eliminar factura
            const btnEliminar = e.target.closest('[data-action="eliminar-factura"]');
            if (btnEliminar) {
                e.preventDefault();
                e.stopPropagation();

                const facturaId = btnEliminar.getAttribute('data-factura-id');
                if (facturaId) {
                    eliminar(parseInt(facturaId));
                }
                return;
            }

            // Botón ver PDF
            const btnVerPDF = e.target.closest('[data-action="ver-pdf"]');
            if (btnVerPDF) {
                // El enlace ya tiene target="_blank", no necesitamos hacer nada
                // Solo loguear para debugging
                console.log(`${MOD} Abriendo PDF de factura`);
                return;
            }

            // Botón ver XML
            const btnVerXML = e.target.closest('[data-action="ver-xml"]');
            if (btnVerXML) {
                // El enlace ya tiene target="_blank", no necesitamos hacer nada
                console.log(`${MOD} Abriendo XML de factura`);
                return;
            }
        });

        console.log(`${MOD} Event delegation del Offcanvas configurado`);
    }

    /**
     * Configurar event delegation para botones en la toolbar de facturas
     * ⚠️ v2.60: Maneja botones de la lista (subir, actualizar, sincronizar)
     */
    function initToolbarEvents() {
        // ⚠️ Event Delegation: Escuchar clics en el contenedor de la toolbar
        // ⚠️ v2.60: Soporta tanto data-action como onclick (compatibilidad)
        const toolbar = d.getElementById('toolbar-facturas');
        if (!toolbar) {
            console.warn(`${MOD} Toolbar #toolbar-facturas no encontrada`);
            return;
        }

        // Remover listener anterior si existe (evitar duplicados)
        if (toolbar._toolbarClickHandler) {
            toolbar.removeEventListener('click', toolbar._toolbarClickHandler);
        }

        // Crear nuevo handler
        toolbar._toolbarClickHandler = async (e) => {
            // Botón subir factura (data-action o ID)
            const btnSubir = e.target.closest('[data-action="subir-factura"], #btn-subir-factura');
            if (btnSubir) {
                e.preventDefault();
                e.stopPropagation();
                
                // ⚠️ v2.61.2: Protección contra doble click - deshabilitar botón mientras se procesa
                if (btnSubir.disabled || btnSubir.classList.contains('processing')) {
                    console.log(`${MOD} Botón "Subir Factura" ya está procesando, ignorando click`);
                    return;
                }
                
                // Marcar como procesando
                btnSubir.disabled = true;
                btnSubir.classList.add('processing');
                const originalHTML = btnSubir.innerHTML;
                btnSubir.innerHTML = '<i class="bi bi-hourglass-split"></i> Cargando...';
                
                try {
                    console.log(`${MOD} Botón "Subir Factura" clickeado`);
                    await subirNueva();
                } catch (error) {
                    console.error(`${MOD} Error al subir factura:`, error);
                    if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                        w.UIManager.handleError({ ok: false, status: 500, data: { detail: 'Error al cargar el formulario' } }, MOD);
                    }
                } finally {
                    // Restaurar estado del botón
                    btnSubir.disabled = false;
                    btnSubir.classList.remove('processing');
                    btnSubir.innerHTML = originalHTML;
                }
                return;
            }

            // Botón actualizar/refresh (data-action o ID)
            const btnRefresh = e.target.closest('[data-action="refresh-facturas"], #btn-refresh-facturas');
            if (btnRefresh) {
                e.preventDefault();
                e.stopPropagation();
                
                // ⚠️ v2.61.2: Protección contra doble click
                if (btnRefresh.disabled || btnRefresh.classList.contains('processing')) {
                    return;
                }
                
                btnRefresh.disabled = true;
                btnRefresh.classList.add('processing');
                const originalHTML = btnRefresh.innerHTML;
                btnRefresh.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                
                try {
                    console.log(`${MOD} Botón "Actualizar" clickeado`);
                    refreshGrid();
                } finally {
                    // Restaurar después de un breve delay
                    setTimeout(() => {
                        btnRefresh.disabled = false;
                        btnRefresh.classList.remove('processing');
                        btnRefresh.innerHTML = originalHTML;
                    }, 500);
                }
                return;
            }

            // Botón sincronizar correo (data-action o ID)
            const btnSync = e.target.closest('[data-action="sync-mail"], #btn-sync-mail');
            if (btnSync) {
                e.preventDefault();
                e.stopPropagation();
                
                // ⚠️ v2.61.2: Protección contra doble click
                if (btnSync.disabled || btnSync.classList.contains('processing')) {
                    return;
                }
                
                btnSync.disabled = true;
                btnSync.classList.add('processing');
                const spinner = d.getElementById('sync-spinner');
                if (spinner) {
                    spinner.classList.remove('d-none');
                }
                
                try {
                    console.log(`${MOD} Botón "Sincronizar Buzón" clickeado`);
                    await sincronizarCorreo();
                } finally {
                    // Restaurar estado
                    btnSync.disabled = false;
                    btnSync.classList.remove('processing');
                    if (spinner) {
                        spinner.classList.add('d-none');
                    }
                }
                return;
            }

            // Botón "Procesar Bandeja Completa" (ejecución asíncrona Celery, sin límite)
            // Escaneo completo del buzon por periodos (el motor encadena lotes y meses)
            const btnEscanear = e.target.closest('[data-action="escanear-correo"], #btn-escanear-correo');
            if (btnEscanear) {
                e.preventDefault();
                e.stopPropagation();
                await escanearPorPeriodos();
                return;
            }

            // Bandeja de pendientes del correo: documentos hallados que siguen esperando accion (de cualquier busqueda)
            const btnBandeja = e.target.closest('[data-action="bandeja-correo"], #btn-bandeja-correo');
            if (btnBandeja) {
                e.preventDefault();
                e.stopPropagation();
                await mostrarBandejaPendientes({});
                return;
            }

            // MAIL-18: Botón "Historial de Ingestas" -- abre el offcanvas y carga runs recientes
            const btnHistorial = e.target.closest('[data-action="historial-ingestas"], #btn-historial-ingestas');
            if (btnHistorial) {
                e.preventDefault();
                e.stopPropagation();
                await abrirHistorialIngestas();
                return;
            }

            // 2026-10-31: "PDF de factura sin XML" -- pide el buzón (igual que sincronizar) y lista
            const btnPdfSinXml = e.target.closest('[data-action="pdf-sin-xml"], #btn-pdf-sin-xml');
            if (btnPdfSinXml) {
                e.preventDefault();
                e.stopPropagation();
                await abrirPdfSinXml();
                return;
            }
        };

        toolbar.addEventListener('click', toolbar._toolbarClickHandler);
        console.log(`${MOD} Event listeners de toolbar configurados`);
    }

    /**
     * MAIL-18: Estados/iconos de ProcessingStatus para la UX de Historial de Ingestas.
     * Mismo vocabulario que apps.services.document_intake.contracts.ProcessingStatus --
     * no se inventa uno nuevo en el frontend.
     */
    const ESTADO_ICONOS = {
        SUCCESS: { icon: 'bi-check-circle-fill', color: 'text-success', label: 'Importada' },
        DUPLICATE: { icon: 'bi-arrow-repeat', color: 'text-info', label: 'Ya existía' },
        PARTIAL_SUCCESS: { icon: 'bi-exclamation-circle-fill', color: 'text-warning', label: 'Parcial' },
        REQUIRES_REVIEW: { icon: 'bi-exclamation-triangle-fill', color: 'text-warning', label: 'Requiere revisión' },
        INVALID: { icon: 'bi-x-circle-fill', color: 'text-danger', label: 'Inválido' },
        FAILED: { icon: 'bi-x-circle-fill', color: 'text-danger', label: 'Error' },
        PARTIAL: { icon: 'bi-exclamation-circle-fill', color: 'text-warning', label: 'Parcial' },
        PENDING: { icon: 'bi-hourglass-split', color: 'text-muted', label: 'Pendiente' },
        RUNNING: { icon: 'bi-arrow-repeat', color: 'text-primary', label: 'En curso' },
        SEARCHING: { icon: 'bi-search', color: 'text-primary', label: 'Buscando...' },
        READY_FOR_REVIEW: { icon: 'bi-clipboard-check-fill', color: 'text-success', label: 'Listo para revisar' },
        CANCELED: { icon: 'bi-slash-circle-fill', color: 'text-muted', label: 'Cancelado' },
        CANCEL_REQUESTED: { icon: 'bi-hourglass-split', color: 'text-muted', label: 'Cancelando...' },
        ABORTED: { icon: 'bi-x-circle-fill', color: 'text-danger', label: 'Abortado' },
    };

    /**
     * Estados de MailIngestionCandidate (2026-10-31): distintos de ESTADO_ICONOS, que son de
     * DocumentProcessing/MailIngestionRun. Un candidato que sigue en la bandeja nunca llega a
     * tener DocumentProcessing (solo se crea al pulsar "Cargar"), por eso el detalle de un run
     * usa este mapa, no el de arriba.
     */
    const CANDIDATO_ESTADO_ICONOS = {
        DETECTED: { icon: 'bi-hourglass-split', color: 'text-muted', label: 'Detectado' },
        READY: { icon: 'bi-inbox-fill', color: 'text-primary', label: 'En la bandeja de pendientes' },
        PROCESSING: { icon: 'bi-arrow-repeat', color: 'text-primary', label: 'Procesando' },
        IMPORTED: { icon: 'bi-check-circle-fill', color: 'text-success', label: 'Importado' },
        ALREADY_IMPORTED: { icon: 'bi-check-circle-fill', color: 'text-success', label: 'Ya estaba importado' },
        DUPLICATE: { icon: 'bi-arrow-repeat', color: 'text-info', label: 'Ya existía' },
        REQUIRES_REVIEW: { icon: 'bi-exclamation-triangle-fill', color: 'text-warning', label: 'Requiere revisión' },
        REJECTED: { icon: 'bi-x-circle-fill', color: 'text-danger', label: 'Rechazado' },
        FAILED: { icon: 'bi-x-circle-fill', color: 'text-danger', label: 'Error' },
        UNSUPPORTED_FORMAT: { icon: 'bi-file-earmark-x-fill', color: 'text-muted', label: 'Formato no soportado' },
        IGNORED: { icon: 'bi-eye-slash-fill', color: 'text-muted', label: 'Retirado de la bandeja' },
    };

    /**
     * MAIL-18: escapa texto antes de interpolarlo en innerHTML. filename/error_message
     * vienen de correos externos (nombre de adjunto, mensajes de parseo) -- contenido
     * no confiable, nunca se inserta crudo en el DOM.
     */
    function _escapeHtml(str) {
        if (str === null || str === undefined) return '';
        const div = d.createElement('div');
        div.textContent = String(str);
        return div.innerHTML;
    }

    function _fmtFecha(iso) {
        if (!iso) return '—';
        try {
            return new Date(iso).toLocaleString('es-CO', { dateStyle: 'short', timeStyle: 'short' });
        } catch (e) {
            return iso;
        }
    }

    /**
     * MAIL-18: abre el offcanvas de historial y carga los runs recientes.
     * Nunca muestra "Ejecución exitosa" cuando imported=0 y errors>0 -- el resumen
     * refleja los contadores reales (counts), igual que hace el backend (FASE 2).
     */
    async function abrirHistorialIngestas() {
        const listEl = d.getElementById('historial-ingestas-list');
        const offcanvasEl = d.getElementById('offcanvas-historial-ingestas');
        if (!listEl || !offcanvasEl) {
            console.warn(`${MOD} Offcanvas de historial de ingestas no encontrado en el DOM`);
            return;
        }

        if (w.Sintel && w.Sintel.Core && typeof w.Sintel.Core.mostrarOffcanvasSeguro === 'function') {
            w.Sintel.Core.mostrarOffcanvasSeguro(offcanvasEl);
        }

        listEl.innerHTML = '<div class="text-center text-muted p-4"><div class="spinner-border spinner-border-sm me-2" role="status"></div>Cargando...</div>';

        if (!w.facturasAPI || typeof w.facturasAPI.listMailRuns !== 'function') {
            listEl.innerHTML = '<div class="text-center text-danger p-4">API no disponible</div>';
            return;
        }

        const res = await w.facturasAPI.listMailRuns();
        if (!res.ok) {
            listEl.innerHTML = `<div class="text-center text-danger p-4">Error al cargar historial: ${_escapeHtml(res.data?.detail || res.status)}</div>`;
            return;
        }

        const runs = res.data?.results || res.data || [];
        if (runs.length === 0) {
            listEl.innerHTML = '<div class="text-center text-muted p-4">Sin ejecuciones registradas todavía.</div>';
            return;
        }

        listEl.innerHTML = runs.map((run) => {
            const c = run.counts || {};
            const imported = c.imported || 0;
            const duplicates = c.duplicates || 0;
            const errors = c.errors || 0;
            const xmlDetected = c.xml_detected || 0;
            const estado = ESTADO_ICONOS[run.status] || ESTADO_ICONOS.PENDING;
            return `
              <button type="button" class="list-group-item list-group-item-action py-3"
                      data-run-uuid="${run.uuid}" data-action="ver-detalle-ingesta">
                <div class="d-flex justify-content-between align-items-start mb-1">
                  <span class="fw-semibold"><i class="bi bi-envelope me-1"></i>${_fmtFecha(run.started_at)}</span>
                  <span class="${estado.color}"><i class="bi ${estado.icon} me-1"></i>${estado.label}</span>
                </div>
                <div class="small text-muted mb-1">${xmlDetected} documento(s) detectado(s)</div>
                <div class="d-flex gap-2 flex-wrap">
                  ${imported ? `<span class="badge text-bg-success">${imported} importado(s)</span>` : ''}
                  ${duplicates ? `<span class="badge text-bg-info">${duplicates} duplicado(s)</span>` : ''}
                  ${errors ? `<span class="badge text-bg-danger">${errors} error(es)</span>` : ''}
                  ${!imported && !duplicates && !errors ? '<span class="badge text-bg-secondary">Sin resultados</span>' : ''}
                </div>
                <div class="small text-muted mt-1"><i class="bi bi-chevron-right"></i> Ver detalle</div>
              </button>
            `;
        }).join('');

        listEl.querySelectorAll('[data-action="ver-detalle-ingesta"]').forEach((btn) => {
            btn.addEventListener('click', () => abrirDetalleIngesta(btn.dataset.runUuid));
        });
    }

    /**
     * MAIL-18 (corregido 2026-10-31): abre el offcanvas de detalle de un run mostrando sus
     * CANDIDATOS (MailIngestionCandidate), no solo lo ya importado. Antes consultaba
     * listRunDocuments() (DocumentProcessing, que SOLO se crea al pulsar "Cargar" en la
     * bandeja) y decia "Sin documentos registrados para esta ejecucion" aunque la busqueda
     * hubiera encontrado candidatos reales esperando revision -- el buzon si se revisaba
     * completo, el panel solo mostraba mal el resultado.
     */
    async function abrirDetalleIngesta(runId) {
        const listEl = d.getElementById('detalle-ingesta-list');
        const offcanvasEl = d.getElementById('offcanvas-detalle-ingesta');
        if (!listEl || !offcanvasEl) return;

        if (w.Sintel && w.Sintel.Core && typeof w.Sintel.Core.mostrarOffcanvasSeguro === 'function') {
            w.Sintel.Core.mostrarOffcanvasSeguro(offcanvasEl);
        }

        listEl.innerHTML = '<div class="text-center text-muted p-4"><div class="spinner-border spinner-border-sm me-2" role="status"></div>Cargando...</div>';

        const res = await w.facturasAPI.listRunCandidates(runId, { page_size: 200 });
        if (!res.ok) {
            listEl.innerHTML = `<div class="text-center text-danger p-4">Error al cargar detalle: ${_escapeHtml(res.data?.detail || res.status)}</div>`;
            return;
        }

        const candidatos = res.data?.results || res.data || [];
        if (candidatos.length === 0) {
            // Nada que encontrar en el rango, o el buzon fallo (p. ej. inalcanzable): mostrar el motivo.
            const runRes = await w.facturasAPI.getMailRunDetail(runId);
            const motivo = runRes.ok ? runRes.data?.summary?.error : '';
            listEl.innerHTML = '<div class="text-center text-muted p-4">No se encontró ningún documento en esta búsqueda.</div>' +
                (motivo ? `<div class="small text-danger px-4 pb-4">${_escapeHtml(motivo)}</div>` : '');
            return;
        }

        const pendientes = candidatos.filter((c) => c.cargable).length;
        const aviso = pendientes
            ? `<div class="small text-muted px-3 pt-3 pb-1">${pendientes} de estos sigue${pendientes === 1 ? '' : 'n'} pendiente${pendientes === 1 ? '' : 's'} de revisar y cargar desde la Bandeja de pendientes del correo.</div>`
            : '';

        // Estados ya resueltos sin problema: "no se puede cargar" ahi es obvio (ya se cargo
        // o ya existia), mostrarlo como aviso confundiria con un error real.
        const SIN_PROBLEMA = new Set(['IMPORTED', 'ALREADY_IMPORTED', 'DUPLICATE']);

        listEl.innerHTML = aviso + candidatos.map((c) => {
            const estado = CANDIDATO_ESTADO_ICONOS[c.status] || CANDIDATO_ESTADO_ICONOS.DETECTED;
            const titulo = _escapeHtml(c.numero || c.source_filename || 'Documento');
            const emisor = _escapeHtml(c.emisor_razon_social);
            const filename = _escapeHtml(c.source_filename);
            const mostrarMotivo = !c.cargable && !SIN_PROBLEMA.has(c.status) && (c.motivo_no_cargable || c.validation_message);
            const motivo = _escapeHtml(c.motivo_no_cargable || c.validation_message);
            return `
              <div class="list-group-item py-3">
                <div class="d-flex justify-content-between align-items-start">
                  <span class="fw-semibold">${titulo}</span>
                  <span class="${estado.color}"><i class="bi ${estado.icon} me-1"></i>${estado.label}</span>
                </div>
                ${c.emisor_razon_social ? `<div class="small text-muted">${emisor}</div>` : ''}
                ${c.source_filename ? `<div class="small text-muted">${filename}</div>` : ''}
                ${mostrarMotivo ? `<div class="small text-warning mt-1">${motivo}</div>` : ''}
              </div>
            `;
        }).join('');
    }

    /**
     * 2026-10-31: abre el offcanvas "PDF de factura sin XML" -- pide el buzón (reutiliza
     * resolverConfigBuzonActivo(), la misma eleccion de "Buscar facturas en el correo") y
     * lista los PDF que el motor clasifico como factura/nota pero sin XML que los respalde
     * (apps/facturas/services/mail_inventory_service.py::pdfs_sin_xml). Un PDF nunca crea
     * una factura: esto es solo para saber a quien pedirle el XML real.
     */
    async function abrirPdfSinXml() {
        const listEl = d.getElementById('pdf-sin-xml-list');
        const offcanvasEl = d.getElementById('offcanvas-pdf-sin-xml');
        if (!listEl || !offcanvasEl) return;

        const elegido = await resolverConfigBuzonActivo();
        if (!elegido) return;

        if (w.Sintel && w.Sintel.Core && typeof w.Sintel.Core.mostrarOffcanvasSeguro === 'function') {
            w.Sintel.Core.mostrarOffcanvasSeguro(offcanvasEl);
        }
        listEl.innerHTML = '<div class="text-center text-muted p-4"><div class="spinner-border spinner-border-sm me-2" role="status"></div>Cargando...</div>';

        const res = await w.facturasAPI.listPdfSinXml(elegido.configId);
        if (!res.ok) {
            listEl.innerHTML = `<div class="text-center text-danger p-4">Error al cargar: ${_escapeHtml(res.data?.detail || res.data?.message || res.status)}</div>`;
            return;
        }

        const items = res.data?.results || res.data || [];
        if (items.length === 0) {
            listEl.innerHTML = `<div class="text-center text-muted p-4">Sin PDF de factura pendientes en ${_escapeHtml(elegido.config.email_address || elegido.config.nombre || 'este buzón')}.</div>`;
            return;
        }

        listEl.innerHTML = items.map((it) => {
            const titulo = _escapeHtml(it.detected_number || it.filename || 'Documento');
            const remitente = _escapeHtml(it.remitente);
            const filename = _escapeHtml(it.filename);
            const fecha = _fmtFecha(it.received_at);
            return `
              <div class="list-group-item py-3">
                <div class="d-flex justify-content-between align-items-start">
                  <span class="fw-semibold">${titulo}</span>
                  <span class="small text-muted">${fecha}</span>
                </div>
                ${it.remitente ? `<div class="small text-muted">${remitente}</div>` : ''}
                <div class="small text-muted">${filename}</div>
              </div>
            `;
        }).join('');
    }

    /**
     * Inicialización principal
     */
    function init() {
        console.log(`${MOD} Inicializando módulo de UI...`);

        // Configurar event listeners
        initHTMXListeners();
        initOffcanvasEvents();
        initToolbarEvents(); // ⚠️ v2.60: Inicializar eventos de toolbar

        // Si el Offcanvas ya existe en el DOM, inicializarlo
        const offcanvasEl = d.getElementById(OFFCANVAS_ID);
        if (offcanvasEl) {
            initOffcanvas(offcanvasEl);
        }

        console.log(`${MOD} Módulo de UI inicializado`);
    }

    // ⚠️ API Pública: Construir objeto con todas las funciones
    // ⚠️ CRÍTICO v2.60: Este objeto se asigna a window.AppFacturas al final del módulo
    // para que los eventos onclick en el HTML puedan acceder a las funciones
    const AppFacturasPublic = {
        // Inicialización
        init,
        
        // Gestión de Offcanvas
        ver,
        subirNueva,
        cargarOffcanvas,
        showOffcanvas,
        hideOffcanvas,
        
        // Acciones
        eliminar,
        recargar,
        refreshGrid,  // Alias para recargar
        sincronizarCorreo,  // Busqueda por fechas + seleccion manual (POST /api/v1/facturas/ingesta-correo/search/)
        mostrarBandejaPendientes,  // Bandeja de pendientes del correo (GET .../ingesta-correo/pending/)

        // Utilidades
        getOffcanvasInstance: () => offcanvasInstance
    };

    // ⚠️ CRÍTICO v2.60: Exposición Global Final
    // Actualizar el objeto global (ya existe desde el inicio del módulo)
    // Reemplazar las funciones placeholder con las funciones reales
    Object.assign(w.AppFacturas, AppFacturasPublic);
    
    // ⚠️ EXPOSICIÓN EXPLÍCITA: Asegurar que window.AppFacturas esté completamente disponible
    // Esto es crítico para que los eventos onclick en workspace.html funcionen correctamente
    w.AppFacturas = w.AppFacturas || AppFacturasPublic;

    // ⚠️ Compatibilidad: Alias para uso legacy
    if (!w.FacturasModule) {
        w.FacturasModule = {};
    }
    w.FacturasModule.ver = ver;
    w.FacturasModule.subirNueva = subirNueva;
    w.FacturasModule.eliminar = eliminar;
    w.FacturasModule.recargar = recargar;

    console.log(`${MOD} ✅ API pública expuesta en window.AppFacturas (disponible para eventos inline)`);
    console.log(`${MOD} Funciones disponibles:`, Object.keys(AppFacturasPublic));
    
    // ⚠️ DOCUMENTACIÓN: Flujo de Datos para los Botones en workspace/#facturas
    // ============================================================================
    // Botón "Importar XML/PDF" → subirNueva() → POST /api/v1/core/documentos/upload/
    //   - Acepta archivos XML UBL 2.1 o PDF
    //   - Retorna DTO parseado (persisted: false)
    //   - Si hay missing_fields (422), error_injector.js muestra formulario dinámico
    //   - Si no hay errores, se persiste automáticamente vía create-from-dto/
    //
    // Botón "Actualizar" → refreshGrid() → GET /api/v1/facturas/ (con qs_list y only())
    //   - Usa FacturasListModule.refresh() que llama a tabulator.replaceData()
    //   - Zero Waste: Solo carga campos necesarios para la tabla
    //
    // Botón "Sincronizar Buzón" → sincronizarCorreo() → búsqueda por fechas + selección manual
    //   - Config: GET /api/v1/empresas/mail-inbox-config/?is_active=true (selector si hay >1)
    //   - Busqueda (staging): POST /api/v1/facturas/ingesta-correo/search/ (202, run_uuid) + polling
    //   - Candidatos: GET .../runs/{uuid}/candidates/ -> POST .../runs/{uuid}/import-selected/
    //
    // Botón "Bandeja de pendientes del correo" → mostrarBandejaPendientes()
    //   - GET /api/v1/facturas/ingesta-correo/pending/ (+ pending/summary/): SOLO lo pendiente, de cualquier busqueda
    //   - Validar: POST candidates/{uuid}/revalidate/; Retirar: POST candidates/{uuid}/ignore/ (la huella se conserva)
    //   - Cargar: POST pending/import-selected/ (el servidor revalida y responde documento por documento)
    //   "Procesar toda la bandeja" (importacion directa sin seleccion) se retiro de la UI y esta apagada en el servidor.
    // ============================================================================

    // ⚠️ Inicialización estándar: Cuando el DOM esté listo
    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', init);
    } else {
        // DOM ya está listo, inicializar inmediatamente
        init();
    }

    // ⚠️ FIX PARA HTMX: Si cambias de vistas/tabs dinámicamente, DOMContentLoaded 
    // ya pasó. Necesitas inicializar cuando HTMX inyecte la tabla de facturas
    // Este listener detecta cuando HTMX inyecta contenido y reinicializa los event listeners
    if (typeof htmx !== 'undefined') {
        d.body.addEventListener('htmx:afterSettle', function(evt) {
            // Verificar si la sección de facturas acaba de ser inyectada en el DOM
            // Buscamos múltiples elementos para detectar la inyección de contenido
            const tabFacturas = d.getElementById('tab-facturas');
            const gridFacturas = d.getElementById('grid-facturas');
            const toolbarFacturas = d.getElementById('toolbar-facturas');
            const tabFacturasContent = d.getElementById('tab-facturas-content');
            
            // Si alguno de estos elementos existe y está visible, reinicializar
            const facturasInjected = (
                (tabFacturas && tabFacturas.offsetParent !== null) || 
                (gridFacturas && gridFacturas.offsetParent !== null) || 
                (toolbarFacturas && toolbarFacturas.offsetParent !== null) ||
                (tabFacturasContent && tabFacturasContent.offsetParent !== null)
            );
            
            if (facturasInjected) {
                console.log(`${MOD} HTMX inyectó contenido de facturas, reinicializando event listeners...`);
                
                // Reinicializar solo los event listeners (no destruir instancias existentes)
                // Los listeners de HTMX se configuran una vez, pero verificamos que estén activos
                initHTMXListeners();
                initOffcanvasEvents();
                initToolbarEvents(); // ⚠️ v2.60: Reinicializar eventos de toolbar cuando se carga dinámicamente
                
                // Si el offcanvas existe y NO está abierto, inicializarlo.
                // ⚠️ v3.17: Si está abierto (ej. usuario subiendo archivos y el
                // grid se refresca via HTMX tras 'facturaGuardada'), NO reinicializar:
                // initOffcanvas() hace dispose() + new Offcanvas() sin volver a
                // llamar show(), dejando _isShown=false y por lo tanto el botón
                // "Cerrar" (data-bs-dismiss="offcanvas") deja de funcionar.
                const offcanvasEl = d.getElementById(OFFCANVAS_ID);
                if (offcanvasEl && !offcanvasEl.classList.contains('show')) {
                    initOffcanvas(offcanvasEl);
                }
                
                // Si el contenedor del offcanvas existe, asegurar que esté listo
                const offcanvasContainer = d.getElementById(OFFCANVAS_CONTAINER_ID);
                if (offcanvasContainer) {
                    console.log(`${MOD} Contenedor de offcanvas verificado`);
                }
            }
        });
        
        console.log(`${MOD} Listener de HTMX configurado para inicialización dinámica`);
    }

})(window, document);
