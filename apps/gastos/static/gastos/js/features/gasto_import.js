// @ts-nocheck
/**
 * Gasto Import Module -- wizard de importacion masiva (Excel/CSV).
 *
 * PLAN_IMPORTAR_EXPORTAR_GASTOS_EXCEL_CSV_LOOP.md. Mismo mirror que
 * apps/empleados/static/empleados/js/features/empleado_import.js.
 * Namespace: window.Sintel.Gastos.GastoImport
 */
(function () {
    'use strict';

    window.Sintel = window.Sintel || {};
    window.Sintel.Gastos = window.Sintel.Gastos || {};

    const MOD = '[GastoImport]';
    const CONTAINER_ID = 'offcanvas-container-gastos';
    const OFFCANVAS_ID = 'offcanvas-importar-gastos';

    const STATUS_BADGE = {
        VALID: { clase: 'success', texto: 'Válida' },
        INVALID: { clase: 'danger', texto: 'Inválida' },
        DUPLICATE_ROW: { clase: 'warning text-dark', texto: 'Posible duplicado' },
        CREATED: { clase: 'success', texto: 'Creada' },
        FAILED: { clase: 'danger', texto: 'Error' },
        PENDING: { clase: 'secondary', texto: 'Pendiente' },
    };

    const ESTADO_BATCH_TEXTO = {
        PREVIEW: 'previsualizado',
        VALIDATING: 'validando',
        READY: 'listo para importar',
        PROCESSING: 'procesando',
        COMPLETED: 'completado',
        PARTIAL: 'completado con errores',
        FAILED: 'fallido',
        CANCELED: 'cancelado',
    };

    let _currentBatchUuid = null;
    let _busy = false;

    function _mostrarOffcanvasSeguro(el) {
        return window.Sintel?.Core?.mostrarOffcanvasSeguro(el);
    }

    function _mensajeError(status, data) {
        if (data && typeof data.message === 'string' && data.message) return data.message;
        return window.Sintel.Core.Http.normalizeError(status, data);
    }

    function _mostrarError(offcanvasEl, mensaje) {
        const el = offcanvasEl.querySelector('#import-gast-error');
        if (!el) return;
        el.textContent = mensaje;
        el.classList.remove('d-none');
    }

    function _ocultarError(offcanvasEl) {
        const el = offcanvasEl.querySelector('#import-gast-error');
        if (el) el.classList.add('d-none');
    }

    function _irAPaso(offcanvasEl, n) {
        [1, 2, 3].forEach((i) => {
            const paso = offcanvasEl.querySelector(`#import-gast-paso-${i}`);
            if (paso) paso.classList.toggle('d-none', i !== n);
        });
    }

    function _renderRows(offcanvasEl, rows) {
        const tbody = offcanvasEl.querySelector('#import-gast-rows-body');
        if (!tbody) return;
        tbody.innerHTML = '';
        rows.forEach((row) => {
            const badge = STATUS_BADGE[row.status] || STATUS_BADGE.PENDING;
            const nit = (row.normalized_data && row.normalized_data.proveedor_nit)
                || (row.raw_data && row.raw_data.proveedor_nit) || '-';
            const subtotal = (row.raw_data && row.raw_data.subtotal) || '-';
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td>${row.row_number}</td>
                <td>${nit}</td>
                <td>${subtotal}</td>
                <td><span class="badge bg-${badge.clase} import-row-status">${badge.texto}</span></td>
                <td class="small text-muted">${row.error_message || ''}</td>
            `;
            tbody.appendChild(tr);
        });
    }

    async function _subirYValidar(offcanvasEl) {
        if (_busy) return;
        const fileInput = offcanvasEl.querySelector('#import-gast-file');
        const file = fileInput?.files?.[0];
        if (!file) {
            _mostrarError(offcanvasEl, 'Seleccione un archivo primero.');
            return;
        }

        _busy = true;
        _ocultarError(offcanvasEl);
        const btn = offcanvasEl.querySelector('#import-gast-btn-subir');
        if (btn) { btn.disabled = true; btn.textContent = 'Subiendo...'; }

        try {
            const API = window.Sintel.Gastos.API.importExport;
            const formData = new FormData();
            formData.append('file', file);

            const previewRes = await window.Sintel.Core.Http.upload('POST', API.preview, formData);
            if (!previewRes.ok) {
                _mostrarError(offcanvasEl, _mensajeError(previewRes.status, previewRes.data));
                return;
            }
            _currentBatchUuid = previewRes.data.uuid;

            const validateRes = await window.Sintel.Core.Http.post(API.validate, { batch_uuid: _currentBatchUuid });
            if (!validateRes.ok) {
                _mostrarError(offcanvasEl, _mensajeError(validateRes.status, validateRes.data));
                return;
            }
            const batch = validateRes.data;

            offcanvasEl.querySelector('#import-gast-count-valid').textContent = batch.rows_valid;
            offcanvasEl.querySelector('#import-gast-count-invalid').textContent = batch.rows_invalid;
            offcanvasEl.querySelector('#import-gast-count-dup').textContent = batch.rows_duplicate;
            offcanvasEl.querySelector('#import-gast-count-total').textContent = batch.rows_total;

            const rowsRes = await window.Sintel.Core.Http.get(API.rows(_currentBatchUuid));
            if (rowsRes.ok) {
                _renderRows(offcanvasEl, rowsRes.data.results || rowsRes.data);
            }

            _irAPaso(offcanvasEl, 2);
        } catch (err) {
            console.error(`${MOD} Error en subir/validar:`, err);
            _mostrarError(offcanvasEl, 'Error inesperado al procesar el archivo.');
        } finally {
            _busy = false;
            if (btn) { btn.disabled = false; btn.innerHTML = '<i class="bi bi-cloud-upload me-1"></i>Subir y validar'; }
        }
    }

    async function _confirmar(offcanvasEl) {
        if (_busy || !_currentBatchUuid) return;
        _busy = true;
        const btn = offcanvasEl.querySelector('#import-gast-btn-confirmar');
        if (btn) { btn.disabled = true; btn.textContent = 'Importando...'; }

        try {
            const API = window.Sintel.Gastos.API.importExport;
            const res = await window.Sintel.Core.Http.post(API.commit, { batch_uuid: _currentBatchUuid });
            if (!res.ok) {
                window.UIManager?.notifyError(_mensajeError(res.status, res.data));
                return;
            }
            const batch = res.data;
            const resultado = offcanvasEl.querySelector('#import-gast-resultado-final');
            if (resultado) {
                const estadoTexto = ESTADO_BATCH_TEXTO[batch.status] || batch.status;
                resultado.textContent = `Se crearon ${batch.rows_created} de ${batch.rows_total} documentos soporte. Resultado: ${estadoTexto}.`;
            }
            _irAPaso(offcanvasEl, 3);
            window.Sintel?.Gastos?.GastoList?.refresh?.();
        } catch (err) {
            console.error(`${MOD} Error al confirmar:`, err);
            window.UIManager?.notifyError('Error inesperado al confirmar la importación.');
        } finally {
            _busy = false;
            if (btn) { btn.disabled = false; btn.innerHTML = '<i class="bi bi-check-lg me-1"></i>Confirmar importación'; }
        }
    }

    function _wireUp(offcanvasEl) {
        const btnSubir = offcanvasEl.querySelector('#import-gast-btn-subir');
        if (btnSubir) btnSubir.addEventListener('click', () => _subirYValidar(offcanvasEl));

        const btnConfirmar = offcanvasEl.querySelector('#import-gast-btn-confirmar');
        if (btnConfirmar) btnConfirmar.addEventListener('click', () => _confirmar(offcanvasEl));

        const btnCancelar = offcanvasEl.querySelector('#import-gast-btn-cancelar');
        if (btnCancelar) btnCancelar.addEventListener('click', () => _irAPaso(offcanvasEl, 1));
    }

    function setupOffcanvasLoadListener() {
        document.body.addEventListener('htmx:afterSettle', function (evt) {
            const target = evt.detail.target;
            if (!target || target.id !== CONTAINER_ID) return;

            const offcanvasEl = target.querySelector(`#${OFFCANVAS_ID}`);
            if (!offcanvasEl || !window.bootstrap) return;

            _currentBatchUuid = null;
            _mostrarOffcanvasSeguro(offcanvasEl);
            _wireUp(offcanvasEl);
        });
    }

    document.addEventListener('DOMContentLoaded', setupOffcanvasLoadListener);

    window.Sintel.Gastos.GastoImport = {};
})();
