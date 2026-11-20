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
  const API_DATOS = '/api/v1/empresas/datos-f2593/';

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
    // Los bloqueos (lo que impide presentar) van primero y resaltados.
    (lista || []).forEach((a) => ul.appendChild(el('li', a.startsWith('BLOQUEO:') ? 'text-danger fw-semibold' : null, a)));
    return ul;
  }

  // ------------------------------------------------------------------ F-2593
  // En el F-2593 la casilla 36 es la tarifa; en el F-350 es una base en pesos.
  const valorCasilla = (c, formulario) => {
    if (c.valor === null || c.valor === undefined) return '—';
    return formulario === 'F-2593' && c.casilla === 36 ? c.valor + ' %' : cop(c.valor);
  };

  function pintarSecciones(caja, b) {
    b.secciones.forEach((s) => {
      caja.appendChild(el('div', 'erp-dian__sub', s.titulo));
      const t = tabla(['Casilla', 'Concepto', 'Valor', 'De dónde sale'], [0, 2]);
      s.casillas.forEach((c) => fila(t.cuerpo, [
        [String(c.casilla), 'text-end text-tabular fw-semibold'],
        [c.concepto],
        [valorCasilla(c, b.formulario), 'text-end text-tabular' + (c.valor === null ? ' text-muted' : '')],
        [c.origen, 'small text-muted'],
      ]));
      caja.appendChild(t.wrap);
    });
  }

  function pintarF2593(raiz, b) {
    const caja = q(raiz, 'bor-resultado');
    caja.replaceChildren();
    caja.appendChild(cabecera(b, 'F-2593 año ' + b.anio + ', bimestre ' + b.periodo));
    if (b.f2593_anterior) {
      caja.appendChild(el('p', 'erp-dian__hint', 'Arrastres tomados del F-2593 ' + b.f2593_anterior.anio +
        ' bimestre ' + b.f2593_anterior.periodo + ' (formulario ' + b.f2593_anterior.numero_formulario + ').'));
    }
    pintarSecciones(caja, b);
    const total = el('div', 'erp-dian__nota', 'Total a pagar del recibo (casillas 76 a 79): ' +
      (b.total_a_pagar === null ? 'falta la tarifa ICA' : cop(b.total_a_pagar)));
    caja.appendChild(total);
    caja.appendChild(avisos(b.avisos));
  }

  function textoSecciones(titulo, b, etiquetaTotal) {
    const lineas = [titulo + ' (no es una declaración presentada)'];
    b.secciones.forEach((s) => {
      lineas.push('', s.titulo);
      s.casillas.forEach((c) => lineas.push('Casilla ' + c.casilla + ' - ' + c.concepto + ': ' + valorCasilla(c, b.formulario)));
    });
    lineas.push('', etiquetaTotal + ': ' + (b.total_a_pagar === null ? 'falta la tarifa ICA' : cop(b.total_a_pagar)));
    return lineas.join('\n');
  }

  const textoF2593 = (b) => textoSecciones('Borrador F-2593 año ' + b.anio + ' bimestre ' + b.periodo, b, 'Total a pagar');

  async function generarF2593(raiz) {
    const anio = q(raiz, 'bor-anio').value;
    const tarifa = q(raiz, 'bor-tarifa').value;
    if (!/^\d{4}$/.test(anio)) { estado(raiz, 'bor-estado', 'error', 'Indica el año (AAAA).'); return; }
    const p = new URLSearchParams({ anio, bimestre: q(raiz, 'bor-bimestre').value });
    if (tarifa !== '') p.set('tarifa_simple', tarifa);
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

  // ------------------------------------------------------------- datos del contador
  const tarifasATexto = (t) => Object.entries(t || {}).map(([k, v]) => k + '=' + v).join(', ');
  function textoATarifas(texto) {
    const t = {};
    (texto || '').split(',').map((s) => s.trim()).filter(Boolean).forEach((par) => {
      const [k, v] = par.split('=').map((s) => (s || '').trim());
      if (k) t[k] = v;
    });
    return t;
  }

  async function cargarDatos(raiz) {
    const anio = q(raiz, 'bor-anio').value;
    const bim = Number(q(raiz, 'bor-bimestre').value);
    raiz._datoF2593 = null;
    q(raiz, 'bor-dato-pila').value = '';
    q(raiz, 'bor-dato-tarifas').value = '';
    q(raiz, 'bor-dato-fuente').value = '';
    if (!/^\d{4}$/.test(anio)) return;
    const r = await w.Sintel.Core.Http.request('GET', API_DATOS + '?anio=' + anio);
    if (!r.ok) return;
    const lista = Array.isArray(r.data) ? r.data : (r.data.results || []);
    const dato = lista.find((x) => Number(x.periodo) === bim);
    if (!dato) return;
    raiz._datoF2593 = dato;
    q(raiz, 'bor-dato-pila').value = dato.aportes_pension === null ? '' : String(Math.round(Number(dato.aportes_pension)));
    q(raiz, 'bor-dato-tarifas').value = tarifasATexto(dato.tarifas_ica);
    q(raiz, 'bor-dato-fuente').value = dato.fuente || '';
  }

  async function guardarDatos(raiz) {
    const fuente = q(raiz, 'bor-dato-fuente').value.trim();
    if (!fuente) { estado(raiz, 'bor-estado', 'error', 'Indica la fuente de los datos (PILA, MUISCA…).'); return; }
    const pila = q(raiz, 'bor-dato-pila').value;
    const cuerpo = {
      anio: Number(q(raiz, 'bor-anio').value),
      periodo: Number(q(raiz, 'bor-bimestre').value),
      aportes_pension: pila === '' ? null : pila,
      tarifas_ica: textoATarifas(q(raiz, 'bor-dato-tarifas').value),
      fuente,
    };
    const dato = raiz._datoF2593;
    const r = dato
      ? await w.Sintel.Core.Http.request('PATCH', API_DATOS + dato.uuid + '/', cuerpo)
      : await w.Sintel.Core.Http.request('POST', API_DATOS, cuerpo);
    if (!r.ok) { estado(raiz, 'bor-estado', 'error', mensajeError(r)); return; }
    raiz._datoF2593 = r.data;
    estado(raiz, 'bor-estado', 'ok', 'Datos del contador guardados. Genera el borrador para verlos aplicados.');
  }

  // ------------------------------------------------------------------ F-350
  function pintarF350(raiz, b) {
    const caja = q(raiz, 'b350-resultado');
    caja.replaceChildren();
    caja.appendChild(cabecera(b, 'F-350 ' + String(b.periodo).padStart(2, '0') + '/' + b.anio));
    pintarSecciones(caja, b);
    caja.appendChild(el('div', 'erp-dian__nota', 'Total retenciones más sanciones (casilla 138): ' + cop(b.total_a_pagar)));
    caja.appendChild(avisos(b.avisos));
  }

  const textoF350 = (b) => textoSecciones('Borrador F-350 ' + String(b.periodo).padStart(2, '0') + '/' + b.anio, b,
    'Total retenciones más sanciones (138)');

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
    q(raiz, 'bor-dato-guardar').addEventListener('click', () => guardarDatos(raiz));
    q(raiz, 'bor-anio').addEventListener('change', () => cargarDatos(raiz));
    q(raiz, 'bor-bimestre').addEventListener('change', () => cargarDatos(raiz));
    cargarDatos(raiz);
    q(raiz, 'bor-copiar').addEventListener('click', () => copiar(raiz, 'bor-estado', textoF2593(raiz._borradorF2593)));
    q(raiz, 'b350-generar').addEventListener('click', () => generarF350(raiz));
    q(raiz, 'b350-copiar').addEventListener('click', () => copiar(raiz, 'b350-estado', textoF350(raiz._borradorF350)));
  }

  new MutationObserver(iniciar).observe(d.documentElement, { childList: true, subtree: true });
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();

  /** Abre la pestaña Borradores con un bimestre (desde Obligaciones: "Calcular") y genera su borrador. */
  function calcularF2593(anio, bimestre, tarifa) {
    const raiz = d.getElementById('dian-pane-borradores');
    const pestana = d.getElementById('dian-borradores-tab');
    if (!raiz || !pestana) return false;
    iniciar();
    q(raiz, 'bor-anio').value = String(anio);
    q(raiz, 'bor-bimestre').value = String(bimestre);
    q(raiz, 'bor-tarifa').value = tarifa ? String(tarifa) : '';  // vacio = la sugiere el ERP por los ingresos reales
    cargarDatos(raiz);
    w.bootstrap.Tab.getOrCreateInstance(pestana).show();
    raiz.scrollIntoView({ behavior: 'smooth', block: 'start' });
    generarF2593(raiz);
    return true;
  }

  w.Sintel = w.Sintel || {};
  w.Sintel.Empresa = w.Sintel.Empresa || {};
  w.Sintel.Empresa.DianBorradores = { iniciar, calcularF2593 };
})(window, document);
