/**
 * Feature: Edición de Clientes v2.61 (Refactored)
 * ⚠️ Feature-Sliced Architecture: Modulo para edición con contactos
 * ⚠️ Vanilla JS: Sin dependencias de jQuery
 * ⚠️ API-First: Consume DRF REST API
 * ⚠️ Aislamiento Gradual: Sin bloques try/catch, usa UIManager.handleError()
 * 
 * Dependencias globales requeridas:
 * - w.clientesAPI (definido en clientes.api.js) - Capa de Datos
 * - w.SintelFeedback (definido en feedback.js) - Sistema de notificaciones
 */
(function(w, d) {
    'use strict';

    // ============================================================
    // DOM SELECTORS (SSoT)
    // ============================================================
    const DOM = {
        offcanvas:          '#offcanvas-cliente',
        form:               '#form-cliente',
        btnGuardar:         '#btn-guardar-cliente',
        feedback:           '#form-cliente-feedback',
        clienteId:          '#cliente-id',
        
        // Contenedor de contactos dinámicos
        contenedorContactos: '#contenedor-contactos',
        btnAgregarContacto:  '#btn-agregar-contacto',
        
        // Selectores de campos (prefijo cliente-)
        fields: {
            tipo_persona:       '#cliente-tipo_persona',
            tipo_documento:     '#cliente-tipo_documento',
            numero_documento:   '#cliente-numero_documento',
            razon_social:       '#cliente-razon_social',
            nombre_comercial:   '#cliente-nombre_comercial',
            regimen_tributario: '#cliente-regimen_tributario',
            email:              '#cliente-email',
            telefono:           '#cliente-telefono',
            direccion:          '#cliente-direccion',
            ciudad:             '#cliente-ciudad',
            departamento:       '#cliente-departamento',
            codigo_postal:      '#cliente-codigo_postal',
            telefono_alterno:   '#cliente-telefono_alterno',
            digito_verificacion: '#cliente-digito_verificacion',
            ciiu_principal:     '#cliente-ciiu_principal',
            ciiu_secundario:    '#cliente-ciiu_secundario',
            otras_actividades_ciiu: '#cliente-otras_actividades_ciiu',
            responsable_iva:    '#cliente-responsable_iva',
            gran_contribuyente: '#cliente-gran_contribuyente',
            autoretenedor:      '#cliente-autoretenedor',
            observaciones:      '#cliente-observaciones',
            dias_credito:       '#cliente-dias_credito',
            activo:            '#cliente-activo',
            // [v3.5.0] Retenciones
            es_retenedor:       '#cliente-es_retenedor',
            aplica_retefuente:  '#cliente-aplica_retefuente',
            retefuente_porcentaje: '#cliente-retefuente_porcentaje',
            aplica_reteica:     '#cliente-aplica_reteica',
            reteica_porcentaje: '#cliente-reteica_porcentaje',
            aplica_reteiva:     '#cliente-aplica_reteiva',
            reteiva_porcentaje: '#cliente-reteiva_porcentaje',
        }
    };

    /**
     * Resume bajo el tipo de persona lo que la plantilla de gobernanza exige o no admite
     * (GET clientes/plantillas/aplicable/). Solo informa: el servidor es quien valida.
     */
    async function mostrarReglasDelTipo(sel) {
        const caja = d.getElementById('cliente-reglas-tipo');
        if (!caja) return;
        const tipo = sel.value;
        caja.textContent = '';
        if (!tipo) return;
        try {
            const res = await w.Sintel.Core.Http.request(
                'GET', '/api/v1/clientes/plantillas/aplicable/?tipo_persona=' + encodeURIComponent(tipo));
            if (!res.ok || tipo !== sel.value) return;
            const p = res.data.parametros;
            const ETIQ = {
                nombre_comercial: 'nombre comercial', email: 'correo', telefono: 'teléfono',
                direccion: 'dirección', ciudad: 'ciudad', departamento: 'departamento',
                representante_legal: 'representante legal', contacto_comercial: 'contacto comercial',
                cuenta_bancaria: 'cuenta bancaria',
            };
            const avisos = [];
            const exige = Object.keys(ETIQ).filter((k) => p.requisitos[k]).map((k) => ETIQ[k]);
            if (exige.length) avisos.push('exige ' + exige.join(', '));
            const docs = { cc: 'CC', ce: 'CE', nit: 'NIT', pa: 'PA' };
            const admitidos = Object.keys(docs).filter((k) => p.documento[k]);
            if (admitidos.length < 4) avisos.push('documentos admitidos: ' + admitidos.map((k) => docs[k]).join(', '));
            const regs = { simple: 'Simple', ordinario: 'Ordinario', no_resp: 'No responsable de IVA' };
            const okRegs = Object.keys(regs).filter((k) => p.tributario[k]);
            if (okRegs.length < 3) avisos.push('regímenes admitidos: ' + okRegs.map((k) => regs[k]).join(', '));
            if (!p.retenciones.retenedor_permitido) avisos.push('no puede ser agente retenedor');
            if (avisos.length) {
                const nombre = res.data.plantilla ? res.data.plantilla.nombre : 'Regla por defecto';
                caja.textContent = nombre + ': ' + avisos.join('; ') + '.';
            }
        } catch (err) {
            // Informativo: si falla no se bloquea el formulario.
        }
    }

    /**
     * Recolectar datos del formulario
     * Zero Trust: recoleccion manual campo por campo (no FormData para evitar
     * que inputs ocultos o checkboxes desactivados contaminen el payload).
     */
    function recolectarDatosFormulario() {
        const form = d.querySelector(DOM.form);
        if (!form) {
            console.error('[clientes.editor] Formulario no encontrado');
            return null;
        }

        const getText = (selector) => (form.querySelector(selector)?.value || '').trim();
        const getBool = (selector) => form.querySelector(selector)?.checked ?? false;

        // Construccion explicita del payload principal (DOM Shield)
        const data = {
            tipo_persona:       getText(DOM.fields.tipo_persona),
            tipo_documento:     getText(DOM.fields.tipo_documento),
            numero_documento:   getText(DOM.fields.numero_documento),
            razon_social:       getText(DOM.fields.razon_social),
            nombre_comercial:   getText(DOM.fields.nombre_comercial),
            regimen_tributario: getText(DOM.fields.regimen_tributario),
            email:              getText(DOM.fields.email),
            telefono:           getText(DOM.fields.telefono),
            direccion:          getText(DOM.fields.direccion),
            ciudad:             getText(DOM.fields.ciudad),
            departamento:       getText(DOM.fields.departamento),
            codigo_postal:      getText(DOM.fields.codigo_postal),
            telefono_alterno:   getText(DOM.fields.telefono_alterno),
            digito_verificacion: getText(DOM.fields.digito_verificacion),
            ciiu_principal:     getText(DOM.fields.ciiu_principal),
            ciiu_secundario:    getText(DOM.fields.ciiu_secundario),
            otras_actividades_ciiu: getText(DOM.fields.otras_actividades_ciiu),
            responsable_iva:    getBool(DOM.fields.responsable_iva),
            gran_contribuyente: getBool(DOM.fields.gran_contribuyente),
            autoretenedor:      getBool(DOM.fields.autoretenedor),
            observaciones:      getText(DOM.fields.observaciones),
            activo:             getBool(DOM.fields.activo),
            // [v3.5.0] Retenciones
            es_retenedor:       getBool(DOM.fields.es_retenedor),
            aplica_retefuente:  getBool(DOM.fields.aplica_retefuente),
            retefuente_porcentaje: parseFloat(getText(DOM.fields.retefuente_porcentaje)) || 0,
            aplica_reteica:     getBool(DOM.fields.aplica_reteica),
            reteica_porcentaje: parseFloat(getText(DOM.fields.reteica_porcentaje)) || 0,
            aplica_reteiva:     getBool(DOM.fields.aplica_reteiva),
            reteiva_porcentaje: parseFloat(getText(DOM.fields.reteiva_porcentaje)) || 0,
        };

        // Plazo de pago: vacio = sin plazo declarado (null), 0 = de contado.
        const dias = getText(DOM.fields.dias_credito);
        data.dias_credito = dias === '' ? null : parseInt(dias, 10);

        // Remover campos de texto opcionales vacios
        ['nombre_comercial', 'email', 'telefono', 'telefono_alterno', 'direccion', 'ciudad', 'departamento', 'codigo_postal', 'digito_verificacion', 'ciiu_principal', 'ciiu_secundario', 'otras_actividades_ciiu', 'observaciones'].forEach(key => {
            if (!data[key]) delete data[key];
        });

        // Recolectar contactos del contenedor dinamico (Zero Trust: cada campo explicito)
        const contactos = [];
        const contactoItems = d.querySelectorAll('#contenedor-contactos .contacto-item');

        contactoItems.forEach(item => {
            const nombre_completo = (item.querySelector('.contacto-nombre')?.value || '').trim();
            const email = (item.querySelector('.contacto-email')?.value || '').trim();

            // Ignorar filas sin datos minimos requeridos
            if (!nombre_completo || !email) return;

            // Normalizar ID: null para nuevos, entero para existentes
            const rawId = item.getAttribute('data-contacto-id');
            const contactoId = rawId ? (parseInt(rawId, 10) || null) : null;

            contactos.push({
                id:              contactoId,
                nombre_completo,
                cargo:           (item.querySelector('.contacto-cargo')?.value || '').trim(),
                email,
                telefono:        (item.querySelector('.contacto-telefono')?.value || '').trim(),
                activo:          item.querySelector('.contacto-activo')?.checked ?? true,
                is_principal:    item.querySelector('.contacto-principal')?.checked ?? false,
                es_representante_legal: item.querySelector('.contacto-representante-legal')?.checked ?? false,
                es_contacto_comercial: false,
            });
        });

        // Contacto comercial (nombre + correo): destinatario de cotizaciones y contacto de las facturas.
        // Si su correo ya esta entre las personas de contacto, esa misma persona queda marcada.
        const comNombre = getText('#cliente-contacto-comercial-nombre');
        const comEmail = getText('#cliente-contacto-comercial-email');
        if (comNombre && comEmail) {
            const rawComId = form.querySelector('#cliente-contacto-comercial')?.getAttribute('data-contacto-id');
            const repetido = contactos.find(c => c.email.toLowerCase() === comEmail.toLowerCase());
            if (repetido) {
                repetido.es_contacto_comercial = true;
            } else {
                contactos.push({
                    id:              rawComId ? (parseInt(rawComId, 10) || null) : null,
                    nombre_completo: comNombre,
                    cargo:           'Contacto comercial',
                    email:           comEmail,
                    telefono:        '',
                    activo:          true,
                    is_principal:    false,
                    es_representante_legal: false,
                    es_contacto_comercial:  true,
                });
            }
        }

        // Siempre enviar contactos (array vacio = reemplazo total / limpiar todos)
        data.contactos = contactos;

        // Cuentas bancarias con las que paga el cliente (lista completa; las filas vacias se ignoran)
        data.cuentas_bancarias = recolectarCuentas();

        return data;
    }

    /**
     * Formatear errores de DRF correctamente, incluyendo arrays de objetos anidados.
     * Evita el bug '[object Object]' cuando DRF retorna contactos: [{email: ["msg"]}].
     */
    function formatApiError(val) {
        if (Array.isArray(val)) {
            return val.map(function(item) {
                if (item && typeof item === 'object') {
                    return Object.entries(item)
                        .map(function(pair) { return pair[0] + ': ' + formatApiError(pair[1]); })
                        .join('; ');
                }
                return String(item);
            }).join(' | ');
        }
        if (val && typeof val === 'object') {
            return Object.entries(val)
                .map(function(pair) { return pair[0] + ': ' + formatApiError(pair[1]); })
                .join('; ');
        }
        return String(val || '');
    }

    /**
     * Validar campos requeridos antes de llamar a la API.
     * Retorna un mensaje de error o null si todo está bien.
     */
    function validarCamposRequeridos(payload) {
        const requeridos = [
            { campo: 'tipo_persona',       mensaje: 'Indica si es una empresa o una persona natural.' },
            { campo: 'tipo_documento',     mensaje: 'Elige el tipo de documento.' },
            { campo: 'numero_documento',   mensaje: 'Escribe el número de documento.' },
            { campo: 'razon_social',       mensaje: 'Escribe el nombre o la razón social.' },
            { campo: 'regimen_tributario', mensaje: 'Elige el régimen tributario.' },
        ];
        limpiarErrores();
        const faltantes = requeridos.filter(r => !payload[r.campo]);
        faltantes.forEach(r => marcarError(d.querySelector(DOM.fields[r.campo]), r.mensaje));

        // El contacto comercial es obligatorio al crear; al editar basta con que el par vaya completo.
        const elNombre = d.querySelector('#cliente-contacto-comercial-nombre');
        const elEmail = d.querySelector('#cliente-contacto-comercial-email');
        const esAlta = !d.querySelector(DOM.clienteId)?.value;
        const hayNombre = !!(elNombre && elNombre.value.trim());
        const hayEmail = !!(elEmail && elEmail.value.trim());
        const comercialFaltante = [];
        if (elNombre && !hayNombre && (esAlta || hayEmail)) {
            marcarError(elNombre, 'Escribe el nombre del contacto comercial.');
            comercialFaltante.push(elNombre);
        }
        if (elEmail && !hayEmail && (esAlta || hayNombre)) {
            marcarError(elEmail, 'Escribe el correo del contacto comercial.');
            comercialFaltante.push(elEmail);
        } else if (elEmail && hayEmail && !elEmail.checkValidity()) {
            marcarError(elEmail, 'El correo del contacto comercial no es válido.');
            comercialFaltante.push(elEmail);
        }
        if (!faltantes.length && !comercialFaltante.length) return null;
        const primero = faltantes.length
            ? d.querySelector(DOM.fields[faltantes[0].campo])
            : comercialFaltante[0];
        if (primero) {
            primero.scrollIntoView({ behavior: 'smooth', block: 'center' });
            primero.focus({ preventScroll: true });
        }
        return 'Revisa los campos marcados en rojo antes de guardar.';
    }

    // ── Errores junto al campo ──────────────────────────────────────────────

    function limpiarErrores() {
        d.querySelectorAll(DOM.form + ' .is-invalid').forEach(el => el.classList.remove('is-invalid'));
    }

    function marcarError(el, mensaje) {
        if (!el) return;
        el.classList.add('is-invalid');
        const fb = el.parentNode && el.parentNode.querySelector('.invalid-feedback');
        if (fb) fb.textContent = mensaje;
    }

    async function guardarCliente() {
        const payload = recolectarDatosFormulario();
        const offcanvasEl = d.querySelector(DOM.offcanvas);
        const errorContainer = offcanvasEl?.querySelector(DOM.feedback);

        if (!payload) {
            if (errorContainer) {
                errorContainer.textContent = 'No se pudo recolectar los datos del formulario.';
                errorContainer.classList.remove('d-none');
            }
            return;
        }

        // Validar campos requeridos antes de llamar a la API
        const errorValidacion = validarCamposRequeridos(payload);
        if (errorValidacion) {
            if (errorContainer) {
                errorContainer.textContent = errorValidacion;
                errorContainer.classList.remove('d-none');
                errorContainer.classList.add('alert', 'alert-danger', 'mb-3');
                errorContainer.style.display = 'block';
                errorContainer.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
            return;
        }

        const clienteId = d.querySelector(DOM.clienteId)?.value;

        // Deshabilitar botón mientras se guarda
        const btnGuardar = d.querySelector(DOM.btnGuardar);
        const btnGuardarHtml = btnGuardar ? btnGuardar.innerHTML : '';
        if (btnGuardar) {
            btnGuardar.disabled = true;
            btnGuardar.innerHTML = '<i class="bi bi-hourglass-split me-1"></i>Guardando...';
        }

        // ⚠️ Aislamiento Gradual: Llamar a la API
        // Si se cargo un RUT (clientes.rut.js), el alta va por /clientes/desde-rut/: conserva el RUT completo,
        // el CIIU y valida el NIT/DV; el formulario aporta las correcciones del usuario (ajustes y contactos).
        const rut = !clienteId && w.AppCliente.rutDigest && w.AppCliente.rut;
        const response = clienteId
            ? await w.clientesAPI.update(clienteId, payload)
            : (rut
                ? await w.clientesAPI.createDesdeRut(rut.construirPeticion(payload))
                : await w.clientesAPI.create(payload));
        
        if (response && response.ok) {
            // Éxito
            if (w.UIManager?.success) {
                w.UIManager.success(clienteId ? 'Cliente actualizado exitosamente' : 'Cliente creado exitosamente');
            }

            // ⚠️ v2.62: Cerrar offcanvas usando el orquestador central
            if (w.UIManager?.handleOffcanvas) {
                w.UIManager.handleOffcanvas(DOM.offcanvas, 'hide');
            }

            // Disparar evento para recargar la tabla
            d.dispatchEvent(new CustomEvent('clienteGuardado'));
        } else {
            // Restaurar boton de guardado
            if (btnGuardar) {
                btnGuardar.disabled = false;
                btnGuardar.innerHTML = btnGuardarHtml;
            }

            // Error boundary: renderizar errores en el contenedor del offcanvas
            const errorData = (response && response.data) ? response.data : { detail: 'Error al guardar el cliente.' };

            if (errorContainer) {
                errorContainer.classList.remove('d-none');
                errorContainer.classList.add('alert', 'alert-danger', 'mb-3');
                errorContainer.style.display = 'block';

                if (errorData.codigo === 'cliente_existente') {
                    // /desde-rut/ avisa que ya hay un cliente con ese NIT (nunca se pisa en silencio)
                    errorContainer.textContent = 'Ya existe un cliente con este NIT: ' + (errorData.razon_social || '') +
                        '. Búscalo en la lista en lugar de crearlo de nuevo.';
                } else if (errorData.codigo === 'datos_invalidos') {
                    errorContainer.textContent = (errorData.mensaje || 'El RUT no es válido') + ': ' +
                        formatApiError(errorData.detalle);
                } else if (errorData.detail && typeof errorData.detail === 'string') {
                    errorContainer.textContent = errorData.detail;
                } else {
                    // Formatear errores de campo (incluye contactos anidados)
                    const fields = Object.keys(errorData).filter(function(k) { return k !== 'detail'; });
                    if (fields.length > 0) {
                        // textContent: los mensajes del servidor pueden repetir datos del usuario
                        const lista = d.createElement('ul');
                        lista.className = 'mb-0';
                        fields.forEach(function(field) {
                            if (DOM.fields[field]) {
                                marcarError(d.querySelector(DOM.fields[field]), formatApiError(errorData[field]));
                            }
                            const li = d.createElement('li');
                            const etiqueta = d.createElement('strong');
                            const nombre = field === 'non_field_errors' ? 'General' : field.replace(/_/g, ' ');
                            etiqueta.textContent = nombre.charAt(0).toUpperCase() + nombre.slice(1) + ': ';
                            li.append(etiqueta, formatApiError(errorData[field]));
                            lista.appendChild(li);
                        });
                        errorContainer.replaceChildren(lista);
                    } else {
                        errorContainer.textContent = 'Error de validacion. Revise los datos del formulario.';
                    }
                }
                errorContainer.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }

            console.error('[clientes.editor:guardar] Error ' + (response?.status || 500), errorData);
        }
    }

    /**
     * Inicializar eventos del formulario
     */
    /** Cuentas bancarias del formulario: [{uuid?, banco, tipo_cuenta, numero_cuenta, titular}]. */
    function recolectarCuentas() {
        const cuentas = [];
        d.querySelectorAll('#contenedor-cuentas .cuenta-item').forEach((item) => {
            const banco = (item.querySelector('.cuenta-banco')?.value || '').trim();
            const numero = (item.querySelector('.cuenta-numero')?.value || '').trim();
            if (!banco && !numero) return;
            cuentas.push({
                uuid: item.getAttribute('data-cuenta-uuid') || '',
                banco,
                tipo_cuenta: item.querySelector('.cuenta-tipo')?.value || 'AHORROS',
                numero_cuenta: numero,
                titular: (item.querySelector('.cuenta-titular')?.value || '').trim(),
            });
        });
        return cuentas;
    }

    /** Agrega una fila vacia de cuenta bancaria (construida con DOM, sin innerHTML con datos). */
    function agregarCuenta() {
        const contenedor = d.querySelector('#contenedor-cuentas');
        if (!contenedor) return;
        const tarjeta = d.createElement('div');
        tarjeta.className = 'card mb-2 cuenta-item border-0 bg-light';
        const cuerpo = d.createElement('div');
        cuerpo.className = 'card-body p-2';
        const fila = d.createElement('div');
        fila.className = 'row g-2 align-items-end';

        const campo = (col, etiqueta, control) => {
            const c = d.createElement('div');
            c.className = col;
            const l = d.createElement('label');
            l.className = 'form-label small mb-0';
            l.textContent = etiqueta;
            c.append(l, control);
            fila.appendChild(c);
        };
        const input = (clase, extra) => {
            const i = d.createElement('input');
            i.type = 'text';
            i.className = 'form-control form-control-sm ' + clase;
            Object.assign(i, extra || {});
            return i;
        };
        const tipo = d.createElement('select');
        tipo.className = 'form-select form-select-sm cuenta-tipo';
        [['AHORROS', 'Ahorros'], ['CORRIENTE', 'Corriente']].forEach(([v, t]) => {
            const o = d.createElement('option');
            o.value = v;
            o.textContent = t;
            tipo.appendChild(o);
        });
        campo('col-md-4', 'Banco', input('cuenta-banco', { maxLength: 100, placeholder: 'Ej: Bancolombia' }));
        campo('col-md-3', 'Tipo', tipo);
        campo('col-md-3', 'Número de cuenta', input('cuenta-numero', { maxLength: 50, inputMode: 'numeric' }));
        const quitar = d.createElement('button');
        quitar.type = 'button';
        quitar.className = 'btn btn-sm btn-outline-danger btn-eliminar-cuenta';
        quitar.textContent = 'Quitar';
        const colQuitar = d.createElement('div');
        colQuitar.className = 'col-md-2 text-end';
        colQuitar.appendChild(quitar);
        fila.appendChild(colQuitar);
        campo('col-12', 'Titular (si no es el cliente)', input('cuenta-titular', { maxLength: 180 }));
        cuerpo.appendChild(fila);
        tarjeta.appendChild(cuerpo);
        contenedor.appendChild(tarjeta);
    }

    function initFormulario() {
        const offcanvasEl = d.querySelector(DOM.offcanvas);
        if (!offcanvasEl) return;

        // Cuentas bancarias del cliente
        d.querySelector('#btn-agregar-cuenta')?.addEventListener('click', agregarCuenta);
        d.querySelector('#contenedor-cuentas')?.addEventListener('click', (ev) => {
            const quitar = ev.target.closest('.btn-eliminar-cuenta');
            if (quitar) quitar.closest('.cuenta-item')?.remove();
        });

        // Botón agregar contacto
        const btnAgregarContacto = d.querySelector(DOM.btnAgregarContacto);
        if (btnAgregarContacto) {
            btnAgregarContacto.addEventListener('click', () => {
                w.ClienteUtils.agregarContacto(DOM.contenedorContactos);
            });
        }

        // Event delegation para eliminar contactos
        const contenedorContactos = d.querySelector(DOM.contenedorContactos);
        if (contenedorContactos) {
            contenedorContactos.addEventListener('click', w.ClienteUtils.eliminarContacto);
        }

        // Inicializar contactos
        if (contenedorContactos) {
            const clienteId = d.querySelector(DOM.clienteId)?.value;
            if (!clienteId) {
                // Modo CREAR: limpiar el contenedor e inyectar exactamente un contacto vacio
                contenedorContactos.innerHTML = '';
                w.ClienteUtils.agregarContacto(DOM.contenedorContactos);
            } else if (!contenedorContactos.querySelector('.contacto-item')) {
                // Modo EDITAR sin contactos previos: agregar uno vacio
                w.ClienteUtils.agregarContacto(DOM.contenedorContactos);
            }
            // Sincronizar visibilidad del boton Eliminar
            w.ClienteUtils._actualizarBotonesEliminar(contenedorContactos);
        }

        // Un campo marcado en rojo vuelve a la normalidad en cuanto se corrige.
        const formEl = d.querySelector(DOM.form);
        if (formEl) {
            const quitarError = (ev) => {
                if (ev.target.classList && ev.target.classList.contains('is-invalid')) {
                    ev.target.classList.remove('is-invalid');
                    if (!formEl.querySelector('.is-invalid')) {
                        const fb = offcanvasEl.querySelector(DOM.feedback);
                        if (fb) fb.classList.add('d-none');
                    }
                }
            };
            formEl.addEventListener('input', quitarError);
            formEl.addEventListener('change', quitarError);
        }

        // Al elegir el tipo de persona se sugiere el documento habitual (solo si aun esta vacio).
        const selPersona = d.querySelector(DOM.fields.tipo_persona);
        const selDocumento = d.querySelector(DOM.fields.tipo_documento);
        if (selPersona) {
            selPersona.addEventListener('change', () => mostrarReglasDelTipo(selPersona));
            mostrarReglasDelTipo(selPersona);
        }
        if (selPersona && selDocumento) {
            selPersona.addEventListener('change', () => {
                if (selDocumento.value) return;
                if (selPersona.value === 'JURIDICA') selDocumento.value = 'NIT';
                else if (selPersona.value === 'NATURAL') selDocumento.value = 'CC';
            });
        }

        // [v3.5.0] Lógica de Retenciones
        const checkRetenedor = d.querySelector(DOM.fields.es_retenedor);
        const contenedorRetenciones = d.querySelector('#contenedor-retenciones');
        
        if (checkRetenedor && contenedorRetenciones) {
            const toggleRetenciones = () => {
                const isRetenedor = checkRetenedor.checked;
                console.log('[clientes.editor] Toggling retenciones:', isRetenedor);
                
                if (isRetenedor) {
                    contenedorRetenciones.classList.remove('d-none');
                    contenedorRetenciones.style.display = 'block';
                } else {
                    contenedorRetenciones.classList.add('d-none');
                    contenedorRetenciones.style.display = 'none';
                }
                
                if (!isRetenedor) {
                    // Limpiar todo si se apaga el switch (Zero Waste Frontend)
                    ['aplica_retefuente', 'aplica_reteica', 'aplica_reteiva'].forEach(f => {
                        const cb = d.querySelector(DOM.fields[f]);
                        if (cb) cb.checked = false;
                    });
                    ['retefuente_porcentaje', 'reteica_porcentaje', 'reteiva_porcentaje'].forEach(f => {
                        const inp = d.querySelector(DOM.fields[f]);
                        if (inp) {
                            inp.value = 0;
                            inp.disabled = true;
                        }
                    });
                }
            };

            // v3.5.1: Control fino por campo de retención
            ['retefuente', 'reteica', 'reteiva'].forEach(key => {
                const cb = d.querySelector(DOM.fields[`aplica_${key}`]);
                const inp = d.querySelector(DOM.fields[`${key}_porcentaje`]);
                if (cb && inp) {
                    const syncInput = () => {
                        inp.disabled = !cb.checked;
                        if (!cb.checked) inp.value = 0;
                    };
                    cb.addEventListener('change', syncInput);
                    syncInput(); // Inicial
                }
            });

            checkRetenedor.addEventListener('change', toggleRetenciones);
            // Ejecutar inicial (para modo edición)
            toggleRetenciones();
        }

        // ⚠️ v2.62: Delegación de eventos para botones del formulario (evita duplicidad)
        const setupEventListeners = () => {
            const btnGuardar = d.querySelector(DOM.btnGuardar);
            if (btnGuardar) {
                // Clonar para limpiar listeners previos si el elemento persiste
                const newBtn = btnGuardar.cloneNode(true);
                btnGuardar.parentNode.replaceChild(newBtn, btnGuardar);
                newBtn.addEventListener('click', async (e) => {
                    e.preventDefault();
                    await guardarCliente();
                });
            }

            const form = d.querySelector(DOM.form);
            if (form) {
                form.onsubmit = async (e) => {
                    e.preventDefault();
                    await guardarCliente();
                };
            }
        };

        setupEventListeners();

        console.log('[clientes.editor] Formulario inicializado');
    }

    /**
     * [v3.5.0] Inicializar buscador asíncrono de cuentas contables
     */

    /**
     * Escuchar evento cuando el offcanvas se inyecta en el DOM
     */
    d.addEventListener('shown.bs.offcanvas', function(e) {
        if (e.target?.id === DOM.offcanvas.substring(1)) {
            initFormulario();
        }
    });

    // Inicialización en DOMContentLoaded (por si ya existe el offcanvas)
    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', function() {
            if (d.querySelector(DOM.offcanvas)) {
                initFormulario();
            }
        });
    } else if (d.querySelector(DOM.offcanvas)) {
        initFormulario();
    }

    // Exponer API pública
    w.ClientesEditorModule = {
        guardar: guardarCliente
    };

    w.AppCliente.form = w.ClientesEditorModule;

})(window, document);
