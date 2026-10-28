/**
 * vincular_facturas.js - Asocia por valor las facturas de venta a sus cotizaciones.
 * Simula primero (nada se escribe), muestra que factura iria con que cotizacion y, al confirmar,
 * asocia las que alcanzan la coincidencia elegida; cada cotizacion asociada queda APROBADA.
 */
(function (w, d) {
  'use strict';

  var API = '/api/v1/cotizaciones/vincular-facturas/';
  var NIVELES = {
    EXACTA: { clase: 'erp-badge--ok', texto: 'Exacta' },
    PROBABLE: { clase: 'erp-badge--info', texto: 'Probable' },
    REVISAR: { clase: 'erp-badge--pending', texto: 'Revisar' },
    SIN_COTIZACION: { clase: '', texto: 'Sin cotización' }
  };

  function csrf() {
    return w.Sintel?.CSRFToken || d.querySelector('[name=csrfmiddlewaretoken]')?.value ||
      d.querySelector('meta[name="csrf-token"]')?.content || '';
  }

  function cop(v) {
    return '$ ' + Math.round(parseFloat(v) || 0).toLocaleString('es-CO');
  }

  async function llamar(cuerpo) {
    var r = await fetch(API, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
      body: JSON.stringify(cuerpo)
    });
    var data = await r.json().catch(function () { return {}; });
    if (!r.ok) throw new Error(data.error || data.detail || data.message || 'No se pudo completar la acción.');
    return data;
  }

  function celda(tr, texto, clase) {
    var td = d.createElement('td');
    if (clase) td.className = clase;
    td.textContent = texto;
    tr.appendChild(td);
    return td;
  }

  function pintar(modal, data) {
    var cuerpo = modal.querySelector('#vincular-facturas-cuerpo');
    cuerpo.textContent = '';
    data.propuestas.forEach(function (p) {
      var tr = d.createElement('tr');
      celda(tr, p.factura.numero);
      celda(tr, p.factura.cliente || '—');
      celda(tr, cop(p.factura.total), 'text-end');
      celda(tr, p.cotizacion ? p.cotizacion.numero : '—');
      var td = d.createElement('td');
      var n = NIVELES[p.nivel] || NIVELES.SIN_COTIZACION;
      var b = d.createElement('span');
      b.className = 'erp-badge ' + n.clase;
      b.textContent = n.texto;
      td.appendChild(b);
      tr.appendChild(td);
      celda(tr, p.motivos.join('; '), 'small text-muted');
      cuerpo.appendChild(tr);
    });
    var por = data.por_nivel || {};
    var asociables = (por.EXACTA || 0) + (modal.querySelector('#vincular-facturas-minima').value === 'PROBABLE' ? (por.PROBABLE || 0) : 0);
    modal.querySelector('#vincular-facturas-resumen').textContent =
      data.facturas_revisadas + ' facturas de venta sin cotización: ' +
      (por.EXACTA || 0) + ' exactas, ' + (por.PROBABLE || 0) + ' probables, ' +
      (por.REVISAR || 0) + ' para revisar y ' + (por.SIN_COTIZACION || 0) + ' sin cotización parecida.';
    var btn = modal.querySelector('#vincular-facturas-aplicar');
    btn.disabled = asociables === 0;
    btn.textContent = asociables ? 'Asociar ' + asociables + ' y aprobar sus cotizaciones' : 'Nada que asociar';
  }

  async function simular(modal) {
    modal.querySelector('#vincular-facturas-resumen').textContent = 'Buscando coincidencias…';
    try {
      pintar(modal, await llamar({ modo: 'simular', confianza_minima: modal.querySelector('#vincular-facturas-minima').value }));
    } catch (err) {
      modal.querySelector('#vincular-facturas-resumen').textContent = err.message;
    }
  }

  async function abrir() {
    var modal = d.getElementById('modal-vincular-facturas');
    if (!modal) return;
    bootstrap.Modal.getOrCreateInstance(modal).show();
    await simular(modal);
  }

  function bind() {
    if (d.body.dataset.vincularFacturasBound) return;
    d.body.dataset.vincularFacturasBound = 'true';
    d.addEventListener('click', async function (e) {
      if (e.target.closest('#btn-vincular-facturas')) {
        e.preventDefault();
        abrir();
        return;
      }
      var aplicar = e.target.closest('#vincular-facturas-aplicar');
      if (aplicar && !aplicar.disabled) {
        var modal = d.getElementById('modal-vincular-facturas');
        aplicar.disabled = true;
        try {
          var r = await llamar({ modo: 'aplicar', confianza_minima: modal.querySelector('#vincular-facturas-minima').value });
          bootstrap.Modal.getOrCreateInstance(modal).hide();
          var aviso = r.errores.length
            ? 'Se asociaron ' + r.vinculadas + '; ' + r.errores.length + ' no se pudieron asociar.'
            : 'Listo: ' + r.vinculadas + ' facturas asociadas a su cotización.';
          (r.errores.length ? w.UIManager?.notifyError : w.UIManager?.notifySuccess)?.call(w.UIManager, aviso);
          w.Sintel?.Cotizaciones?.table?.refresh?.();
          d.body.dispatchEvent(new CustomEvent('cotizacion-updated'));
        } catch (err) {
          aplicar.disabled = false;
          w.UIManager?.notifyError?.(err.message);
        }
      }
    });
    d.addEventListener('change', function (e) {
      if (e.target.id === 'vincular-facturas-minima') simular(d.getElementById('modal-vincular-facturas'));
    });
  }

  bind();
})(window, document);
