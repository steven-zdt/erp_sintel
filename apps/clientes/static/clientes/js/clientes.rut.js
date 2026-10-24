/**
 * Feature: "Cargar RUT" en el formulario de nuevo cliente.
 *
 * Flujo: el usuario sube el PDF del RUT -> POST /api/v1/documentos/rut/digest/ (el OCR tarda ~2 min, va en cola
 * y se consulta con GET; sin cola cae a modo sincrono) -> el formulario se autocompleta con `sugerencia_cliente`
 * (las reglas fiscales viven en el servidor, no aqui) -> el usuario revisa y guarda con POST /clientes/desde-rut/.
 *
 * Seguridad: todo texto que viene del documento se escribe con textContent / value, nunca con innerHTML.
 * Depende de: Sintel.Core.Http (core-http.js), ClienteUtils y clientesAPI.
 */
(function (w, d) {
    'use strict';

    w.AppCliente = w.AppCliente || {};

    const URL_DIGEST = '/api/v1/documentos/rut/digest/';
    const MAX_BYTES = 10 * 1024 * 1024;
    const POLL_MS = 3000;
    const POLL_MAX_MS = 6 * 60 * 1000;

    const DOM = {
        offcanvas: '#offcanvas-cliente',
        archivo: '#rut-archivo',
        btnLeer: '#btn-leer-rut',
        btnQuitar: '#btn-quitar-rut',
        estado: '#rut-estado',
        revision: '#rut-revision',
        resumen: '#rut-resumen',
        avisos: '#rut-avisos',
        responsabilidades: '#rut-responsabilidades',
    };

    // Campo del formulario <- clave de la sugerencia del servidor.
    const CAMPOS_TEXTO = ['razon_social', 'nombre_comercial', 'email', 'telefono', 'direccion', 'ciudad'];
    // Campos del cliente que viajan como "ajustes" al guardar (el NIT sale del RUT, no del formulario).
    const AJUSTES = [
        'tipo_persona', 'razon_social', 'nombre_comercial', 'regimen_tributario', 'es_retenedor',
        'aplica_retefuente', 'retefuente_porcentaje', 'aplica_reteica', 'reteica_porcentaje',
        'aplica_reteiva', 'reteiva_porcentaje', 'email', 'telefono', 'direccion', 'ciudad',
        'observaciones', 'activo',
    ];
    // Ruta del dato en el resultado -> campo del formulario (para resaltar lo que requiere revision).
    const RUTA_A_CAMPO = {
        'identificacion.nit': 'numero_documento',
        'identificacion.razon_social': 'razon_social',
        'identificacion.nombre_comercial': 'nombre_comercial',
        'ubicacion.correo_electronico': 'email',
        'ubicacion.telefono_1': 'telefono',
        'ubicacion.direccion_principal': 'direccion',
        'ubicacion.ciudad': 'ciudad',
    };

    const q = (sel) => d.querySelector(sel);
    const campo = (nombre) => q('#cliente-' + nombre);

    function mensajeError(resp) {
        const e = resp && resp.data ? resp.data : {};
        const codigos = {
            sin_archivo: 'Elige primero el archivo PDF del RUT.',
            pdf_invalido: 'El archivo no es un PDF válido o supera los 10 MB.',
            no_es_rut: 'Este PDF no parece un RUT de la DIAN. Revisa que sea el formulario correcto.',
            ocr_no_disponible: 'El lector de RUT no está disponible en este servidor. Puedes llenar los datos a mano.',
            cola_no_disponible: 'El servidor no puede procesar documentos en este momento. Intenta más tarde.',
            trabajo_no_encontrado: 'La lectura expiró. Vuelve a subir el RUT.',
        };
        if (e.codigo && codigos[e.codigo]) return codigos[e.codigo];
        if (resp && resp.status === 403) return 'No tienes permiso para leer RUT.';
        if (resp && resp.status === 0) return 'No hay conexión con el servidor.';
        return (e.mensaje || e.detail || 'No se pudo leer el RUT.') + (resp && resp.status ? ' (HTTP ' + resp.status + ')' : '');
    }

    function setEstado(tipo, texto) {
        const el = q(DOM.estado);
        if (!el) return;
        el.className = 'erp-rut__estado erp-rut__estado--' + tipo;
        el.replaceChildren();
        if (tipo === 'progreso') {
            const sp = d.createElement('span');
            sp.className = 'spinner-border spinner-border-sm me-2';
            sp.setAttribute('aria-hidden', 'true');
            el.appendChild(sp);
        }
        el.appendChild(d.createTextNode(texto));
    }

    function ocultarEstado() {
        const el = q(DOM.estado);
        if (el) el.className = 'erp-rut__estado d-none';
    }

    const dormir = (ms) => new Promise((r) => setTimeout(r, ms));

    function formDatos(archivo) {
        const fd = new FormData();
        fd.append('archivo', archivo);
        return fd;
    }

    async function esperarResultado(jobId, inicio) {
        while (Date.now() - inicio < POLL_MAX_MS) {
            await dormir(POLL_MS);
            const seg = Math.round((Date.now() - inicio) / 1000);
            setEstado('progreso', 'Leyendo el RUT… ' + seg + ' s (puede tardar un par de minutos)');
            const r = await w.Sintel.Core.Http.get(URL_DIGEST + jobId + '/');
            if (r.status === 202) continue;
            return r;
        }
        return { ok: false, status: 0, data: { mensaje: 'La lectura tardó demasiado. Intenta de nuevo.' } };
    }

    async function leerRut() {
        const input = q(DOM.archivo);
        const archivo = input && input.files && input.files[0];
        const btn = q(DOM.btnLeer);
        if (!archivo) return setEstado('error', mensajeError({ data: { codigo: 'sin_archivo' } }));
        if (archivo.size > MAX_BYTES || !/\.pdf$/i.test(archivo.name)) {
            return setEstado('error', mensajeError({ data: { codigo: 'pdf_invalido' } }));
        }
        btn.disabled = true;
        setEstado('progreso', 'Subiendo el RUT…');
        const inicio = Date.now();
        try {
            let r = await w.Sintel.Core.Http.upload('POST', URL_DIGEST, formDatos(archivo));
            if (r.status === 503 && r.data && r.data.codigo === 'cola_no_disponible') {
                // Sin cola de trabajos (entorno de desarrollo): se procesa en la misma peticion.
                setEstado('progreso', 'Leyendo el RUT… (puede tardar un par de minutos)');
                r = await w.Sintel.Core.Http.upload('POST', URL_DIGEST + '?modo=sync', formDatos(archivo));
            } else if (r.status === 202 && r.data && r.data.id) {
                setEstado('progreso', 'Leyendo el RUT… (puede tardar un par de minutos)');
                r = await esperarResultado(r.data.id, inicio);
            }
            if (!r.ok || !r.data || r.data.estado !== 'LISTO') {
                return setEstado('error', mensajeError(r));
            }
            aplicarResultado(r.data);
            setEstado('ok', 'Listo: revisa los datos y guarda el cliente.');
        } finally {
            btn.disabled = !(input.files && input.files[0]);
        }
    }

    // ── Autocompletado ────────────────────────────────────────────────────

    function poner(nombre, valor) {
        const el = campo(nombre);
        if (!el || valor === undefined || valor === null) return;
        el.value = valor;
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }

    function marcarRevisar(nombre, texto) {
        const el = campo(nombre);
        if (!el) return;
        el.classList.add('erp-rut-revisar');
        el.setAttribute('title', texto || 'Revisa este dato: la lectura del RUT tuvo poca confianza.');
    }

    function limpiarMarcas() {
        d.querySelectorAll('#form-cliente .erp-rut-revisar').forEach((el) => {
            el.classList.remove('erp-rut-revisar');
            el.removeAttribute('title');
        });
    }

    function bloquearIdentificacion(bloquear) {
        ['numero_documento', 'tipo_documento'].forEach((n) => {
            const el = campo(n);
            if (!el) return;
            if (el.tagName === 'SELECT') el.disabled = bloquear;
            else el.readOnly = bloquear;
        });
    }

    function precargarRepresentante(contacto) {
        const cont = q('#contenedor-contactos');
        if (!contacto || !cont) return false;
        let fila = cont.querySelector('.contacto-item');
        const vacia = !fila || !(fila.querySelector('.contacto-nombre').value || '').trim();
        if (!vacia) return false; // no pisamos lo que el usuario ya escribio
        if (!fila) { w.ClienteUtils.agregarContacto('#contenedor-contactos'); fila = cont.querySelector('.contacto-item'); }
        fila.querySelector('.contacto-nombre').value = contacto.nombre_completo || '';
        fila.querySelector('.contacto-cargo').value = contacto.cargo || '';
        fila.querySelector('.contacto-email').value = contacto.email || '';
        fila.querySelector('.contacto-telefono').value = contacto.telefono || '';
        fila.querySelector('.contacto-principal').checked = !!contacto.is_principal;
        fila.querySelector('.contacto-representante-legal').checked = !!contacto.es_representante_legal;
        return true;
    }

    function aplicarResultado(res) {
        limpiarMarcas();
        const sug = res.sugerencia_cliente;
        const datos = res.datos || {};
        if (!sug || !sug.cliente) {
            return setEstado('error', 'El RUT se leyó pero no se pudo armar el cliente. Revisa el documento o llena los datos a mano.');
        }
        const c = sug.cliente;
        poner('tipo_persona', c.tipo_persona);
        poner('tipo_documento', c.tipo_documento);
        poner('numero_documento', c.numero_documento);
        poner('regimen_tributario', c.regimen_tributario);
        CAMPOS_TEXTO.forEach((n) => poner(n, c[n]));
        const retenedor = campo('es_retenedor');
        if (retenedor) {
            retenedor.checked = !!c.es_retenedor;
            retenedor.dispatchEvent(new Event('change', { bubbles: true })); // muestra u oculta las retenciones
        }
        const representante = precargarRepresentante(sug.contacto_representante);
        bloquearIdentificacion(true);

        const baja = ((datos.validaciones || {}).campos_con_confianza_baja) || [];
        baja.forEach((ruta) => RUTA_A_CAMPO[ruta] && marcarRevisar(RUTA_A_CAMPO[ruta]));
        if (representante) {
            const fila = q('#contenedor-contactos .contacto-item .contacto-email');
            if (fila) fila.setAttribute('title', 'El RUT no trae el correo del representante: se puso el de la empresa. Cámbialo si hace falta.');
        }

        w.AppCliente.rutDigest = { datos, sugerencia: sug, estado: res.estado_digest };
        pintarRevision(res, sug, representante);
    }

    function pintarRevision(res, sug, representante) {
        const panel = q(DOM.revision);
        if (!panel) return;
        const resumen = q(DOM.resumen);
        const nit = sug.cliente.numero_documento + (sug.dv !== null && sug.dv !== undefined ? '-' + sug.dv : '');
        resumen.replaceChildren();
        const t = d.createElement('strong');
        t.textContent = sug.cliente.razon_social;
        resumen.append(t, d.createTextNode(' · NIT ' + nit + (sug.ciiu_principal ? ' · CIIU ' + sug.ciiu_principal : '')));

        const avisos = q(DOM.avisos);
        avisos.replaceChildren();
        const lista = [];
        if ((res.datos.origen || {}).documento_en_tramite) lista.push('Este RUT está «en trámite»: no es el documento definitivo de la DIAN.');
        (res.errores || []).forEach((e) => lista.push(e));
        (res.advertencias || []).forEach((a) => lista.push(a));
        if (res.estado_digest !== 'OK' && !lista.length) lista.push('Revisa los datos antes de guardar.');
        if (representante) lista.push('Se agregó el representante legal como contacto: confirma su correo.');
        lista.forEach((txt) => {
            const li = d.createElement('li');
            li.textContent = txt;
            avisos.appendChild(li);
        });

        const resp = q(DOM.responsabilidades);
        resp.replaceChildren();
        (res.datos.responsabilidades || []).forEach((r) => {
            const b = d.createElement('span');
            b.className = 'badge text-bg-light border fw-normal';
            b.textContent = r.codigo + ' · ' + r.descripcion;
            resp.appendChild(b);
        });
        panel.classList.remove('d-none');
    }

    function quitarRut() {
        w.AppCliente.rutDigest = null;
        limpiarMarcas();
        bloquearIdentificacion(false);
        const panel = q(DOM.revision);
        if (panel) panel.classList.add('d-none');
        const input = q(DOM.archivo);
        if (input) input.value = '';
        const btn = q(DOM.btnLeer);
        if (btn) btn.disabled = true;
        ocultarEstado();
    }

    /**
     * Arma el cuerpo de POST /clientes/desde-rut/ a partir de lo que el usuario dejo en el formulario.
     * Lo llama clientes.editor.js al guardar cuando hay un RUT cargado.
     */
    function construirPeticion(payload) {
        const rut = w.AppCliente.rutDigest;
        const ajustes = {};
        AJUSTES.forEach((k) => { if (payload[k] !== undefined) ajustes[k] = payload[k]; });
        return {
            datos: rut.datos,
            sobrescribir: false,
            ajustes,
            contactos: payload.contactos || [],
        };
    }

    function init() {
        w.AppCliente.rutDigest = null;
        const input = q(DOM.archivo);
        if (!input || input.dataset.rutListo) return;
        input.dataset.rutListo = '1';
        input.addEventListener('change', () => {
            const btn = q(DOM.btnLeer);
            btn.disabled = !(input.files && input.files[0]);
            ocultarEstado();
        });
        q(DOM.btnLeer).addEventListener('click', leerRut);
        q(DOM.btnQuitar).addEventListener('click', quitarRut);
    }

    d.addEventListener('shown.bs.offcanvas', (e) => {
        if (e.target && e.target.id === DOM.offcanvas.substring(1)) init();
    });
    if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', init);
    else init();

    w.AppCliente.rut = { construirPeticion, aplicarResultado, quitar: quitarRut, leer: leerRut };
})(window, document);
