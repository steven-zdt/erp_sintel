/**
 * Feature: emparejar los abonos del extracto con los pagos de clientes (cliente, factura, soporte del correo).
 * API: POST /api/v1/bancos/transacciones/emparejar/ con modo=simular (solo propone) o modo=aplicar.
 * Todo texto del servidor se escribe con textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/bancos/transacciones/emparejar/';
  const el = (id) => d.getElementById(id);
  const http = () => w.Sintel && w.Sintel.Core && w.Sintel.Core.Http;
  const cop = (v) => Number(v).toLocaleString('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 });
  const fecha = (v) => (v ? new Date(v + 'T00:00:00').toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '');
  const ETIQUETA = {
    EXACTA: ['bg-success', 'Exacta'],
    PROBABLE: ['bg-warning text-dark', 'Probable'],
    REVISAR: ['bg-info text-dark', 'Revisar'],
    SIN_CLIENTE: ['bg-secondary', 'Sin cliente'],
  };

  function celda(tr, texto, clase) {
    const td = d.createElement('td');
    if (clase) td.className = clase;
    td.textContent = texto == null ? '' : texto;
    tr.appendChild(td);
    return td;
  }

  function aviso(tipo, mensaje) {
    if (w.notyf && w.notyf[tipo]) w.notyf[tipo](mensaje);
  }

  function filtros(modo) {
    const cuerpo = { modo, confianza_minima: el('emp-minima').value };
    if (el('emp-desde').value) cuerpo.desde = el('emp-desde').value;
    if (el('emp-hasta').value) cuerpo.hasta = el('emp-hasta').value;
    return cuerpo;
  }

  function pintar(propuestas) {
    const cuerpo = el('emp-cuerpo');
    cuerpo.replaceChildren();
    el('emp-vacio').classList.toggle('d-none', propuestas.length > 0);
    propuestas.forEach((p) => {
      const tr = d.createElement('tr');
      celda(tr, fecha(p.fecha));
      celda(tr, cop(p.valor), 'text-end');
      celda(tr, p.descripcion);
      const tdConf = d.createElement('td');
      const badge = d.createElement('span');
      const [clase, texto] = ETIQUETA[p.confianza] || ['bg-secondary', p.confianza];
      badge.className = 'badge ' + clase;
      badge.textContent = texto;
      tdConf.appendChild(badge);
      tr.appendChild(tdConf);
      celda(tr, p.cliente ? p.cliente.nombre + ' (' + p.cliente.documento + ')' : '');
      celda(tr, p.asignaciones.map((a) => a.numero + ' ' + cop(a.monto)).join(', '));
      celda(tr, p.razones.join(' · ')).className = 'small text-muted';
      cuerpo.appendChild(tr);
    });
  }

  async function ejecutar(modo) {
    const botones = [el('emp-simular'), el('emp-aplicar')];
    botones.forEach((b) => (b.disabled = true));
    el('emp-estado').textContent = modo === 'aplicar' ? 'Aplicando…' : 'Buscando coincidencias…';
    try {
      const r = await http().request('POST', API, filtros(modo));
      if (!r.ok) return aviso('error', 'No se pudo emparejar los movimientos.');
      pintar(r.data.propuestas || []);
      const res = r.data.resumen || {};
      let texto = Object.keys(res).map((k) => (ETIQUETA[k] ? ETIQUETA[k][1] : k) + ': ' + res[k]).join(' · ');
      if (r.data.resultado) {
        texto += ' — aplicados: ' + r.data.resultado.aplicadas.length + ', con error: ' + r.data.resultado.errores.length;
        aviso('success', r.data.resultado.aplicadas.length + ' movimientos asignados a sus clientes.');
      }
      el('emp-estado').textContent = texto || 'No hay abonos pendientes de emparejar.';
    } finally {
      botones.forEach((b) => (b.disabled = false));
    }
  }

  async function aplicar() {
    const minima = el('emp-minima').options[el('emp-minima').selectedIndex].text;
    const ok = w.UIManager && w.UIManager.confirm
      ? await w.UIManager.confirm('Se asignarán a sus clientes y facturas los abonos con coincidencia «' + minima + '» o mejor. Los demás quedan para revisión. ¿Continuar?')
      : true;
    if (ok) ejecutar('aplicar');
  }

  function init() {
    const b = el('emp-simular');
    if (!b || b.dataset.listo) return;
    b.dataset.listo = '1';
    b.addEventListener('click', () => ejecutar('simular'));
    el('emp-aplicar').addEventListener('click', aplicar);
  }

  d.addEventListener('DOMContentLoaded', init);
  d.addEventListener('htmx:afterSwap', init);
  init();
})(window, document);
