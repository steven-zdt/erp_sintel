/**
 * Aprobacion masiva de asientos por mes (solo ADMIN): revisa lo que se aprobaria y, tras confirmar,
 * aprueba. Usa POST /asientos-contables/aprobar-mes/ (sin "confirmar" solo informa).
 */
(function (w, d) {
  'use strict';
  const URL = '/api/v1/contabilidad/asientos-contables/aprobar-mes/';
  const $ = (id) => d.getElementById(id);

  function esc(valor) {
    const el = d.createElement('div');
    el.textContent = valor == null ? '' : String(valor);
    return el.innerHTML;
  }

  function cop(valor) {
    return new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 2 }).format(Number(valor));
  }

  function aviso(clase, icono, html) {
    $('ctb-am-resultado').innerHTML = '<div class="alert alert-' + clase + ' py-2 mb-0"><i class="bi ' + icono + ' me-1"></i>' + html + '</div>';
  }

  function motivo(f) {
    // El motivo llega como texto de un ValidationError de DRF; se muestra tal cual, escapado.
    return '<li><strong>' + esc(f.numero) + '</strong>: ' + esc(f.motivo) + '</li>';
  }

  async function llamar(confirmar) {
    const mes = $('ctb-am-mes').value;
    if (!mes) {
      aviso('warning', 'bi-calendar-event', 'Elige el mes que quieres revisar.');
      return null;
    }
    const res = await w.Sintel.Core.Http.request('POST', URL, { periodo: mes, confirmar: confirmar });
    if (!res.ok) {
      const msg = (res.data && (res.data.message || res.data.detail || JSON.stringify(res.data))) || 'No se pudo completar la operación.';
      aviso('danger', 'bi-exclamation-triangle', esc(msg));
      return null;
    }
    return res.data;
  }

  async function revisar() {
    const boton = $('ctb-am-aprobar');
    boton.disabled = true;
    const r = await llamar(false);
    if (!r) return;
    if (r.periodo_cerrado) {
      aviso('danger', 'bi-lock', 'El período ' + esc(r.periodo) + ' está cerrado: no se pueden aprobar asientos en él.');
      return;
    }
    if (!r.borradores) {
      aviso('info', 'bi-check-circle', 'No hay asientos en borrador en ' + esc(r.periodo) + '.');
      return;
    }
    const buenos = r.borradores - r.no_cuadran.length;
    let html = 'En <strong>' + esc(r.periodo) + '</strong> hay <strong>' + r.borradores + '</strong> asientos en borrador por <strong>' + esc(cop(r.total)) + '</strong>.';
    if (r.no_cuadran.length) {
      const n = r.no_cuadran.length;
      html += '<div class="mt-2 text-danger">' + (n === 1 ? '1 asiento no cuadra o no tiene movimientos y no se aprobará: '
        : n + ' asientos no cuadran o no tienen movimientos y no se aprobarán: ') + esc(r.no_cuadran.join(', ')) + '</div>';
    }
    aviso(r.no_cuadran.length ? 'warning' : 'success', 'bi-info-circle', html);
    boton.textContent = 'Aprobar ' + buenos + ' asiento' + (buenos === 1 ? '' : 's');
    boton.disabled = buenos === 0;
  }

  async function aprobar() {
    const boton = $('ctb-am-aprobar');
    const revisar_btn = $('ctb-am-revisar');
    boton.disabled = true;
    revisar_btn.disabled = true;
    try {
      const r = await llamar(true);
      if (!r) return;
      let html = 'Se aprobaron <strong>' + r.aprobados + '</strong> asientos de ' + esc(r.periodo) + '.';
      if (r.fallidos.length) {
        html += '<div class="mt-2 text-danger">No se aprobaron ' + r.fallidos.length + ':</div><ul class="mb-0 small">' + r.fallidos.map(motivo).join('') + '</ul>';
      }
      aviso(r.fallidos.length ? 'warning' : 'success', 'bi-check2-all', html);
      boton.textContent = 'Aprobar asientos';
      if (w.AsientoList && typeof w.AsientoList.reload === 'function') w.AsientoList.reload();
    } finally {
      revisar_btn.disabled = false;
    }
  }

  function init() {
    if (!$('ctb-am-modal')) return;
    const hoy = new Date();
    $('ctb-am-mes').value = hoy.getFullYear() + '-' + String(hoy.getMonth() + 1).padStart(2, '0');
    $('ctb-am-revisar').addEventListener('click', revisar);
    $('ctb-am-aprobar').addEventListener('click', aprobar);
    // Cambiar de mes invalida la revision anterior: hay que revisar de nuevo antes de aprobar.
    $('ctb-am-mes').addEventListener('change', () => {
      $('ctb-am-aprobar').disabled = true;
      $('ctb-am-aprobar').textContent = 'Aprobar asientos';
      $('ctb-am-resultado').innerHTML = '';
    });
  }

  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', init, { once: true });
  else init();
})(window, document);
