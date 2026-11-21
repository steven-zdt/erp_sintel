/**
 * Ventas > Notas crédito (2026-11-21).
 *   GET  /api/v1/ventas/notas-credito/?buscar=     KPIs + notas vinculadas + cargas pendientes
 *   POST /api/v1/ventas/notas-credito/cargar/      multipart `archivos` (XML o ZIP)
 *   POST /api/v1/ventas/notas-credito/sincronizar/ reintenta las pendientes de factura
 * Texto del servidor: siempre textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/ventas/notas-credito/';
  const ESTADOS = {
    VINCULADA: ['Vinculada', 'text-bg-success'],
    PENDIENTE_FACTURA: ['Pendiente de factura', 'text-bg-warning'],
    CONFLICTO: ['Conflicto', 'text-bg-danger'],
    NO_ES_NOTA: ['No es nota crédito', 'text-bg-secondary'],
    AJENA: ['No es de la empresa', 'text-bg-secondary'],
    ERROR: ['No se pudo leer', 'text-bg-danger'],
  };
  const ERROR_CARGA = 'No se pudieron cargar las notas crédito.';
  let datos = { kpis: {}, filas: [] };
  let filtro = '';
  let temporizador = null;

  const el = (tag, clase, texto) => {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto !== undefined && texto !== null) n.textContent = texto;
    return n;
  };
  const q = (raiz, rol) => raiz.querySelector('[data-vta-nc-' + rol + ']');
  const cop = (v) => '$ ' + new Intl.NumberFormat('es-CO', { maximumFractionDigits: 0 }).format(Number(v || 0));
  const fecha = (iso) => (iso ? String(iso).slice(0, 10).split('-').reverse().join('/') : '—');

  function estado(raiz, tipo, texto) {
    const e = q(raiz, 'estado');
    if (!tipo) { e.className = 'alert d-none mb-2'; e.textContent = ''; return; }
    e.className = 'alert alert-' + tipo + ' py-2 small mb-2';
    e.textContent = texto;
  }

  function kpi(clase, icono, etiqueta, valor, sub) {
    const k = el('div', 'erp-kpi ' + clase);
    k.setAttribute('role', 'group');
    k.setAttribute('aria-label', etiqueta);
    const ic = el('span', 'erp-kpi__icon');
    ic.appendChild(el('i', 'bi ' + icono));
    k.appendChild(ic);
    const cuerpo = el('div', 'erp-kpi__body');
    cuerpo.appendChild(el('div', 'erp-kpi__label', etiqueta));
    cuerpo.appendChild(el('div', 'erp-kpi__value erp-num', valor));
    if (sub) cuerpo.appendChild(el('div', 'erp-kpi__sub erp-num', sub));
    k.appendChild(cuerpo);
    return k;
  }

  function pintarKpis(raiz) {
    const k = datos.kpis || {};
    const caja = q(raiz, 'kpis');
    caja.replaceChildren(
      kpi('erp-kpi--info', 'bi-arrow-counterclockwise', 'Notas crédito', String(k.notas || 0), cop(k.valor_total) + ' en total'),
      kpi('erp-kpi--danger', 'bi-x-octagon', 'Facturas anuladas por completo', String(k.facturas_anuladas || 0), 'la nota cubre todo el valor'),
      kpi('erp-kpi--pending', 'bi-hourglass-split', 'Pendientes de factura', String(k.pendientes_factura || 0), cop(k.valor_pendiente) + ' sin vincular'),
      kpi(k.con_problema ? 'erp-kpi--danger' : 'erp-kpi--ok', 'bi-exclamation-triangle', 'Con problema', String(k.con_problema || 0), 'conflicto, ajena o ilegible'),
    );
    const badge = d.getElementById('vta-nc-badge');
    if (badge) {
      badge.textContent = String(k.notas || 0);
      badge.classList.toggle('d-none', !k.notas);
    }
  }

  function pintarFilas(raiz) {
    const tb = q(raiz, 'filas');
    tb.replaceChildren();
    const filas = (datos.filas || []).filter((f) => {
      if (filtro === 'VINCULADA') return f.estado === 'VINCULADA';
      if (filtro === 'PENDIENTE') return f.estado !== 'VINCULADA';
      return true;
    });
    if (!filas.length) {
      const tr = el('tr');
      const td = el('td', 'text-muted small', 'No hay notas crédito para mostrar en este periodo.');
      td.colSpan = 6;
      tr.appendChild(td);
      tb.appendChild(tr);
      return;
    }
    filas.forEach((f) => {
      const tr = el('tr');
      const c1 = el('td');
      c1.appendChild(el('div', 'fw-semibold', f.numero));
      if (f.motivo) c1.appendChild(el('div', 'small text-muted text-truncate', f.motivo)).style.maxWidth = '18rem';
      tr.appendChild(c1);
      tr.appendChild(el('td', 'erp-num', fecha(f.fecha)));
      const c3 = el('td');
      c3.appendChild(el('div', null, f.cliente || '—'));
      if (f.cliente_nit) c3.appendChild(el('div', 'small text-muted', 'NIT ' + f.cliente_nit));
      tr.appendChild(c3);
      tr.appendChild(el('td', 'text-end erp-num', cop(f.total)));
      const c5 = el('td');
      if (f.factura) {
        c5.appendChild(el('div', 'fw-semibold', f.factura.numero || (f.factura.cufe ? 'CUFE ' + f.factura.cufe.slice(0, 12) + '…' : '—')));
        if (f.factura.total) {
          const det = fecha(f.factura.fecha) + ' · ' + cop(f.factura.total) + (f.factura.estado === 'ANULADA' ? ' · anulada' : '');
          c5.appendChild(el('div', 'small text-muted erp-num', det));
        }
        if (f.venta) c5.appendChild(el('div', 'small text-muted', 'Venta ' + (f.venta.estado || '').toLowerCase().replace('_', ' ')));
      } else {
        c5.appendChild(el('span', 'text-muted', '—'));
      }
      tr.appendChild(c5);
      const c6 = el('td');
      const [txt, clase] = ESTADOS[f.estado] || [f.estado, 'text-bg-light'];
      c6.appendChild(el('span', 'badge ' + clase, txt));
      if (f.mensaje && f.estado !== 'VINCULADA') c6.appendChild(el('div', 'small text-muted mt-1', f.mensaje));
      tr.appendChild(c6);
      tb.appendChild(tr);
    });
  }

  function cargar(raiz) {
    const buscar = (q(raiz, 'buscar').value || '').trim();
    const url = API + (buscar ? '?buscar=' + encodeURIComponent(buscar) : '');
    w.Sintel.Core.Http.get(url).then((r) => {
      if (!r.ok) { estado(raiz, 'danger', ERROR_CARGA); return; }
      if (q(raiz, 'estado').textContent === ERROR_CARGA) estado(raiz, null);
      datos = r.data || { kpis: {}, filas: [] };
      pintarKpis(raiz);
      pintarFilas(raiz);
    });
  }

  function subir(raiz, archivos) {
    const fd = new FormData();
    Array.from(archivos).forEach((a) => fd.append('archivos', a, a.name));
    estado(raiz, 'info', 'Leyendo ' + archivos.length + (archivos.length === 1 ? ' archivo…' : ' archivos…'));
    w.Sintel.Core.Http.upload('POST', API + 'cargar/', fd).then((r) => {
      if (!r.ok) {
        const dato = (r && r.data) || {};
        estado(raiz, 'danger', 'No se cargó: ' + (dato.detail || (dato.archivos || []).join(' ') || JSON.stringify(dato).slice(0, 250)));
        return;
      }
      const res = (r.data && r.data.resumen) || {};
      const partes = Object.keys(res).map((k) => res[k] + ' ' + ((ESTADOS[k] || [k])[0]).toLowerCase());
      const hayProblema = Object.keys(res).some((k) => k !== 'VINCULADA');
      estado(raiz, hayProblema ? 'warning' : 'success', 'Resultado: ' + (partes.join(', ') || 'sin cambios') + '.');
      cargar(raiz);
    });
  }

  function sincronizar(raiz) {
    estado(raiz, 'info', 'Buscando la factura de las notas pendientes…');
    w.Sintel.Core.Http.post(API + 'sincronizar/', {}).then((r) => {
      if (!r.ok) { estado(raiz, 'danger', 'No se pudo sincronizar.'); return; }
      const x = r.data || {};
      estado(raiz, x.vinculadas ? 'success' : 'secondary',
        'Revisadas ' + (x.revisadas || 0) + ', vinculadas ahora ' + (x.vinculadas || 0) + '.');
      cargar(raiz);
    });
  }

  function iniciar() {
    const raiz = d.querySelector('[data-vta-nc]');
    if (!raiz || raiz.dataset.iniciado) return;
    raiz.dataset.iniciado = '1';
    const tab = d.getElementById('vta-tab-notas');
    if (tab) tab.addEventListener('shown.bs.tab', () => cargar(raiz));
    q(raiz, 'refrescar').addEventListener('click', () => cargar(raiz));
    const sinc = q(raiz, 'sincronizar');
    if (sinc) sinc.addEventListener('click', () => sincronizar(raiz));
    const input = q(raiz, 'archivos');
    if (input) input.addEventListener('change', () => { if (input.files.length) subir(raiz, input.files); input.value = ''; });
    q(raiz, 'buscar').addEventListener('input', () => {
      clearTimeout(temporizador);
      temporizador = setTimeout(() => cargar(raiz), 350);
    });
    raiz.querySelectorAll('[data-vta-nc-filtro]').forEach((b) => b.addEventListener('click', () => {
      raiz.querySelectorAll('[data-vta-nc-filtro]').forEach((x) => x.classList.remove('active'));
      b.classList.add('active');
      filtro = b.dataset.vtaNcFiltro;
      pintarFilas(raiz);
    }));
    cargar(raiz); // el contador de la pestaña se ve sin abrirla
  }

  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar); else iniciar();
  d.addEventListener('htmx:afterSwap', iniciar);
})(window, document);
