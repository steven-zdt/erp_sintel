/**
 * Sintel.RutDigest -- cliente compartido del servicio RUT Digest (PLAN_RUT_DIGEST.md).
 *
 * Lo usan los formularios de Clientes y Proveedores ("Cargar RUT"): sube el PDF a
 * POST /api/v1/documentos/rut/digest/ (el OCR tarda ~2 min: va en cola y se consulta con GET; sin cola cae a
 * modo sincrono), maneja los estados y errores, y pinta el panel de revision. Cada modulo aporta solo lo suyo:
 * como se rellena SU formulario (`aplicar`) y como se arma su peticion de guardado.
 *
 * Seguridad: todo texto que viene del documento se escribe con textContent / value, nunca con innerHTML.
 * Depende de: Sintel.Core.Http (lib/core-http.js). El marcado esta en core/partials/_cargar_rut.html.
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    if (w.Sintel.RutDigest) return; // el workspace carga los assets de varios modulos: una sola instancia

    const URL_DIGEST = '/api/v1/documentos/rut/digest/';
    const MAX_BYTES = 10 * 1024 * 1024;
    const POLL_MS = 3000;
    const POLL_MAX_MS = 6 * 60 * 1000;

    const MENSAJES = {
        sin_archivo: 'Elige primero el archivo PDF del RUT.',
        pdf_invalido: 'El archivo no es un PDF válido o supera los 10 MB.',
        no_es_rut: 'Este PDF no parece un RUT de la DIAN. Revisa que sea el formulario correcto.',
        ocr_no_disponible: 'El lector de RUT no está disponible en este servidor. Puedes llenar los datos a mano.',
        cola_no_disponible: 'El servidor no puede procesar documentos en este momento. Intenta más tarde.',
        trabajo_no_encontrado: 'La lectura expiró. Vuelve a subir el RUT.',
    };

    function mensajeError(resp) {
        const e = resp && resp.data ? resp.data : {};
        if (e.codigo && MENSAJES[e.codigo]) return MENSAJES[e.codigo];
        if (resp && resp.status === 403) return 'No tienes permiso para leer RUT.';
        if (resp && resp.status === 0) return 'No hay conexión con el servidor.';
        return (e.mensaje || e.detail || 'No se pudo leer el RUT.') + (resp && resp.status ? ' (HTTP ' + resp.status + ')' : '');
    }

    /** Devuelve el codigo de error si el archivo no sirve, o null. */
    function validarArchivo(archivo) {
        if (!archivo) return 'sin_archivo';
        if (archivo.size > MAX_BYTES || !/\.pdf$/i.test(archivo.name)) return 'pdf_invalido';
        return null;
    }

    function setEstado(el, tipo, texto) {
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

    function ocultarEstado(el) {
        if (el) el.className = 'erp-rut__estado d-none';
    }

    const dormir = (ms) => new Promise((r) => setTimeout(r, ms));

    function formDatos(archivo) {
        const fd = new FormData();
        fd.append('archivo', archivo);
        return fd;
    }

    async function esperar(jobId, inicio, alProgreso) {
        while (Date.now() - inicio < POLL_MAX_MS) {
            await dormir(POLL_MS);
            alProgreso('Leyendo el RUT… ' + Math.round((Date.now() - inicio) / 1000) + ' s (puede tardar un par de minutos)');
            const r = await w.Sintel.Core.Http.get(URL_DIGEST + jobId + '/');
            if (r.status === 202) continue;
            return r;
        }
        return { ok: false, status: 0, data: { mensaje: 'La lectura tardó demasiado. Intenta de nuevo.' } };
    }

    /**
     * Sube el PDF y espera el resultado. `alProgreso(texto)` informa el avance.
     * Devuelve {ok: true, data} con el resultado del digest, o {ok: false, mensaje}.
     */
    async function leer(archivo, alProgreso) {
        const falla = validarArchivo(archivo);
        if (falla) return { ok: false, mensaje: MENSAJES[falla] };
        const Http = w.Sintel.Core.Http;
        const inicio = Date.now();
        alProgreso('Subiendo el RUT…');
        let r = await Http.upload('POST', URL_DIGEST, formDatos(archivo));
        if (r.status === 503 && r.data && r.data.codigo === 'cola_no_disponible') {
            // Sin cola de trabajos (entorno de desarrollo): se procesa en la misma peticion.
            alProgreso('Leyendo el RUT… (puede tardar un par de minutos)');
            r = await Http.upload('POST', URL_DIGEST + '?modo=sync', formDatos(archivo));
        } else if (r.status === 202 && r.data && r.data.id) {
            alProgreso('Leyendo el RUT… (puede tardar un par de minutos)');
            r = await esperar(r.data.id, inicio, alProgreso);
        }
        if (!r.ok || !r.data || r.data.estado !== 'LISTO') return { ok: false, mensaje: mensajeError(r) };
        return { ok: true, data: r.data };
    }

    /** Panel de revision: titulo, detalle, avisos y responsabilidades (todo con textContent). */
    function pintarRevision(raiz, info) {
        const panel = raiz.querySelector('#rut-revision');
        if (!panel) return;
        const resumen = raiz.querySelector('#rut-resumen');
        resumen.replaceChildren();
        const t = d.createElement('strong');
        t.textContent = info.titulo;
        resumen.append(t, d.createTextNode(' · ' + info.detalle));

        const avisos = raiz.querySelector('#rut-avisos');
        avisos.replaceChildren();
        (info.avisos || []).forEach((txt) => {
            const li = d.createElement('li');
            li.textContent = txt;
            avisos.appendChild(li);
        });

        const resp = raiz.querySelector('#rut-responsabilidades');
        resp.replaceChildren();
        (info.responsabilidades || []).forEach((r) => {
            const b = d.createElement('span');
            b.className = 'badge text-bg-light border fw-normal';
            b.textContent = r.codigo + ' · ' + r.descripcion;
            resp.appendChild(b);
        });
        panel.classList.remove('d-none');
    }

    /** Avisos estandar a partir del resultado del digest (RUT en tramite, errores y advertencias). */
    function avisosDe(res) {
        const lista = [];
        if (((res.datos || {}).origen || {}).documento_en_tramite) {
            lista.push('Este RUT está «en trámite»: no es el documento definitivo de la DIAN.');
        }
        (res.errores || []).forEach((e) => lista.push(e));
        (res.advertencias || []).forEach((a) => lista.push(a));
        if (res.estado_digest !== 'OK' && !lista.length) lista.push('Revisa los datos antes de guardar.');
        return lista;
    }

    /**
     * Conecta el bloque "Cargar RUT" de un formulario.
     *   cfg.offcanvas   selector del offcanvas que lo contiene (p. ej. '#offcanvas-cliente')
     *   cfg.aplicar(res)  rellena el formulario con el resultado y devuelve
     *                     {titulo, detalle, avisos?} para el panel (o null si no pudo)
     *   cfg.quitar()      deja el formulario como antes de cargar el RUT
     */
    function montar(cfg) {
        function iniciar() {
            const raiz = d.querySelector(cfg.offcanvas);
            if (!raiz) return;
            const input = raiz.querySelector('#rut-archivo');
            if (!input || input.dataset.rutListo) return;
            input.dataset.rutListo = '1';
            if (cfg.quitar) cfg.quitar(); // formulario nuevo: ningun RUT cargado de una apertura anterior
            const estado = raiz.querySelector('#rut-estado');
            const btnLeer = raiz.querySelector('#btn-leer-rut');
            const hayArchivo = () => !!(input.files && input.files[0]);

            input.addEventListener('change', () => {
                btnLeer.disabled = !hayArchivo();
                ocultarEstado(estado);
            });
            btnLeer.addEventListener('click', async () => {
                const falla = validarArchivo(input.files && input.files[0]);
                if (falla) return setEstado(estado, 'error', MENSAJES[falla]);
                btnLeer.disabled = true;
                try {
                    const r = await leer(input.files[0], (txt) => setEstado(estado, 'progreso', txt));
                    if (!r.ok) return setEstado(estado, 'error', r.mensaje);
                    const info = cfg.aplicar(r.data);
                    if (!info) {
                        return setEstado(estado, 'error',
                            'El RUT se leyó pero no se pudo armar el formulario. Revisa el documento o llena los datos a mano.');
                    }
                    pintarRevision(raiz, { ...info, avisos: (info.avisos || []).concat(avisosDe(r.data)),
                        responsabilidades: (r.data.datos || {}).responsabilidades });
                    setEstado(estado, 'ok', 'Listo: revisa los datos y guarda.');
                } finally {
                    btnLeer.disabled = !hayArchivo();
                }
            });
            raiz.querySelector('#btn-quitar-rut').addEventListener('click', () => {
                cfg.quitar();
                raiz.querySelector('#rut-revision').classList.add('d-none');
                input.value = '';
                btnLeer.disabled = true;
                ocultarEstado(estado);
            });
        }

        d.addEventListener('shown.bs.offcanvas', (e) => {
            if (e.target && '#' + e.target.id === cfg.offcanvas) iniciar();
        });
        d.addEventListener('htmx:afterSettle', iniciar); // formularios que se inyectan con HTMX (idempotente)
        if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar);
        else iniciar();
    }

    w.Sintel.RutDigest = { URL_DIGEST, mensajeError, validarArchivo, leer, setEstado, ocultarEstado, pintarRevision, avisosDe, montar };
})(window, document);
