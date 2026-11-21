/**
 * Feature: pestaña "Estado de cuenta DIAN" del módulo DIAN (2026-11-21).
 *
 * Copia de MUISCA «Consulta Obligación Financiera»: deudas vencidas, excedentes y saldos a favor.
 *   GET  /api/v1/empresas/obligaciones-muisca/estado-cuenta/
 *   POST /api/v1/empresas/obligaciones-muisca/sincronizar/   (ADMIN, archivo JSON de la lectura)
 * Texto del servidor: siempre textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/empresas/obligaciones-muisca/';
  const ESTADOS = [
    ['DEUDA_VENCIDA', 'Deuda vencida', 'erp-dian__chip--alerta'],
    ['SALDO_A_FAVOR', 'Saldo a favor', 'erp-dian__chip--ok'],
    ['CON_EXCEDENTE', 'Con excedente', 'erp-dian__chip--ok'],
    ['AL_DIA', 'Al día', ''],
  ];

  const el = (tag, clase, texto) => {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto !== undefined && texto !== null) n.textContent = texto;
    return n;
  };
  const q = (raiz, rol) => raiz.querySelector('[data-dian-ec-' + rol + ']');
  const cop = (v) => new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }).format(Number(v || 0));

  function estado(raiz, tipo, texto) {
    const e = q(raiz, 'estado');
    if (!tipo) { e.className = 'erp-dian__estado d-none'; e.textContent = ''; return; }
    e.className = 'erp-dian__estado erp-dian__estado--' + tipo;
    e.textContent = texto;
  }

  function pintar(raiz, data) {
    const consulta = q(raiz, 'consulta');
    consulta.textContent = data.consultado_en
      ? 'Consultado en MUISCA el ' + new Date(data.consultado_en).toLocaleString('es-CO') + ' · ' + (data.fuente || '')
      : 'Aún no se ha cargado ninguna lectura de MUISCA.';

    const totales = q(raiz, 'totales');
    totales.replaceChildren();
    ESTADOS.forEach(([cod, nombre, chip]) => {
      const t = (data.totales || {})[cod] || { cantidad: 0, valor: 0 };
      const col = el('div', 'col-6 col-md-3');
      const caja = el('div', 'erp-dian__item');
      const cab = el('div', 'erp-dian__item-cab');
      cab.appendChild(el('span', 'erp-dian__chip ' + chip, nombre));
      cab.appendChild(el('span', 'erp-dian__per', t.cantidad + (t.cantidad === 1 ? ' obligación' : ' obligaciones')));
      caja.appendChild(cab);
      caja.appendChild(el('div', 'erp-dian__form text-tabular', cop(t.valor)));
      col.appendChild(caja);
      totales.appendChild(col);
    });

    const avisos = q(raiz, 'avisos');
    avisos.replaceChildren();
    (data.avisos || []).forEach((a) => {
      const n = el('div', 'erp-dian__nota' + (a.tipo === 'deuda' ? ' erp-dian__nota--aviso' : ''));
      n.appendChild(el('div', 'fw-semibold mb-1', a.titulo));
      n.appendChild(el('div', null, a.detalle));
      avisos.appendChild(n);
    });

    const det = q(raiz, 'detalle');
    det.replaceChildren();
    ESTADOS.forEach(([cod, nombre]) => {
      const filas = (data.estados || {})[cod] || [];
      if (!filas.length) return;
      det.appendChild(el('div', 'erp-dian__sub mt-3', nombre + ' (' + filas.length + ')'));
      const envoltura = el('div', 'table-responsive');
      const t = el('table', 'table table-sm align-middle erp-dian__tabla');
      const th = el('thead');
      const trh = el('tr');
      ['Impuesto', 'Año', 'Periodo', 'Obligación', 'Valor'].forEach((h, i) => trh.appendChild(el('th', i === 4 ? 'text-end' : null, h)));
      th.appendChild(trh);
      t.appendChild(th);
      const tb = el('tbody');
      filas.forEach((f) => {
        const tr = el('tr');
        tr.appendChild(el('td', null, f.impuesto));
        tr.appendChild(el('td', 'text-tabular', String(f.anio)));
        tr.appendChild(el('td', 'text-tabular', String(f.periodo)));
        tr.appendChild(el('td', 'text-tabular', f.obligacion));
        tr.appendChild(el('td', 'text-end text-tabular', cop(f.valor)));
        tb.appendChild(tr);
      });
      t.appendChild(tb);
      envoltura.appendChild(t);
      det.appendChild(envoltura);
    });
  }

  function cargar(raiz) {
    estado(raiz, 'progreso', 'Cargando el estado de cuenta…');
    w.Sintel.Core.Http.get(API + 'estado-cuenta/').then((r) => {
      if (!r.ok) { estado(raiz, 'error', 'No se pudo cargar el estado de cuenta DIAN.'); return; }
      estado(raiz, null);
      pintar(raiz, r.data || {});
    });
  }

  function subir(raiz, archivo) {
    const lector = new FileReader();
    lector.onload = () => {
      let cuerpo;
      try { cuerpo = JSON.parse(lector.result); } catch (e) { estado(raiz, 'error', 'El archivo no es un JSON válido.'); return; }
      estado(raiz, 'progreso', 'Cargando la lectura de MUISCA…');
      w.Sintel.Core.Http.post(API + 'sincronizar/', cuerpo).then((r) => {
        if (!r.ok) {
          const dato = (r && r.data) || {};
          estado(raiz, 'error', 'No se cargó: ' + (dato.detail || JSON.stringify(dato).slice(0, 300)));
          return;
        }
        estado(raiz, 'ok', 'Lectura cargada.');
        cargar(raiz);
      });
    };
    lector.readAsText(archivo);
  }

  function iniciar() {
    const raiz = d.querySelector('[data-dian-ec]');
    if (!raiz || raiz.dataset.iniciado) return;
    raiz.dataset.iniciado = '1';
    const pestana = d.getElementById('dian-estadocuenta-tab');
    if (pestana) pestana.addEventListener('shown.bs.tab', () => cargar(raiz));
    const archivo = q(raiz, 'archivo');
    if (archivo) archivo.addEventListener('change', () => { if (archivo.files[0]) subir(raiz, archivo.files[0]); archivo.value = ''; });
  }

  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar); else iniciar();
  d.addEventListener('htmx:afterSwap', iniciar);
})(window, document);
