// @ts-nocheck
/**
 * Empleado Editor Module - Formulario de Empleado (Crear/Editar)
 * 
 * Namespace: window.Sintel.Empleados.EmpleadoEditor
 * Versión: v2.61.4
 */
(function() {
    'use strict';

    window.Sintel = window.Sintel || {};
    window.Sintel.Empleados = window.Sintel.Empleados || {};

    const MOD = '[EmpleadoEditor]';
    const API_URL = '/api/v1/empleados/';
    const CONTAINER_ID = 'offcanvas-container-empleados';

    // Guard against double submission. Each open() call (HTMX swap) re-adds submit/click
    // listeners without removing old ones; without this flag, opening the form N times
    // produces N simultaneous API calls on submit: first creates the employee, subsequent
    // ones hit the uniqueness check and show the spurious "ya existe" error.
    let _submitting = false;

    /**
     * Abrir offcanvas de empleado (Crear o Editar).
     * opts.retiro=true (PLAN_REDISENO_UX_NOMINA, F3): abre el MISMO
     * formulario de edicion pero en modo "Finalizar relacion laboral"
     * -- preselecciona Estado=RETIRADO y expande los campos de retiro
     * (ver gestor_offcanvas() en viewsets.py), en vez de un asistente
     * paralelo que duplique validacion/submit.
     */
    async function open(uuid = null, opts = {}) {
        let url = `${API_URL}gestor-offcanvas/?tipo=empleado`;
        if (uuid) url += `&uuid=${uuid}`;
        if (opts.retiro) url += '&modo=retiro';

        console.log(`${MOD} Cargando offcanvas: ${url}`);
        
        try {
            await htmx.ajax('GET', url, {
                target: `#${CONTAINER_ID}`,
                swap: 'innerHTML'
            });
        } catch (error) {
            console.error(`${MOD} Error:`, error);
            window.UIManager?.notifyError('Error al cargar el formulario de empleado');
        }
    }

    function _mostrarOffcanvasSeguro(el) {
        // FE-A5: delega al helper SSoT (core/js/common/offcanvas.helper.js).
        return window.Sintel?.Core?.mostrarOffcanvasSeguro(el);
    }

    /**
     * Configurar lógica en cascada para Sede y Área
     */
    function setupCascadingSelects(offcanvasEl) {
        const sedeSelect = offcanvasEl.querySelector('#empleado-sede');
        const areaSelect = offcanvasEl.querySelector('#empleado-area');

        if (!sedeSelect || !areaSelect) return;

        function updateAreas() {
            const selectedSedeUuid = sedeSelect.value;
            let currentSelectedStillValid = false;

            Array.from(areaSelect.options).forEach(opt => {
                if (!opt.value) {
                    opt.style.display = '';
                    return;
                }

                const optSedeUuid = opt.getAttribute('data-sede-uuid');
                if (!selectedSedeUuid) {
                    opt.style.display = 'none';
                } else if (optSedeUuid === selectedSedeUuid) {
                    opt.style.display = '';
                    if (opt.value === areaSelect.value) {
                        currentSelectedStillValid = true;
                    }
                } else {
                    opt.style.display = 'none';
                    if (opt.value === areaSelect.value) {
                        opt.selected = false;
                    }
                }
            });

            if (!currentSelectedStillValid && areaSelect.value !== '') {
                areaSelect.value = '';
            }
        }

        sedeSelect.addEventListener('change', updateAreas);
        updateAreas();
    }

    /**
     * Rediseño 2026-10-29: aviso en tiempo real de documento ya registrado
     * (GET verificar-documento/). El guardado lo valida igual en el servidor.
     */
    function setupVerificacionDocumento(offcanvasEl, form) {
        const numeroEl = form.querySelector('[name="numero_documento"]');
        const tipoEl = form.querySelector('[name="tipo_documento"]');
        if (!numeroEl || numeroEl.dataset.verificaDoc) return;
        numeroEl.dataset.verificaDoc = '1';

        let aviso = numeroEl.parentElement.querySelector('.empleado-doc-aviso');
        if (!aviso) {
            aviso = document.createElement('div');
            aviso.className = 'empleado-doc-aviso small mt-1';
            aviso.setAttribute('aria-live', 'polite');
            numeroEl.insertAdjacentElement('afterend', aviso);
        }
        let timer = null;
        let ultimaConsulta = 0;

        function pintar(texto, clase) {
            aviso.textContent = texto;
            aviso.className = 'empleado-doc-aviso small mt-1 ' + (clase || '');
            numeroEl.classList.toggle('is-invalid', clase === 'text-danger');
        }

        async function verificar() {
            const numero = numeroEl.value.trim();
            if (numero.length < 4) { pintar('', ''); return; }
            const consulta = ++ultimaConsulta;
            const params = new URLSearchParams({ numero_documento: numero, tipo_documento: tipoEl ? tipoEl.value : '' });
            const editando = offcanvasEl.dataset.empleadoUuid;
            if (editando) params.set('excluir_uuid', editando);
            try {
                const res = await fetch(`${API_URL}verificar-documento/?${params}`, { credentials: 'same-origin' });
                if (!res.ok || consulta !== ultimaConsulta) return;
                const data = await res.json();
                const otro = (data.coincidencias || [])[0];
                if (data.existe) {
                    const mismo = data.coincidencias.find((c) => c.tipo_documento === (tipoEl ? tipoEl.value : ''));
                    pintar(mismo.estado === 'RETIRADO'
                        ? `Ya existe: ${mismo.nombre} (inactivo). Reactívalo en vez de crear otro.`
                        : `Ya está registrado para ${mismo.nombre}.`, 'text-danger');
                } else if (otro) {
                    pintar(`Ojo: ${otro.nombre} tiene este mismo número con otro tipo de documento (${otro.tipo_documento}).`, 'text-warning-emphasis');
                } else {
                    pintar('Documento disponible.', 'text-success');
                }
            } catch (err) {
                console.warn(`${MOD} No se pudo verificar el documento:`, err);
            }
        }

        numeroEl.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(verificar, 400);
        });
        if (tipoEl) tipoEl.addEventListener('change', verificar);
    }

    /**
     * Listener para activar offcanvas tras inyección HTMX
     */
    function setupOffcanvasLoadListener() {
        document.body.addEventListener('htmx:afterSettle', function(evt) {
            const target = evt.detail.target;
            if (!target || target.id !== CONTAINER_ID) return;

            const offcanvasEl = target.querySelector('.offcanvas');
            if (offcanvasEl && window.bootstrap) {
                console.log(`${MOD} Activando offcanvas: ${offcanvasEl.id}`);
                _mostrarOffcanvasSeguro(offcanvasEl);

                // Configurar lógica en cascada para Sede y Área
                setupCascadingSelects(offcanvasEl);

                // Vincular validador al formulario
                const form = offcanvasEl.querySelector('form');
                if (form) {
                    form.addEventListener('submit', handleSubmit);
                    setupVerificacionDocumento(offcanvasEl, form);

                    // ── Listeners para botones de guardar ────────────────────
                    const btnGuardar = offcanvasEl.querySelector('[id="btn-guardar-empleado"]');
                    const btnCrear = offcanvasEl.querySelector('[id="btn-crear-empleado"]');

                    if (btnGuardar) {
                        btnGuardar.addEventListener('click', () => {
                            form.dispatchEvent(new Event('submit'));
                        });
                    }
                    if (btnCrear) {
                        btnCrear.addEventListener('click', () => {
                            form.dispatchEvent(new Event('submit'));
                        });
                    }

                }
            }
        });
    }

    /**
     * Handler para submit del formulario
     */
    function handleSubmit(e) {
        e.preventDefault();
        const form = e.target;

        // Validar campos requeridos
        const requiredFields = form.querySelectorAll('[required]');
        let isValid = true;

        requiredFields.forEach(field => {
            if (!field.value.trim()) {
                isValid = false;
                field.classList.add('is-invalid');
            } else {
                field.classList.remove('is-invalid');
            }
        });

        if (!isValid) {
            if (window.UIManager) {
                window.UIManager.notifyError('Por favor complete todos los campos requeridos');
            }
            return false;
        }

        // Recolectar datos del formulario
        submitEmpleado(form);
        return false;
    }

    /**
     * Enviar formulario de empleado (crear o editar).
     * Usa FormData para soportar upload de foto (multipart/form-data).
     */
    async function submitEmpleado(form) {
        if (_submitting) return;
        _submitting = true;

        const offcanvas = form.closest('.offcanvas');
        const empleadoUuid = offcanvas?.dataset.empleadoUuid;

        // Construir FormData con todos los campos del formulario
        const fd = new FormData();
        const campos = [
            'tipo_documento', 'numero_documento',
            'primer_nombre', 'segundo_nombre', 'primer_apellido', 'segundo_apellido',
            'email', 'telefono',
            'eps', 'afp', 'arl', 'nivel_riesgo_arl',
            'fecha_ingreso', 'estado', 'fecha_retiro', 'motivo_retiro',
            'sede', 'area',
        ];
        campos.forEach(c => {
            const el = form.querySelector(`[name="${c}"]`);
            if (el && el.value !== '' && el.value !== null) fd.append(c, el.value);
        });

        // Foto: solo adjuntar si el usuario seleccionó un archivo
        const fotoInput = form.querySelector('[name="foto"]');
        if (fotoInput && fotoInput.files && fotoInput.files.length > 0) {
            fd.append('foto', fotoInput.files[0]);
        }

        const submitBtn = offcanvas?.querySelector('[id="btn-guardar-empleado"]') ||
                          offcanvas?.querySelector('[id="btn-crear-empleado"]') ||
                          document.getElementById('btn-guardar-empleado') ||
                          document.getElementById('btn-crear-empleado');

        if (submitBtn) {
            submitBtn.disabled = true;
            submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Procesando...';
        }

        // Sin Content-Type: el browser lo establece automáticamente con el boundary correcto
        const headers = {
            'X-CSRFToken': document.querySelector('[name="csrfmiddlewaretoken"]')?.value || ''
        };

        try {
            let response;
            if (empleadoUuid) {
                response = await fetch(`${API_URL}${empleadoUuid}/`, {
                    method: 'PATCH', headers, body: fd
                });
            } else {
                response = await fetch(API_URL, {
                    method: 'POST', headers, body: fd
                });
            }

            if (response.ok) {
                const result = await response.json();

                // Cerrar offcanvas
                const offcanvasEl = form.closest('.offcanvas');
                if (offcanvasEl && window.bootstrap) {
                    const bsOffcanvas = bootstrap.Offcanvas.getInstance(offcanvasEl);
                    if (bsOffcanvas) bsOffcanvas.hide();
                }

                // PLAN_REDISENO_UX_NOMINA (F3): si este guardado ejecuto un
                // retiro, result.retiro_resultado trae lo que realmente paso
                // (EmpleadoBusinessService.retirar_empleado(), nunca inventado
                // aqui) -- mostrarlo en vez del toast generico de "actualizado",
                // sin afirmar que se generó una liquidación cuando no la hubo.
                if (result.retiro_resultado) {
                    notificarResultadoRetiro(result.retiro_resultado);
                } else {
                    const message = result.message || (empleadoUuid ? 'Empleado actualizado correctamente' : 'Empleado creado correctamente');
                    if (window.UIManager) {
                        window.UIManager.notifySuccess(message);
                    }
                }

                // Recargar tabla
                if (window.Sintel.Empleados.EmpleadoList) {
                    window.Sintel.Empleados.EmpleadoList.reload();
                }
            } else {
                const errorData = await response.json();
                let errorMsg = 'Error al guardar el empleado';

                console.error(`${MOD} Error response:`, errorData);

                // Parsear errores de validación
                if (typeof errorData === 'object' && errorData !== null) {
                    // Intenta con 'detail' si es string (mensaje del servidor)
                    if (typeof errorData.detail === 'string' && errorData.detail) {
                        errorMsg = errorData.detail
                            // Limpiar formato de Python dict
                            .replace(/'/g, '"')
                            .replace(/ErrorDetail\(string=/g, '')
                            .replace(/, code='[^']*'\)/g, '')
                            .replace(/[\[\]{}]/g, '')
                            .trim();
                    }
                    // Si no, intenta parsear como objeto
                    else if (typeof errorData.detail === 'object') {
                        const fieldErrors = Object.entries(errorData.detail)
                            .map(([field, msgs]) => {
                                const message = Array.isArray(msgs) ? msgs[0] : msgs;
                                return `${field}: ${message}`;
                            })
                            .join('\n');
                        if (fieldErrors) errorMsg = fieldErrors;
                    }
                    // Fallback a 'error' o 'message'
                    else if (errorData.error) {
                        errorMsg = errorData.error;
                    } else if (errorData.message) {
                        errorMsg = errorData.message;
                    }
                    // Última opción: JSON stringify
                    else {
                        errorMsg = JSON.stringify(errorData);
                    }
                }

                if (window.UIManager) {
                    window.UIManager.notifyError(`Error: ${errorMsg}`);
                }
            }
        } catch (error) {
            console.error(`${MOD} Error en submitEmpleado:`, error);
            if (window.UIManager) {
                window.UIManager.notifyError('Error inesperado al guardar el empleado');
            }
        } finally {
            _submitting = false;
            if (submitBtn) {
                submitBtn.disabled = false;
                submitBtn.innerHTML = empleadoUuid ?
                    '<i class="bi bi-check-lg me-1"></i>Actualizar Empleado' :
                    '<i class="bi bi-plus-circle me-1"></i>Crear Empleado';
            }
        }
    }

    /**
     * PLAN_REDISENO_UX_NOMINA (F3): muestra lo que REALMENTE paso en un
     * retiro (nunca un exito generico) y, si se genero una liquidacion
     * definitiva, abre su detalle real -- reutiliza LiquidacionEditor.
     * openDetail(), nunca crea una segunda liquidacion desde aqui (plan
     * §3.8 paso 6).
     */
    function notificarResultadoRetiro(info) {
        if (info && info.liquidacion) {
            const valor = Number(info.liquidacion.valor_total || 0);
            const montoFmt = (window.DOMUtils && typeof window.DOMUtils.formatCurrency === 'function')
                ? window.DOMUtils.formatCurrency(valor, { minimumFractionDigits: 0 })
                : `$${valor.toLocaleString('es-CO', { maximumFractionDigits: 0 })}`;
            window.UIManager?.notifySuccess?.(
                `Empleado retirado. Se generó una liquidación definitiva por ${montoFmt} ` +
                `(estado: ${info.liquidacion.estado}). Abriendo su detalle...`
            );
            window.Sintel?.Empleados?.LiquidacionEditor?.openDetail?.(info.liquidacion.uuid);
        } else {
            // Honesto: NO es un error, pero tampoco se puede afirmar que se
            // generó una liquidación cuando el service decidió que no había
            // base de cálculo suficiente (sin contrato activo, por ejemplo).
            window.UIManager?.showInfo?.(
                'Empleado retirado correctamente. No se generó una liquidación definitiva ' +
                'automática (sin contrato activo o sin base de cálculo suficiente).'
            );
        }
    }

    /**
     * Limpiar formulario
     */
    function clear() {
        const form = document.querySelector('#empleado-form');
        if (form) {
            form.reset();
        }
    }

    // Inicializar listeners
    // Guard: setupOffcanvasLoadListener() registra en `document.body` (persiste
    // entre recargas HTMX del modulo "empleados") — sin este guard, cada
    // recarga del script duplica el flujo de guardado (FE-A1/A2).
    if (!document.body.dataset.empleadoEditorInitialized) {
        document.body.dataset.empleadoEditorInitialized = 'true';
        setupOffcanvasLoadListener();
    }

    // Exportar módulo
    window.Sintel.Empleados.EmpleadoEditor = {
        open,
        clear,
        handleSubmit
    };

})();
