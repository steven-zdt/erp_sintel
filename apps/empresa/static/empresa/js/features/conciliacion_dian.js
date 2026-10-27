/**
 * Feature: pestaña "Conciliación con la DIAN" del módulo DIAN (conector DIAN, Fase 3).
 *
 * Flujo (solo lectura sobre el ERP):
 *   1. POST /facturas/import-list/preview/ (multipart): crea el lote de staging; no crea facturas.
 *   2. POST /facturas/conciliacion-dian/ {batch_uuid, cobertura, periodo_inicio?, periodo_fin?}.
 *   3. GET  /facturas/conciliacion-dian/{uuid}/lineas/?estado=&page= para la tabla de resultado.
 * Texto del servidor: siempre textContent.
 */
(function (w, d) {
  'use strict';

  const API_PREVIEW = '/api/v1/facturas/import-list/preview/';
  const API_CON = '/api/v1/facturas/conciliacion-dian/';
  const ESTADOS = {
    CONCILIADO: { texto: 'Conciliado', chip: 'erp-dian__chip--ok' },
    POR_REVISAR: { texto: 'Por revisar', chip: 'erp-dian__chip--aviso' },
    CONFLICTO: { texto: 'Conflicto', chip: 'erp-dian__chip--alerta' },
    SIN_COBERTURA: { texto: 'Sin cobertura', chip: '' },
  };
  const REGLAS = {
    R1: 'La fuente lo trae y el ERP no',
    R2: 'El ERP lo tiene y la fuente no',
    R3: 'Identidad del documento',
    R4: 'Importes distintos',
    R6: 'Fecha o terceros distintos',
  };
  const CONTABILIDAD = {
    NO_APLICA: '—',
    SIN_ASIENTO: 'Sin asiento',
    ASIENTO_BORRADOR: 'Asiento en borrador',
    ASIENTO_APROBADO: 'Asiento aprobado',
  };
  const TAMANO_PAGINA = 50;

  const el = (tag, clase, texto) => {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto !== undefined && texto !== null) n.textContent = texto;
    return n;
  };
  const q = (raiz, rol) => raiz.querySelector('[data-dian-con-' + rol + ']');
  const cop = (v) => (v === null || v === undefined || v === '' ? '—' : new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }).format(Number(v)));
  const fecha = (iso) => (iso ? String(iso).slice(0, 10).split('-').reverse().join('/') : '—');

  function estado(raiz, tipo, texto) {
    const e = q(raiz, 'estado');
    if (!tipo) { e.className = 'erp-dian__estado d-none'; e.textContent = ''; return; }
    e.className = 'erp-dian__estado erp-dian__estado--' + tipo;
    e.textContent = texto;
  }

  function mensajeError(r) {
    const dato = (r && r.data) || {};
    if (dato.message) return Array.isArray(dato.message) ? dato.message.join(' ') : String(dato.message);
    if (dato.detail) return String(dato.detail);
    const partes = Object.values(dato).map((v) => (Array.isArray(v) ? v.join(' ') : String(v)));
    return partes.length ? partes.join(' ') : 'No se pudo completar la operación.';
  }

  function celda(fila, texto, clase) {
    const c = el('td', clase, texto);
    fila.appendChild(c);
    return c;
  }

  function chip(codigo) {
    const e = ESTADOS[codigo] || { texto: codigo, chip: '' };
    return el('span', 'erp-dian__chip text-nowrap ' + e.chip, e.texto);
  }

  function tabla(cabeceras, derecha) {
    const wrap = el('div', 'table-responsive');
    const t = el('table', 'table table-sm table-hover align-middle mb-3 erp-dian__tabla');
    const tr = el('tr');
    cabeceras.forEach((h, i) => tr.appendChild(el('th', derecha.includes(i) ? 'text-end' : '', h)));
    const thead = el('thead');
    thead.appendChild(tr);
    t.append(thead, el('tbody'));
    wrap.appendChild(t);
    return { wrap, cuerpo: t.querySelector('tbody') };
  }

  // ------------------------------------------------------------------ resultado
  function pintarResumen(raiz, c) {
    const caja = q(raiz, 'resumen');
    caja.replaceChildren();
    const por = (c.conteos && c.conteos.por_estado) || {};
    const periodo = c.periodo_inicio ? fecha(c.periodo_inicio) + ' a ' + fecha(c.periodo_fin) : 'sin periodo';
    caja.appendChild(el('div', 'erp-dian__sub', 'Resultado · ' + periodo + ' · cobertura ' + (c.cobertura === 'COMPLETA' ? 'completa' : 'parcial')));
    const chips = el('div', 'erp-dian__chips');
    const todos = el('button', 'btn btn-sm btn-outline-secondary', 'Todos (' + ((c.conteos && c.conteos.lineas) || 0) + ')');
    todos.type = 'button';
    todos.addEventListener('click', () => cargarLineas(raiz, c.uuid, '', 1));
    chips.appendChild(todos);
    Object.keys(ESTADOS).forEach((k) => {
      if (!por[k]) return;
      const b = el('button', 'btn btn-sm btn-outline-secondary', ESTADOS[k].texto + ' (' + por[k] + ')');
      b.type = 'button';
      b.addEventListener('click', () => cargarLineas(raiz, c.uuid, k, 1));
      chips.appendChild(b);
    });
    caja.appendChild(chips);
    const avisos = el('ul', 'erp-dian__lista-simple mt-2');
    (c.avisos || []).forEach((a) => avisos.appendChild(el('li', null, a)));
    caja.appendChild(avisos);
  }

  function detalleDiferencias(l) {
    const partes = (l.diferencias || []).map((x) => {
      if (x.campo === 'total') return 'Total: DIAN ' + cop(x.fuente) + ' · ERP ' + cop(x.erp) + ' (dif. ' + cop(x.diferencia) + ')';
      return x.campo + ': DIAN ' + x.fuente + ' · ERP ' + x.erp;
    });
    if (l.mensaje && (!(l.diferencias || []).length || l.estado === 'CONFLICTO')) partes.unshift(l.mensaje);
    return partes.join(' | ') || '—';
  }

  async function cargarLineas(raiz, uuid, estadoFiltro, pagina) {
    estado(raiz, 'progreso', 'Cargando el detalle…');
    const url = API_CON + uuid + '/lineas/?page_size=' + TAMANO_PAGINA + '&page=' + pagina + (estadoFiltro ? '&estado=' + encodeURIComponent(estadoFiltro) : '');
    const r = await w.Sintel.Core.Http.request('GET', url);
    if (!r.ok) { estado(raiz, 'error', mensajeError(r)); return; }
    estado(raiz, null);
    const caja = q(raiz, 'lineas');
    caja.replaceChildren();
    const filas = r.data.results || [];
    if (!filas.length) { caja.appendChild(el('p', 'erp-dian__vacio', 'No hay líneas para este filtro.')); return; }
    const t = tabla(['Estado', 'Sentido', 'Documento', 'Fecha', 'Total DIAN', 'Total ERP', 'Qué pasa', 'Contabilidad'], [4, 5]);
    filas.forEach((l) => {
      const f = l.valores_fuente || {};
      const e = l.valores_erp || {};
      const tr = el('tr');
      const c0 = el('td');
      c0.appendChild(chip(l.estado));
      tr.appendChild(c0);
      celda(tr, l.naturaleza === 'COMPRA' ? 'Compra' : l.naturaleza === 'VENTA' ? 'Venta' : '—');
      celda(tr, f.numero || e.numero || (l.identidad || '').slice(0, 16));
      celda(tr, fecha(f.fecha || e.fecha));
      celda(tr, cop(f.total), 'text-end text-tabular');
      celda(tr, cop(e.total), 'text-end text-tabular');
      const que = celda(tr, detalleDiferencias(l));
      que.style.minWidth = '16rem';
      if (REGLAS[l.regla] && l.estado !== 'CONCILIADO') que.title = REGLAS[l.regla];
      celda(tr, l.factura_uuid ? CONTABILIDAD[l.contabilidad] || l.contabilidad : '—');
      t.cuerpo.appendChild(tr);
    });
    caja.appendChild(t.wrap);
    const total = r.data.count || filas.length;
    const paginas = Math.max(1, Math.ceil(total / TAMANO_PAGINA));
    const nav = el('div', 'd-flex align-items-center gap-2 mb-2');
    nav.appendChild(el('span', 'erp-dian__hint mb-0', 'Página ' + pagina + ' de ' + paginas + ' · ' + total + ' línea(s)'));
    [['Anterior', pagina - 1, pagina <= 1], ['Siguiente', pagina + 1, pagina >= paginas]].forEach(([texto, destino, off]) => {
      const b = el('button', 'btn btn-sm btn-outline-secondary', texto);
      b.type = 'button';
      b.disabled = off;
      b.addEventListener('click', () => cargarLineas(raiz, uuid, estadoFiltro, destino));
      nav.appendChild(b);
    });
    caja.appendChild(nav);
  }

  async function abrir(raiz, uuid) {
    estado(raiz, 'progreso', 'Abriendo la conciliación…');
    const r = await w.Sintel.Core.Http.request('GET', API_CON + uuid + '/');
    if (!r.ok) { estado(raiz, 'error', mensajeError(r)); return; }
    pintarResumen(raiz, r.data);
    await cargarLineas(raiz, uuid, '', 1);
  }

  // ------------------------------------------------------------------ historial
  async function cargarHistorial(raiz) {
    const caja = q(raiz, 'historial');
    const r = await w.Sintel.Core.Http.request('GET', API_CON + '?page_size=10');
    caja.replaceChildren();
    if (!r.ok) { caja.appendChild(el('p', 'erp-dian__vacio', mensajeError(r))); return; }
    const filas = r.data.results || [];
    if (!filas.length) { caja.appendChild(el('p', 'erp-dian__vacio', 'Todavía no se ha conciliado ningún archivo.')); return; }
    const t = tabla(['Fecha', 'Periodo', 'Cobertura', 'Líneas', 'Por revisar', 'Conflictos', ''], [3, 4, 5]);
    filas.forEach((c) => {
      const por = (c.conteos && c.conteos.por_estado) || {};
      const tr = el('tr');
      celda(tr, fecha(c.created_at));
      celda(tr, c.periodo_inicio ? fecha(c.periodo_inicio) + ' a ' + fecha(c.periodo_fin) : '—');
      celda(tr, c.cobertura === 'COMPLETA' ? 'Completa' : 'Parcial');
      celda(tr, String((c.conteos && c.conteos.lineas) || 0), 'text-end');
      celda(tr, String(por.POR_REVISAR || 0), 'text-end');
      celda(tr, String(por.CONFLICTO || 0), 'text-end');
      const acc = el('td');
      const b = el('button', 'btn btn-sm btn-outline-primary', 'Ver');
      b.type = 'button';
      b.addEventListener('click', () => abrir(raiz, c.uuid));
      acc.appendChild(b);
      tr.appendChild(acc);
      t.cuerpo.appendChild(tr);
    });
    caja.appendChild(t.wrap);
  }

  // ------------------------------------------------------------------ ejecutar
  async function ejecutar(raiz) {
    const input = q(raiz, 'archivo');
    const boton = q(raiz, 'ejecutar');
    const archivo = input.files && input.files[0];
    if (!archivo) return;
    if (archivo.size > 15 * 1024 * 1024) { estado(raiz, 'error', 'El archivo supera los 15 MB.'); return; }
    boton.disabled = true;
    try {
      estado(raiz, 'progreso', 'Leyendo ' + archivo.name + '…');
      const fd = new FormData();
      fd.append('file', archivo);
      const sub = await w.Sintel.Core.Http.upload('POST', API_PREVIEW, fd);
      if (!sub.ok) { estado(raiz, 'error', mensajeError(sub)); return; }
      estado(raiz, 'progreso', 'Comparando con las facturas del ERP…');
      const cuerpo = { batch_uuid: sub.data.uuid, cobertura: q(raiz, 'cobertura').value };
      const desde = q(raiz, 'desde').value;
      const hasta = q(raiz, 'hasta').value;
      if (desde) cuerpo.periodo_inicio = desde;
      if (hasta) cuerpo.periodo_fin = hasta;
      const r = await w.Sintel.Core.Http.request('POST', API_CON, cuerpo);
      if (!r.ok) { estado(raiz, 'error', mensajeError(r)); return; }
      estado(raiz, null);
      pintarResumen(raiz, r.data);
      await cargarLineas(raiz, r.data.uuid, '', 1);
      cargarHistorial(raiz);
    } finally {
      boton.disabled = !(input.files && input.files.length);
    }
  }

  function iniciar() {
    const raiz = d.querySelector('[data-dian-modulo]');
    if (!raiz || raiz.dataset.dianConListo || !q(raiz, 'archivo')) return;
    raiz.dataset.dianConListo = '1';
    const input = q(raiz, 'archivo');
    input.addEventListener('change', () => { q(raiz, 'ejecutar').disabled = !input.files.length; });
    q(raiz, 'ejecutar').addEventListener('click', () => ejecutar(raiz));
    const pestana = d.getElementById('dian-conciliacion-tab');
    if (pestana) pestana.addEventListener('shown.bs.tab', () => cargarHistorial(raiz));
  }

  new MutationObserver(iniciar).observe(d.documentElement, { childList: true, subtree: true });
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();

  w.Sintel = w.Sintel || {};
  w.Sintel.Empresa = w.Sintel.Empresa || {};
  w.Sintel.Empresa.ConciliacionDian = { iniciar };
})(window, document);
