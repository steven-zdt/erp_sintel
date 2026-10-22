/**
 * Feature: Listado de MailInboxConfig (buzones de correo, Fase 6)
 * Tabla server-rendered via django-tables2 + HTMX (#mailinboxconfig-panel,
 * cargada por hx-get/hx-trigger en mailinbox_list.html). Lookup por uuid.
 * Namespace: window.MailInboxConfigListModule
 */
(function(w, d) {
    'use strict';

    const MOD = '[mailinboxconfig.list]';
    const CONTAINER_ID = 'offcanvas-container-mailinbox';
    const API = '/api/v1/empresas/mail-inbox-config/';

    // Dispara el evento que el panel HTMX escucha
    // (hx-trigger="load, mailinboxconfig-updated from:body").
    w.refreshMailInboxConfigTable = function () {
        d.body.dispatchEvent(new CustomEvent('mailinboxconfig-updated'));
    };

    function initListEvents() {
        d.body.addEventListener('click', async (e) => {
            const btnEdit   = e.target.closest('#mailinboxconfig-panel .btn-edit-mailinbox');
            const btnDelete = e.target.closest('#mailinboxconfig-panel .btn-delete-mailinbox');

            if (btnEdit) {
                e.preventDefault();
                e.stopPropagation();
                const uuid = btnEdit.getAttribute('data-uuid');
                const originalHTML = btnEdit.innerHTML;
                btnEdit.disabled = true;
                btnEdit.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    // No llamar mostrarOffcanvasSeguro() aqui: el listener htmx:afterSettle de
                    // mailinboxconfig_editor.js ya lo muestra (dos show() rompian Bootstrap).
                    await htmx.ajax('GET', `${API}render-offcanvas/?uuid=${encodeURIComponent(uuid)}`, {
                        target: `#${CONTAINER_ID}`,
                        swap: 'innerHTML'
                    });
                } catch (error) {
                    console.error(`${MOD} Error abriendo editor:`, error);
                    w.SintelFeedback?.error?.('Error al cargar el formulario');
                } finally {
                    btnEdit.disabled = false;
                    btnEdit.innerHTML = originalHTML;
                }
            }

            if (btnDelete) {
                e.preventDefault();
                e.stopPropagation();
                const uuid = btnDelete.getAttribute('data-uuid');
                if (!uuid || !(await w.UIManager?.confirm('Eliminar esta configuracion de buzon?'))) return;
                const originalHTML = btnDelete.innerHTML;
                btnDelete.disabled = true;
                btnDelete.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    const res = await w.Sintel.Core.Http.request('DELETE', `${API}${uuid}/`);
                    if (res.ok) {
                        w.SintelFeedback?.success?.('Configuracion eliminada');
                        d.dispatchEvent(new Event('mailinboxConfigGuardado'));
                    } else {
                        w.SintelFeedback?.error?.(res.data?.error || res.data?.detail || 'Error al eliminar');
                    }
                } catch (error) {
                    console.error(`${MOD} Error eliminando:`, error);
                } finally {
                    btnDelete.disabled = false;
                    btnDelete.innerHTML = originalHTML;
                }
            }
        });
    }

    function init() {
        initListEvents();
        d.addEventListener('mailinboxConfigGuardado', () => w.refreshMailInboxConfigTable());
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    w.MailInboxConfigListModule = {
        init,
        refresh: () => w.refreshMailInboxConfigTable()
    };

})(window, document);
