// @ts-nocheck
/**
 * Feature: Editor/Formulario - MailInboxConfig (buzones de correo, Fase 6)
 * Maneja: guardado, probar conexion, toggle password, HTMX settle.
 * Namespace: window.MailInboxConfigEditorModule
 *
 * Probar conexion: en edicion con la contrasena vacia (el caso normal) prueba la
 * configuracion GUARDADA (POST {uuid}/test-connection/). En el CRM siempre mandaba
 * el formulario con password '' y la prueba de un buzon guardado fallaba siempre.
 */
(function(w, d) {
    'use strict';

    const MOD = '[mailinboxconfig.editor]';
    const CONTAINER_ID = 'offcanvas-container-mailinbox';
    const API = '/api/v1/empresas/mail-inbox-config/';

    // ── Helpers ───────────────────────────────────────────────────────────────

    function _recolectarPayload(form, isEdit) {
        const fd  = new FormData(form);
        const out = {};
        const boolFields = ['is_active', 'imap_ssl', 'imap_starttls', 'imap_mark_as_seen'];
        const intFields  = ['imap_port', 'imap_max_attachment_mb'];

        for (const [k, v] of fd.entries()) {
            if (k === 'uuid') continue;
            if (k === 'imap_password' && isEdit && (!v || !v.trim())) continue;
            if (boolFields.includes(k)) { out[k] = (v === 'on'); continue; }
            if (intFields.includes(k))  { out[k] = parseInt(v) || null; continue; }
            out[k] = v || null;
        }

        boolFields.forEach(f => { if (!(f in out)) out[f] = false; });
        return out;
    }

    function _mensajeError(data) {
        if (!data) return 'Error al guardar';
        if (typeof data === 'string') return data;
        if (data.error || data.detail) return data.error || data.detail;
        // Errores de campo de DRF: {"campo": ["msg"]}
        return Object.entries(data)
            .map(([campo, errs]) => `${campo}: ${[].concat(errs).join(' ')}`)
            .join(' | ');
    }

    function _mostrarResultado(el, ok, texto) {
        if (!el) return;
        el.className = `mt-2 alert small ${ok ? 'alert-success' : 'alert-danger'}`;
        el.replaceChildren();
        const icon = d.createElement('i');
        icon.className = `bi ${ok ? 'bi-check-circle' : 'bi-x-circle'} me-1`;
        el.append(icon, d.createTextNode(texto));
    }

    // ── Inicializar formulario (llamado tras htmx:afterSettle) ────────────────

    function initForm() {
        const offcanvasEl = d.getElementById('offcanvas-mailinbox');
        if (!offcanvasEl) return;

        // initForm() se programa en cada apertura del offcanvas: un solo init por render.
        if (offcanvasEl.dataset.editorInitialized) return;
        offcanvasEl.dataset.editorInitialized = 'true';

        const form       = d.getElementById('form-mailinbox');
        const btnGuardar = d.getElementById('btn-guardar-mailinbox');
        const btnProbar  = d.getElementById('btn-probar-conexion-mailinbox');
        const configUuid = offcanvasEl.dataset.configUuid || d.getElementById('mailinbox-uuid')?.value;
        const isEdit     = !!(configUuid && configUuid.trim() !== '');

        // Toggle password visibility
        offcanvasEl.querySelectorAll('.btn-toggle-pwd').forEach(btn => {
            btn.addEventListener('click', () => {
                const inp = d.getElementById(btn.dataset.target);
                if (!inp) return;
                inp.type = inp.type === 'password' ? 'text' : 'password';
                btn.querySelector('i').className = inp.type === 'password' ? 'bi bi-eye' : 'bi bi-eye-slash';
            });
        });

        // Guardar
        if (btnGuardar && form) {
            btnGuardar.addEventListener('click', async () => {
                if (!form.checkValidity()) { form.reportValidity(); return; }

                const prev = btnGuardar.innerHTML;
                btnGuardar.disabled = true;
                btnGuardar.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Guardando...';

                try {
                    const payload = _recolectarPayload(form, isEdit);
                    const method  = isEdit ? 'PATCH' : 'POST';
                    const url     = isEdit ? `${API}${configUuid}/` : API;

                    const resp = await w.Sintel.Core.Http.request(method, url, payload);

                    if (!resp.ok) {
                        w.SintelFeedback?.error?.(_mensajeError(resp.data));
                        return;
                    }

                    w.SintelFeedback?.success?.(isEdit ? 'Configuracion actualizada' : 'Configuracion creada');
                    bootstrap.Offcanvas.getInstance(offcanvasEl)?.hide();
                    d.dispatchEvent(new Event('mailinboxConfigGuardado'));

                } catch (err) {
                    console.error(`${MOD} Error guardando:`, err);
                    w.SintelFeedback?.error?.('Error inesperado al guardar');
                } finally {
                    btnGuardar.disabled = false;
                    btnGuardar.innerHTML = prev;
                }
            });
        }

        // Probar conexion
        if (btnProbar && form) {
            btnProbar.addEventListener('click', async () => {
                const resultEl = d.getElementById('test-connection-result');
                const prev = btnProbar.innerHTML;
                btnProbar.disabled = true;
                btnProbar.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Probando...';

                try {
                    const fd = new FormData(form);
                    const password = fd.get('imap_password') || '';
                    let resp;
                    if (isEdit && !password) {
                        resp = await w.Sintel.Core.Http.request('POST', `${API}${configUuid}/test-connection/`);
                    } else {
                        resp = await w.Sintel.Core.Http.request('POST', `${API}test-connection/`, {
                            host:         fd.get('imap_host'),
                            port:         parseInt(fd.get('imap_port')) || 993,
                            protocol:     'imap',
                            username:     fd.get('imap_username'),
                            password:     password,
                            use_ssl:      fd.get('imap_ssl')      === 'on',
                            use_starttls: fd.get('imap_starttls') === 'on',
                        });
                    }

                    const ok = !!(resp.ok && resp.data?.ok);
                    const texto = resp.data?.message || (ok ? 'Conexion exitosa' : _mensajeError(resp.data));
                    _mostrarResultado(resultEl, ok, texto);
                } catch (err) {
                    console.error(`${MOD} Error probando conexion:`, err);
                    _mostrarResultado(resultEl, false, `Error: ${err.message}`);
                } finally {
                    btnProbar.disabled = false;
                    btnProbar.innerHTML = prev;
                }
            });
        }
    }

    // ── Listener HTMX: muestra el offcanvas y activa el formulario tras el swap ──

    function setupOffcanvasLoadListener() {
        d.body.addEventListener('htmx:afterSettle', (evt) => {
            const target = evt.detail.target;
            if (!target || target.id !== CONTAINER_ID) return;

            const offcanvasEl = target.querySelector('#offcanvas-mailinbox');
            if (offcanvasEl && w.bootstrap?.Offcanvas) {
                // SSoT anti-backdrops: nunca getOrCreateInstance directo.
                w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
                setTimeout(initForm, 80);
            }
        });
    }

    setupOffcanvasLoadListener();

    w.MailInboxConfigEditorModule = { initForm };

})(window, document);
