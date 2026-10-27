/**
 * Feature: módulo DIAN del workspace — pestañas "Retenciones (F-350)" y "Exógena por tercero".
 *
 *   - Retenciones: GET /contabilidad/asientos-contables/reporte-retenciones/?periodo=AAAA-MM; el ADMIN clasifica
 *     por tarifa con POST /contabilidad/retenciones/clasificar/ (solo cambia el concepto).
 *   - Exógena: GET /contabilidad/asientos-contables/reporte-auxiliar-terceros/?anio=AAAA y descarga CSV en el navegador.
 * La pestaña "Obligaciones" la pinta obligaciones_dian.js. Texto del servidor: siempre textContent.
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Empresa = w.Sintel.Empresa || {};

  const API_RET = '/api/v1/contabilidad/asientos-contables/reporte-retenciones/';
  const API_CLASIFICAR = '/api/v1/contabilidad/retenciones/clasificar/';
  const API_EXO = '/api/v1/contabilidad/asientos-contables/reporte-auxiliar-terceros/';
  const CONCEPTOS = {
    HONORARIOS: 'Honorarios', COMISIONES: 'Comisiones', SERVICIOS: 'Servicios',
    ARRENDAMIENTOS: 'Arrendamientos', COMPRAS: 'Compras', OTROS: 'Otros pagos',
  };
  const TIPOS = { RETEFUENTE: 'Retención en la fuente', RETEIVA: 'ReteIVA', RETEICA: 'ReteICA' };
  const COLUMNAS_EXO = [
    ['nit', 'NIT'], ['razon_social', 'Razón social'], ['ingresos', 'Ingresos'], ['costos_gastos', 'Costos y gastos'],
    ['retenciones_practicadas', 'Ret. practicadas'], ['retenciones_sufridas', 'Ret. sufridas'],
    ['saldo_cxc', 'Saldo por cobrar'], ['saldo_cxp', 'Saldo por pagar'],
  ];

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
    return partes.length ? partes.join(' ') : 'No se pudo completar la consulta.';
  }

  function celda(fila, texto, clase, th) {
    const c = el(th ? 'th' : 'td', clase, texto);
    fila.appendChild(c);
    return c;
  }

  function tabla(cabeceras, derecha) {
    const wrap = el('div', 'table-responsive');
    const t = el('table', 'table table-sm table-hover align-middle mb-3 erp-dian__tabla');
    const thead = el('thead');
    const tr = el('tr');
    cabeceras.forEach((h, i) => celda(tr, h, derecha.includes(i) ? 'text-end' : '', true));
    thead.appendChild(tr);
    t.append(thead, el('tbody'));
    wrap.appendChild(t);
    return { wrap, cuerpo: t.querySelector('tbody') };
  }

  // ------------------------------------------------------------------ retenciones
  function periodoPorDefecto() {
    const h = new Date();
    const m = new Date(h.getFullYear(), h.getMonth() - 1, 1);
    return m.getFullYear() + '-' + String(m.getMonth() + 1).padStart(2, '0');
  }

  async function clasificar(raiz, porcentaje, concepto, boton) {
    boton.disabled = true;
    const r = await w.Sintel.Core.Http.request('POST', API_CLASIFICAR, { concepto, porcentaje: String(porcentaje) });
    if (!r.ok) { boton.disabled = false; estado(raiz, 'ret-estado', 'error', mensajeError(r)); return; }
    estado(raiz, 'ret-estado', 'ok', r.data.actualizadas + ' retenciones clasificadas como ' + (CONCEPTOS[concepto] || concepto) + '.');
    consultarRetenciones(raiz, true);
  }

  function pintarRetenciones(raiz, datos) {
    const caja = q(raiz, 'ret-resultado');
    caja.replaceChildren();
    const admin = !!raiz.dataset.dianAdmin;
    caja.appendChild(el('div', 'erp-dian__sub', 'Retenciones practicadas (las que SINTEL retiene)'));
    const resumen = tabla(['Tipo', 'Base', 'Monto'], [1, 2]);
    Object.entries(datos.practicadas || {}).forEach(([tipo, v]) => {
      const tr = el('tr');
      celda(tr, TIPOS[tipo] || tipo);
      celda(tr, cop(v.base), 'text-end text-tabular');
      celda(tr, cop(v.monto), 'text-end text-tabular');
      resumen.cuerpo.appendChild(tr);
    });
    caja.appendChild(resumen.wrap);

    const rtf = (datos.practicadas || {}).RETEFUENTE || { por_tarifa: [], por_concepto: [] };
    caja.appendChild(el('div', 'erp-dian__sub', 'Retención en la fuente por tarifa'));
    if (!rtf.por_tarifa.length) {
      caja.appendChild(el('p', 'erp-dian__vacio', 'No hay retención en la fuente practicada en este mes.'));
    } else {
      const t = tabla(['Tarifa', 'Documentos', 'Base', 'Monto', admin ? 'Concepto' : ''], [1, 2, 3]);
      rtf.por_tarifa.forEach((f) => {
        const tr = el('tr');
        celda(tr, Number(f.porcentaje).toLocaleString('es-CO') + ' %');
        celda(tr, String(f.documentos), 'text-end');
        celda(tr, cop(f.base), 'text-end text-tabular');
        celda(tr, cop(f.monto), 'text-end text-tabular');
        const acc = el('td');
        if (admin) {
          const sel = el('select', 'form-select form-select-sm d-inline-block w-auto me-1');
          sel.setAttribute('aria-label', 'Concepto para la tarifa ' + f.porcentaje + ' %');
          Object.entries(CONCEPTOS).forEach(([k, v]) => { const o = el('option', null, v); o.value = k; sel.appendChild(o); });
          const b = el('button', 'btn btn-sm btn-outline-primary', 'Clasificar');
          b.type = 'button';
          b.addEventListener('click', () => clasificar(raiz, f.porcentaje, sel.value, b));
          acc.append(sel, b);
        }
        tr.appendChild(acc);
        t.cuerpo.appendChild(tr);
      });
      caja.appendChild(t.wrap);
    }

    if (rtf.por_concepto && rtf.por_concepto.length) {
      caja.appendChild(el('div', 'erp-dian__sub', 'Por concepto'));
      const t = tabla(['Concepto', 'Documentos', 'Monto'], [1, 2]);
      rtf.por_concepto.forEach((c) => {
        const tr = el('tr');
        const sin = c.concepto === 'SIN_CLASIFICAR';
        celda(tr, sin ? 'Sin clasificar' : (CONCEPTOS[c.concepto] || c.concepto), sin ? 'text-warning-emphasis fw-semibold' : '');
        celda(tr, String(c.documentos), 'text-end');
        celda(tr, cop(c.monto), 'text-end text-tabular');
        t.cuerpo.appendChild(tr);
      });
      caja.appendChild(t.wrap);
    }

    caja.appendChild(el('div', 'erp-dian__sub', 'Retenciones sufridas (las que le retienen los clientes)'));
    const suf = el('dl', 'erp-dian__datos erp-dian__datos--compacto');
    Object.entries(datos.sufridas || {}).forEach(([tipo, v]) => {
      const g = el('div');
      g.append(el('dt', null, TIPOS[tipo] || tipo), el('dd', 'text-tabular', cop(v.monto)));
      suf.appendChild(g);
    });
    caja.appendChild(suf);

    caja.appendChild(el('div', 'erp-dian__sub', 'Cuadre con el PUC'));
    const cu = tabla(['Cuenta', 'Retenciones', 'Saldo de la cuenta', 'Diferencia'], [1, 2, 3]);
    (datos.cuadre || []).forEach((c) => {
      const tr = el('tr');
      celda(tr, (TIPOS[c.tipo] || c.tipo) + ' · ' + c.cuenta);
      celda(tr, cop(c.total_retenciones), 'text-end text-tabular');
      celda(tr, cop(c.saldo_cuenta), 'text-end text-tabular');
      celda(tr, cop(c.diferencia), 'text-end text-tabular ' + (Number(c.diferencia) !== 0 ? 'text-danger fw-semibold' : 'text-success'));
      cu.cuerpo.appendChild(tr);
    });
    caja.appendChild(cu.wrap);
    caja.appendChild(el('p', 'erp-dian__hint', 'Una diferencia en 2365 puede ser retención de nómina, que no pasa por las retenciones de documentos.'));
  }

  async function consultarRetenciones(raiz, silencioso) {
    const periodo = q(raiz, 'ret-periodo').value;
    if (!/^\d{4}-\d{2}$/.test(periodo)) { estado(raiz, 'ret-estado', 'error', 'Elige el mes a consultar.'); return; }
    if (!silencioso) estado(raiz, 'ret-estado', 'progreso', 'Consultando las retenciones…');
    const r = await w.Sintel.Core.Http.request('GET', API_RET + '?periodo=' + encodeURIComponent(periodo));
    if (!r.ok) { estado(raiz, 'ret-estado', 'error', mensajeError(r)); return; }
    if (!silencioso) estado(raiz, 'ret-estado', null);
    pintarRetenciones(raiz, r.data);
  }

  // ------------------------------------------------------------------ exógena
  function csvExogena(datos) {
    const esc = (v) => '"' + String(v === null || v === undefined ? '' : v).replace(/"/g, '""') + '"';
    const filas = [COLUMNAS_EXO.map(([, t]) => esc(t)).join(';')];
    (datos.terceros || []).forEach((t) => filas.push(COLUMNAS_EXO.map(([k]) => esc(t[k])).join(';')));
    return '﻿' + filas.join('\r\n');
  }

  function descargar(nombre, texto) {
    const url = URL.createObjectURL(new Blob([texto], { type: 'text/csv;charset=utf-8' }));
    const a = el('a');
    a.href = url;
    a.download = nombre;
    d.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function pintarExogena(raiz, datos, anio) {
    const caja = q(raiz, 'exo-resultado');
    caja.replaceChildren();
    const huerfano = ['ingresos', 'costos_gastos', 'retenciones_practicadas', 'retenciones_sufridas', 'saldo_cxc', 'saldo_cxp']
      .some((k) => Number((datos.sin_tercero || {})[k]) !== 0);
    if (huerfano) {
      const s = datos.sin_tercero;
      caja.appendChild(el('div', 'erp-dian__nota erp-dian__nota--aviso',
        'Hay movimientos sin NIT que no se pueden reportar: ingresos ' + cop(s.ingresos) + ', costos y gastos ' + cop(s.costos_gastos) +
        ', retenciones ' + cop(Number(s.retenciones_practicadas) + Number(s.retenciones_sufridas)) +
        ', cartera ' + cop(s.saldo_cxc) + ', cuentas por pagar ' + cop(s.saldo_cxp) + '. Corrige el tercero en el documento origen.'));
    }
    if (!(datos.terceros || []).length) {
      caja.appendChild(el('p', 'erp-dian__vacio', 'No hay asientos aprobados con tercero en ' + anio + '. Apruebe los asientos del año para ver el auxiliar.'));
      return;
    }
    const t = tabla(COLUMNAS_EXO.map(([, h]) => h), [2, 3, 4, 5, 6, 7]);
    datos.terceros.forEach((f) => {
      const tr = el('tr');
      COLUMNAS_EXO.forEach(([k], i) => celda(tr, i < 2 ? f[k] : cop(f[k]), i < 2 ? '' : 'text-end text-tabular'));
      t.cuerpo.appendChild(tr);
    });
    const pie = el('tfoot');
    const tr = el('tr', 'fw-semibold');
    celda(tr, 'Total (' + datos.terceros.length + ' terceros)');
    celda(tr, '');
    COLUMNAS_EXO.slice(2).forEach(([k]) => celda(tr, cop(datos.totales[k]), 'text-end text-tabular'));
    pie.appendChild(tr);
    t.wrap.querySelector('table').appendChild(pie);
    caja.appendChild(t.wrap);
  }

  async function consultarExogena(raiz) {
    const anio = q(raiz, 'exo-anio').value;
    if (!/^\d{4}$/.test(anio)) { estado(raiz, 'exo-estado', 'error', 'Indica el año gravable (AAAA).'); return; }
    estado(raiz, 'exo-estado', 'progreso', 'Consultando el auxiliar…');
    const csv = q(raiz, 'exo-csv');
    csv.disabled = true;
    const r = await w.Sintel.Core.Http.request('GET', API_EXO + '?anio=' + encodeURIComponent(anio));
    if (!r.ok) { estado(raiz, 'exo-estado', 'error', mensajeError(r)); return; }
    estado(raiz, 'exo-estado', null);
    raiz._exogena = r.data;
    pintarExogena(raiz, r.data, anio);
    csv.disabled = !(r.data.terceros || []).length;
    csv.onclick = () => descargar('auxiliar_terceros_' + anio + '.csv', csvExogena(raiz._exogena));
  }

  function iniciar() {
    const raiz = d.querySelector('[data-dian-modulo]');
    if (!raiz || raiz.dataset.dianModuloListo) return;
    raiz.dataset.dianModuloListo = '1';
    q(raiz, 'ret-periodo').value = periodoPorDefecto();
    q(raiz, 'exo-anio').value = String(new Date().getFullYear());
    q(raiz, 'ret-consultar').addEventListener('click', () => consultarRetenciones(raiz, false));
    q(raiz, 'exo-consultar').addEventListener('click', () => consultarExogena(raiz));
    const pestana = (id, fn) => { const t = d.getElementById(id); if (t) t.addEventListener('shown.bs.tab', fn); };
    pestana('dian-retenciones-tab', () => { if (!raiz.dataset.dianRetCargado) { raiz.dataset.dianRetCargado = '1'; consultarRetenciones(raiz, false); } });
    pestana('dian-exogena-tab', () => { if (!raiz.dataset.dianExoCargado) { raiz.dataset.dianExoCargado = '1'; consultarExogena(raiz); } });
  }

  new MutationObserver(iniciar).observe(d.documentElement, { childList: true, subtree: true });
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();

  w.Sintel.Empresa.DianModulo = { iniciar };
})(window, document);
