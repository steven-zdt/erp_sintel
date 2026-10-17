/**
 * Feature: Importar Listado DIAN (CSV/XLS/XLSX) v1.0
 * PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN_CSV_XLS_XLSX_LOOP.md, LOOP 13.
 *
 * Flujo propio e independiente del XML UBL: seleccionar archivo ->
 * previsualizar (preview, SIN crear Facturas) -> validar (matching +
 * duplicados, SIN crear Facturas) -> confirmar (commit, UNICO paso que
 * puede crear Facturas "pendientes de completar"). No se mezcla
 * visualmente con el offcanvas de "Importar XML / PDF" -- offcanvas,
 * botón de toolbar y este archivo son todos propios.
 *
 * Lotes grandes (> FACTURA_IMPORT_LIST_ASYNC_THRESHOLD filas) responden
 * 202 desde validate/commit -- este modulo hace polling de
 * importListDetail() hasta que el batch deja de estar en VALIDATING/
 * PROCESSING.
 */
(function (w, d) {
  'use strict';

  const MOD = '[listado-dian]';
  const POLL_INTERVAL_MS = 3000;
  const POLL_MAX_ATTEMPTS = 200; // ~10 min tope

  const ESTADO_BADGE = {
    PREVIEW: 'bg-secondary',
    VALIDATING: 'bg-info',
    READY: 'bg-primary',
    PROCESSING: 'bg-info',
    COMPLETED: 'bg-success',
    PARTIAL: 'bg-warning text-dark',
    FAILED: 'bg-danger',
    CANCELED: 'bg-dark',
  };

  let state = {
    batchUuid: null,
    pollTimer: null,
  };

  function escapeHtml(str) {
    const div = d.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function el(id) {
    return d.getElementById(id);
  }

  function showFeedback(message, type) {
    const box = el('listado-dian-feedback');
    if (!box) return;
    box.className = `alert alert-${type || 'danger'} mb-3`;
    box.textContent = message;
    box.classList.remove('d-none');
  }

  function clearFeedback() {
    const box = el('listado-dian-feedback');
    if (!box) return;
    box.classList.add('d-none');
    box.textContent = '';
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function resetFlow() {
    stopPolling();
    state.batchUuid = null;
    clearFeedback();
    el('listado-dian-input-file').value = '';
    el('listado-dian-input-sheet').value = '';
    el('listado-dian-paso-archivo').classList.remove('d-none');
    el('listado-dian-paso-resumen').classList.add('d-none');
    el('listado-dian-paso-resultado').classList.add('d-none');
    el('listado-dian-progreso').classList.add('d-none');
    setBusy(el('btn-listado-dian-previsualizar'), false, '<i class="bi bi-eye me-1"></i>Previsualizar');
  }

  function setBusy(btn, busy, restoreHtml) {
    if (!btn) return;
    if (busy) {
      btn.dataset.originalHtml = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Procesando...';
    } else {
      btn.disabled = false;
      btn.innerHTML = restoreHtml || btn.dataset.originalHtml || btn.innerHTML;
    }
  }

  function formatFecha(iso) {
    if (!iso) return '—';
    try {
      return new Date(`${iso}T00:00:00`).toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
    } catch (e) {
      return iso;
    }
  }

  function renderBatch(batch) {
    const meta = batch.metadata || {};
    el('ld-r-filename').textContent = batch.filename || '—';
    el('ld-r-format').textContent = (batch.format || '—').toUpperCase();
    el('ld-r-rows').textContent = String(batch.rows_total || 0);

    const dr = meta.date_range || {};
    el('ld-r-daterange').textContent = (dr.min || dr.max)
      ? `${formatFecha(dr.min)} — ${formatFecha(dr.max)}`
      : '—';

    el('ld-r-emisores').textContent = (meta.emitter_nits || []).join(', ') || '—';
    el('ld-r-receptores').textContent = (meta.receiver_nits || []).join(', ') || '—';

    const columnas = meta.columns || [];
    const mapping = meta.mapping || {};
    const reconocidas = columnas.filter((c) => mapping[c]);
    const noReconocidas = columnas.filter((c) => !mapping[c]);
    el('ld-r-columnas-ok').textContent = reconocidas.length ? reconocidas.join(', ') : '—';
    el('ld-r-columnas-faltan').textContent = noReconocidas.length ? noReconocidas.join(', ') : 'Ninguna';

    const badge = el('ld-r-status');
    badge.textContent = batch.status;
    badge.className = `badge ${ESTADO_BADGE[batch.status] || 'bg-secondary'}`;

    el('ld-c-matched').textContent = String(batch.rows_matched || 0);
    el('ld-c-duplicate').textContent = String(batch.rows_duplicate || 0);
    el('ld-c-invalid').textContent = String(batch.rows_invalid || 0);
    const pending = Math.max(0, (batch.rows_total || 0) - (batch.rows_matched || 0) - (batch.rows_duplicate || 0) - (batch.rows_invalid || 0) - (batch.rows_created || 0));
    el('ld-c-pending').textContent = String(pending);

    const btnValidar = el('btn-listado-dian-validar');
    const btnConfirmar = el('btn-listado-dian-confirmar');
    const progreso = el('listado-dian-progreso');

    btnValidar.classList.toggle('d-none', batch.status !== 'PREVIEW');
    btnConfirmar.classList.toggle('d-none', batch.status !== 'READY');
    progreso.classList.toggle('d-none', !['VALIDATING', 'PROCESSING'].includes(batch.status));

    el('listado-dian-paso-archivo').classList.add('d-none');
    el('listado-dian-paso-resumen').classList.remove('d-none');

    if (batch.status === 'COMPLETED' || batch.status === 'PARTIAL') {
      mostrarResultadoFinal(batch);
    }
  }

  function mostrarResultadoFinal(batch) {
    const msg = el('listado-dian-resultado-mensaje');
    const tipo = batch.status === 'PARTIAL' ? 'alert-warning' : 'alert-success';
    msg.className = `alert ${tipo} small`;
    msg.innerHTML = `
      <strong>${batch.status === 'PARTIAL' ? 'Importación parcial.' : 'Importación completada.'}</strong><br>
      Facturas pendientes creadas: <strong>${batch.rows_created || 0}</strong> ·
      Coincidencias: <strong>${batch.rows_matched || 0}</strong> ·
      Duplicadas: <strong>${batch.rows_duplicate || 0}</strong> ·
      Con error: <strong>${batch.rows_invalid || 0}</strong>
    `;
    el('listado-dian-paso-resumen').classList.add('d-none');
    el('listado-dian-paso-resultado').classList.remove('d-none');

    if ((batch.rows_created || 0) > 0) {
      d.dispatchEvent(new Event('facturaGuardada'));
    }
  }

  async function pollBatch(expectedTerminalStates, attempt) {
    attempt = attempt || 0;
    if (attempt > POLL_MAX_ATTEMPTS) {
      showFeedback('El procesamiento en segundo plano está tardando más de lo esperado. Vuelva a abrir este panel más tarde para ver el resultado.', 'warning');
      return;
    }
    const res = await w.facturasAPI.importListDetail(state.batchUuid);
    if (!res.ok) {
      showFeedback(`Error al consultar el progreso: ${res.data?.detail || res.data?.message || res.status}`, 'danger');
      return;
    }
    renderBatch(res.data);
    if (expectedTerminalStates.includes(res.data.status)) {
      return;
    }
    state.pollTimer = setTimeout(() => pollBatch(expectedTerminalStates, attempt + 1), POLL_INTERVAL_MS);
  }

  async function onPrevisualizar() {
    clearFeedback();
    const fileInput = el('listado-dian-input-file');
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      showFeedback('Seleccione un archivo CSV, XLS o XLSX.', 'warning');
      return;
    }
    const sheetName = el('listado-dian-input-sheet').value.trim() || undefined;
    const btn = el('btn-listado-dian-previsualizar');
    setBusy(btn, true);

    try {
      const res = await w.facturasAPI.importListPreview(file, sheetName);
      if (!res.ok) {
        showFeedback(res.data?.message || res.data?.detail || `Error al previsualizar (HTTP ${res.status})`, 'danger');
        return;
      }
      state.batchUuid = res.data.uuid;
      if (res.data.reused) {
        showFeedback('Este archivo ya había sido subido antes (mismo contenido) -- se muestra el lote existente.', 'info');
      }
      renderBatch(res.data);
    } catch (err) {
      console.error(`${MOD} Error en previsualizar:`, err);
      showFeedback('Error inesperado al previsualizar el archivo.', 'danger');
    } finally {
      setBusy(btn, false, '<i class="bi bi-eye me-1"></i>Previsualizar');
    }
  }

  async function onValidar() {
    clearFeedback();
    const btn = el('btn-listado-dian-validar');
    setBusy(btn, true);
    try {
      const res = await w.facturasAPI.importListValidate(state.batchUuid);
      if (!res.ok && res.status !== 202) {
        showFeedback(res.data?.message || res.data?.detail || `Error al validar (HTTP ${res.status})`, 'danger');
        return;
      }
      if (res.status === 202) {
        el('listado-dian-progreso').classList.remove('d-none');
        await pollBatch(['READY', 'FAILED', 'CANCELED']);
      } else {
        renderBatch(res.data);
      }
    } catch (err) {
      console.error(`${MOD} Error en validar:`, err);
      showFeedback('Error inesperado al validar el lote.', 'danger');
    } finally {
      setBusy(btn, false, '<i class="bi bi-check2-square me-1"></i>Validar (buscar coincidencias)');
    }
  }

  async function onConfirmar() {
    clearFeedback();
    const btn = el('btn-listado-dian-confirmar');
    setBusy(btn, true);
    try {
      const res = await w.facturasAPI.importListCommit(state.batchUuid);
      if (!res.ok && res.status !== 202) {
        showFeedback(res.data?.message || res.data?.detail || `Error al confirmar (HTTP ${res.status})`, 'danger');
        return;
      }
      if (res.status === 202) {
        el('listado-dian-progreso').classList.remove('d-none');
        await pollBatch(['COMPLETED', 'PARTIAL', 'FAILED', 'CANCELED']);
      } else {
        renderBatch(res.data);
      }
    } catch (err) {
      console.error(`${MOD} Error en confirmar:`, err);
      showFeedback('Error inesperado al confirmar la importación.', 'danger');
    } finally {
      setBusy(btn, false, '<i class="bi bi-cloud-check me-1"></i>Confirmar importación');
    }
  }

  function abrirOffcanvas() {
    const offcanvasEl = el('offcanvas-importar-listado-dian');
    if (!offcanvasEl) {
      console.warn(`${MOD} Offcanvas no encontrado en el DOM`);
      return;
    }
    resetFlow();
    if (w.Sintel && w.Sintel.Core && typeof w.Sintel.Core.mostrarOffcanvasSeguro === 'function') {
      w.Sintel.Core.mostrarOffcanvasSeguro(offcanvasEl);
    } else {
      console.error(`${MOD} Sintel.Core.mostrarOffcanvasSeguro no está disponible`);
    }
  }

  function init() {
    const toolbar = el('toolbar-facturas');
    if (toolbar) {
      toolbar.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-action="importar-listado-dian"], #btn-importar-listado-dian');
        if (!btn) return;
        e.preventDefault();
        e.stopPropagation();
        abrirOffcanvas();
      });
    }

    const offcanvasEl = el('offcanvas-importar-listado-dian');
    if (!offcanvasEl) {
      console.warn(`${MOD} No se encontró #offcanvas-importar-listado-dian -- feature inactivo en esta vista`);
      return;
    }

    if (!w.facturasAPI || typeof w.facturasAPI.importListPreview !== 'function') {
      console.error(`${MOD} facturasAPI.importListPreview no está disponible -- revisar orden de carga de scripts`);
      return;
    }

    el('btn-listado-dian-previsualizar').addEventListener('click', onPrevisualizar);
    el('btn-listado-dian-validar').addEventListener('click', onValidar);
    el('btn-listado-dian-confirmar').addEventListener('click', onConfirmar);
    el('btn-listado-dian-reiniciar').addEventListener('click', resetFlow);
    el('btn-listado-dian-finalizar').addEventListener('click', resetFlow);

    offcanvasEl.addEventListener('hidden.bs.offcanvas', stopPolling);

    console.log(`${MOD} Feature inicializado`);
  }

  d.addEventListener('DOMContentLoaded', init);
})(window, document);
