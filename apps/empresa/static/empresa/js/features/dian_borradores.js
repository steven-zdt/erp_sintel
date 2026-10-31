/**
 * Feature: pestaña "Borradores de formularios" del módulo DIAN.
 *
 *   - F-2593: GET /empresas/borrador-f2593/?anio&bimestre&tarifa_simple[&tarifa_ica_por_mil&...] -> casillas por sección.
 *   - F-350:  GET /empresas/borrador-f350/?periodo=AAAA-MM -> retenciones por concepto y de IVA.
 * Solo prepara valores para copiar en MUISCA; no presenta nada. Texto del servidor: siempre textContent.
 */
(function (w, d) {
  'use strict';

  const API_F2593 = '/api/v1/empresas/borrador-f2593/';
  const API_F350 = '/api/v1/empresas/borrador-f350/';

  function el(tag, clase, texto) {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto !== undefined && texto !== null) n.textContent = texto;
    return n;
  }
  const cop = (v) => new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }).format(Number(v || 0));
  const q = (raiz, rol) => raiz.querySelector('[data-dian-' + rol + ']');

  function estado(raiz, rol, tipo, texto) {
    const e = q(raiz, rol);
    if (!tipo) { e.className = 'erp-dian__estado d-none'; e.textContent = ''; return; }
    e.className = 'erp-dian__estado erp-dian__estado--' + tipo;
    e.textContent = texto;
  }

  function mensajeError(r) {
    const dato = (r && r.data) || {};
    if (dato.mensaje) return dato.mensaje;
    if (dato.detail) return String(dato.detail);
    const partes = Object.values(dato).map((v) => (Array.isArray(v) ? v.join(' ') : String(v)));
    return partes.length ? partes.join(' ') : 'No se pudo generar el borrador.';
  }

  function tabla(cabeceras, derecha) {
    const wrap = el('div', 'table-responsive');
    const t = el('table', 'table table-sm align-middle mb-3 erp-dian__tabla');
    const thead = el('thead');
    const tr = el('tr');
    cabeceras.forEach((h, i) => tr.appendChild(el('th', derecha.includes(i) ? 'text-end' : '', h)));
    thead.appendChild(tr);
    t.append(thead, el('tbody'));
    wrap.appendChild(t);
    return { wrap, tabla: t, cuerpo: t.querySelector('tbody') };
  }

  function fila(cuerpo, celdas, claseFila) {
    const tr = el('tr', claseFila || '');
    celdas.forEach(([texto, clase]) => tr.appendChild(el('td', clase || '', texto)));
    cuerpo.appendChild(tr);
  }

  function cabecera(b, titulo) {
    const c = b.cabecera || {};
    const nit = c.nit ? c.nit + (c.dv ? '-' + c.dv : '') : 'sin NIT';
    return el('div', 'erp-dian__sub', titulo + ' · ' + (c.razon_social || 'Empresa') + ' · NIT ' + nit +
      ' · ' + b.fecha_inicio.split('-').reverse().join('/') + ' a ' + b.fecha_fin.split('-').reverse().join('/'));
  }

  function avisos(lista) {
    const ul = el('ul', 'erp-dian__lista-simple');
    (lista || []).forEach((a) => ul.appendChild(el('li', null, a)));
    return ul;
  }

  // ------------------------------------------------------------------ F-2593
  const valorCasilla = (c) => {
    if (c.valor === null || c.valor === undefined) return '—';
    return c.casilla === 36 ? c.valor + ' %' : cop(c.valor);
  };

  function pintarF2593(raiz, b) {
    const caja = q(raiz, 'bor-resultado');
    caja.replaceChildren();
    caja.appendChild(cabecera(b, 'F-2593 año ' + b.anio + ', bimestre ' + b.periodo));
    if (b.f2593_anterior) {
      caja.appendChild(el('p', 'erp-dian__hint', 'Arrastres tomados del F-2593 ' + b.f2593_anterior.anio +
        ' bimestre ' + b.f2593_anterior.periodo + ' (formulario ' + b.f2593_anterior.numero_formulario + ').'));
    }
    b.secciones.forEach((s) => {
      caja.appendChild(el('div', 'erp-dian__sub', s.titulo));
      const t = tabla(['Casilla', 'Concepto', 'Valor', 'De dónde sale'], [0, 2]);
      s.casillas.forEach((c) => fila(t.cuerpo, [
        [String(c.casilla), 'text-end text-tabular fw-semibold'],
        [c.concepto],
        [valorCasilla(c), 'text-end text-tabular' + (c.valor === null ? ' text-muted' : '')],
        [c.origen, 'small text-muted'],
      ]));
      caja.appendChild(t.wrap);
    });
    const total = el('div', 'erp-dian__nota', 'Total a pagar del recibo (casillas 76 a 79): ' +
      (b.total_a_pagar === null ? 'falta la tarifa ICA' : cop(b.total_a_pagar)));
    caja.appendChild(total);
    caja.appendChild(avisos(b.avisos));
  }

  function textoF2593(b) {
    const lineas = ['Borrador F-2593 año ' + b.anio + ' bimestre ' + b.periodo + ' (no es una declaración presentada)'];
    b.secciones.forEach((s) => {
      lineas.push('', s.titulo);
      s.casillas.forEach((c) => lineas.push('Casilla ' + c.casilla + ' - ' + c.concepto + ': ' + valorCasilla(c)));
    });
    lineas.push('', 'Total a pagar: ' + (b.total_a_pagar === null ? 'falta la tarifa ICA' : cop(b.total_a_pagar)));
    return lineas.join('\n');
  }

  async function generarF2593(raiz) {
    const anio = q(raiz, 'bor-anio').value;
    const tarifa = q(raiz, 'bor-tarifa').value;
    if (!/^\d{4}$/.test(anio)) { estado(raiz, 'bor-estado', 'error', 'Indica el año (AAAA).'); return; }
    if (tarifa === '') { estado(raiz, 'bor-estado', 'error', 'Indica la tarifa del Simple: la define el contador.'); return; }
    const p = new URLSearchParams({ anio, bimestre: q(raiz, 'bor-bimestre').value, tarifa_simple: tarifa });
    [['bor-ica', 'tarifa_ica_por_mil'], ['bor-noconst', 'ingresos_no_constitutivos'],
      ['bor-pension', 'aportes_pension'], ['bor-descontable', 'iva_descontable']].forEach(([rol, param]) => {
      const v = q(raiz, rol).value;
      if (v !== '') p.set(param, v);
    });
    estado(raiz, 'bor-estado', 'progreso', 'Armando el borrador con las facturas del bimestre…');
    q(raiz, 'bor-copiar').disabled = true;
    const r = await w.Sintel.Core.Http.request('GET', API_F2593 + '?' + p.toString());
    if (!r.ok) { estado(raiz, 'bor-estado', 'error', mensajeError(r)); return; }
    estado(raiz, 'bor-estado', null);
    raiz._borradorF2593 = r.data;
    pintarF2593(raiz, r.data);
    q(raiz, 'bor-copiar').disabled = false;
  }

  // ------------------------------------------------------------------ F-350
  function pintarF350(raiz, b) {
    const caja = q(raiz, 'b350-resultado');
    caja.replaceChildren();
    caja.appendChild(cabecera(b, 'F-350 ' + String(b.periodo).padStart(2, '0') + '/' + b.anio));
    const t = tabla(['Concepto', 'Documentos', 'Base', 'Valor retenido'], [1, 2, 3]);
    caja.appendChild(el('div', 'erp-dian__sub', 'Retenciones a título de renta'));
    if (!b.renta.length) fila(t.cuerpo, [['Sin retenciones de renta en el mes', 'text-muted'], [''], [''], ['']]);
    b.renta.forEach((r) => fila(t.cuerpo, [
      [r.concepto], [String(r.documentos), 'text-end text-tabular'],
      [cop(r.base), 'text-end text-tabular'], [cop(r.retencion), 'text-end text-tabular'],
    ]));
    fila(t.cuerpo, [['Total renta'], [''], [''], [cop(b.total_renta), 'text-end text-tabular']], 'fw-semibold');
    fila(t.cuerpo, [['Retenciones a título de IVA'], [''], [cop(b.iva.base), 'text-end text-tabular'],
      [cop(b.iva.retencion), 'text-end text-tabular']]);
    fila(t.cuerpo, [['Total retenciones a declarar y pagar (F-490)'], [''], [''],
      [cop(b.total_retenciones), 'text-end text-tabular']], 'fw-semibold');
    caja.appendChild(t.wrap);
    caja.appendChild(avisos(b.avisos));
  }

  function textoF350(b) {
    const lineas = ['Borrador F-350 ' + String(b.periodo).padStart(2, '0') + '/' + b.anio + ' (no es una declaración presentada)', ''];
    b.renta.forEach((r) => lineas.push(r.concepto + ': base ' + cop(r.base) + ' · retención ' + cop(r.retencion)));
    lineas.push('Total renta: ' + cop(b.total_renta));
    lineas.push('Retención de IVA: base ' + cop(b.iva.base) + ' · retención ' + cop(b.iva.retencion));
    lineas.push('Total retenciones: ' + cop(b.total_retenciones));
    return lineas.join('\n');
  }

  async function generarF350(raiz) {
    const periodo = q(raiz, 'b350-periodo').value;
    if (!/^\d{4}-\d{2}$/.test(periodo)) { estado(raiz, 'b350-estado', 'error', 'Indica el mes.'); return; }
    estado(raiz, 'b350-estado', 'progreso', 'Armando el borrador con las retenciones del mes…');
    q(raiz, 'b350-copiar').disabled = true;
    const r = await w.Sintel.Core.Http.request('GET', API_F350 + '?periodo=' + encodeURIComponent(periodo));
    if (!r.ok) { estado(raiz, 'b350-estado', 'error', mensajeError(r)); return; }
    estado(raiz, 'b350-estado', null);
    raiz._borradorF350 = r.data;
    pintarF350(raiz, r.data);
    q(raiz, 'b350-copiar').disabled = false;
  }

  async function copiar(raiz, rolEstado, texto) {
    try {
      await w.navigator.clipboard.writeText(texto);
      estado(raiz, rolEstado, 'ok', 'Borrador copiado.');
    } catch (e) {
      estado(raiz, rolEstado, 'error', 'El navegador no permitió copiar. Selecciona el texto de la tabla.');
    }
  }

  // ------------------------------------------------------------------ inicio
  function ultimoBimestre() {
    const h = new Date();
    const actual = Math.floor(h.getMonth() / 2) + 1;
    return actual === 1 ? { anio: h.getFullYear() - 1, numero: 6 } : { anio: h.getFullYear(), numero: actual - 1 };
  }

  function mesAnterior() {
    const h = new Date();
    const m = new Date(h.getFullYear(), h.getMonth() - 1, 1);
    return m.getFullYear() + '-' + String(m.getMonth() + 1).padStart(2, '0');
  }

  function iniciar() {
    const raiz = d.getElementById('dian-pane-borradores');
    if (!raiz || raiz.dataset.dianBorListo) return;
    raiz.dataset.dianBorListo = '1';
    const u = ultimoBimestre();
    q(raiz, 'bor-anio').value = String(u.anio);
    q(raiz, 'bor-bimestre').value = String(u.numero);
    q(raiz, 'b350-periodo').value = mesAnterior();
    q(raiz, 'bor-generar').addEventListener('click', () => generarF2593(raiz));
    q(raiz, 'bor-copiar').addEventListener('click', () => copiar(raiz, 'bor-estado', textoF2593(raiz._borradorF2593)));
    q(raiz, 'b350-generar').addEventListener('click', () => generarF350(raiz));
    q(raiz, 'b350-copiar').addEventListener('click', () => copiar(raiz, 'b350-estado', textoF350(raiz._borradorF350)));
  }

  new MutationObserver(iniciar).observe(d.documentElement, { childList: true, subtree: true });
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();

  w.Sintel = w.Sintel || {};
  w.Sintel.Empresa = w.Sintel.Empresa || {};
  w.Sintel.Empresa.DianBorradores = { iniciar };
})(window, document);
