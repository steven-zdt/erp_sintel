/**
 * Ventas > Notas crédito > «Buscar en correo» (2026-11-21). Reusa el mail digester (escaneo por meses, solo lectura).
 *   GET  /api/v1/ventas/notas-credito/correo/buzones/
 *   POST /api/v1/ventas/notas-credito/correo/buscar/      {desde, hasta, buzones[]}  -> escaneos [{scan_id}]
 *   GET  /api/v1/ventas/notas-credito/correo/progreso/?scan_ids=a,b
 *   GET  /api/v1/ventas/notas-credito/correo/candidatos/?todas=1
 *   POST /api/v1/ventas/notas-credito/correo/importar/    {candidatos: [uuid]}
 * Texto del servidor: siempre textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/ventas/notas-credito/correo/';
  const ESTADOS = {
    VINCULADA: 'vinculada', PENDIENTE_FACTURA: 'pendiente de factura', SIN_REFERENCIA: 'sin factura referenciada',
    CONFLICTO: 'conflicto', ERROR: 'no se pudo leer', AJENA: 'no es de la empresa', RECIBIDA: 'recibida (va por Facturas)',
    SIN_ARCHIVO: 'sin XML disponible',
  };
  let escaneos = [];
  let temporizador = null;

  const el = (tag, clase, texto) => {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto !== undefined && texto !== null) n.textContent = texto;
    return n;
  };
  const q = (raiz, rol) => raiz.querySelector('[data-vta-ncc-' + rol + ']');
  const cop = (v) => (v === null || v === undefined ? '—' : '$ ' + new Intl.NumberFormat('es-CO', { maximumFractionDigits: 0 }).format(Number(v)));
  const fecha = (iso) => (iso ? String(iso).slice(0, 10).split('-').reverse().join('/') : '—');
  const Http = () => w.Sintel.Core.Http;

  function msg(raiz, texto, clase) {
    const p = q(raiz, 'progreso');
    p.className = 'small mb-2 ' + (clase || '');
    p.textContent = texto || '';
  }

  function cargarBuzones(raiz) {
    Http().get(API + 'buzones/').then((r) => {
      const caja = q(raiz, 'buzones');
      caja.replaceChildren();
      ((r.ok && r.data && r.data.buzones) || []).forEach((b, i) => {
        const div = el('div', 'form-check form-check-inline small mb-0');
        const inp = el('input', 'form-check-input');
        inp.type = 'checkbox';
        inp.checked = true;
        inp.value = b.uuid;
        inp.id = 'vta-ncc-buzon-' + i;
        const lab = el('label', 'form-check-label', b.email);
        lab.htmlFor = inp.id;
        div.append(inp, lab);
        caja.appendChild(div);
      });
    });
  }

  function seguirProgreso(raiz) {
    clearTimeout(temporizador);
    const ids = escaneos.filter((e) => e.scan_id).map((e) => e.scan_id);
    if (!ids.length) return;
    Http().get(API + 'progreso/?scan_ids=' + encodeURIComponent(ids.join(','))).then((r) => {
      const lista = (r.ok && r.data && r.data.escaneos) || [];
      const texto = lista.map((p, i) => {
        const nombre = (escaneos.find((e) => e.scan_id === p.scan_id) || {}).buzon || ('buzón ' + (i + 1));
        const t = p.totales || {};
        return nombre + ': ' + (p.estado === 'EN_CURSO' ? 'buscando ' + (p.periodo_actual || [])[0] : p.estado.toLowerCase()) +
          ' (' + (p.periodos_completados || 0) + '/' + (p.periodos_total || 0) + ' meses, ' + (t.xml_detected || 0) + ' XML)';
      }).join(' · ');
      const enCurso = lista.some((p) => p.estado === 'EN_CURSO');
      msg(raiz, texto + (enCurso ? '' : ' — búsqueda terminada.'), enCurso ? 'text-muted' : 'text-success');
      if (enCurso) temporizador = setTimeout(() => seguirProgreso(raiz), 8000);
      else verCandidatos(raiz);
    });
  }

  function buscar(raiz) {
    const desde = q(raiz, 'desde').value;
    const hasta = q(raiz, 'hasta').value;
    if (!desde || !hasta) { msg(raiz, 'Indique el rango de fechas.', 'text-danger'); return; }
    const buzones = Array.from(q(raiz, 'buzones').querySelectorAll('input:checked')).map((i) => i.value);
    if (!buzones.length) { msg(raiz, 'Elija al menos un buzón.', 'text-danger'); return; }
    msg(raiz, 'Iniciando la búsqueda…', 'text-muted');
    Http().post(API + 'buscar/', { desde, hasta, buzones }).then((r) => {
      if (!r.ok) { msg(raiz, 'No se pudo iniciar: ' + JSON.stringify(r.data || {}).slice(0, 200), 'text-danger'); return; }
      escaneos = (r.data && r.data.escaneos) || [];
      const errores = escaneos.filter((e) => e.error).map((e) => e.buzon + ': ' + e.error);
      if (errores.length) msg(raiz, errores.join(' · '), 'text-warning');
      seguirProgreso(raiz);
    });
  }

  function actualizarBoton(raiz) {
    const n = q(raiz, 'filas').querySelectorAll('input[type=checkbox]:checked').length;
    const b = q(raiz, 'importar');
    b.disabled = !n;
    b.textContent = n ? 'Cargar seleccionadas (' + n + ')' : 'Cargar seleccionadas';
  }

  function verCandidatos(raiz) {
    const todas = q(raiz, 'todas').checked ? '?todas=1' : '';
    Http().get(API + 'candidatos/' + todas).then((r) => {
      const tb = q(raiz, 'filas');
      tb.replaceChildren();
      const data = (r.ok && r.data) || { filas: [] };
      q(raiz, 'resumen').textContent = data.total + ' notas halladas en el correo: ' + data.emitidas + ' emitidas, ' + data.recibidas + ' de proveedores.';
      if (!data.filas.length) {
        const tr = el('tr');
        const td = el('td', 'small text-muted', 'No hay notas crédito pendientes en la bandeja del correo.');
        td.colSpan = 6;
        tr.appendChild(td);
        tb.appendChild(tr);
      }
      data.filas.forEach((f) => {
        const tr = el('tr');
        const c0 = el('td');
        if (f.emitida && !f.en_erp) {
          const chk = el('input', 'form-check-input');
          chk.type = 'checkbox';
          chk.value = f.uuid;
          chk.setAttribute('aria-label', 'Seleccionar ' + (f.numero || ''));
          chk.addEventListener('change', () => actualizarBoton(raiz));
          c0.appendChild(chk);
        }
        tr.appendChild(c0);
        const c1 = el('td');
        c1.appendChild(el('div', 'fw-semibold', f.numero || '—'));
        c1.appendChild(el('div', 'small text-muted', f.emitida ? 'emitida' : 'de proveedor'));
        tr.appendChild(c1);
        tr.appendChild(el('td', 'small', fecha(f.fecha)));
        const c3 = el('td', 'small');
        c3.appendChild(el('div', null, f.tercero || '—'));
        if (f.tercero_nit) c3.appendChild(el('div', 'text-muted', 'NIT ' + f.tercero_nit));
        tr.appendChild(c3);
        tr.appendChild(el('td', 'text-end small', cop(f.total)));
        const c5 = el('td', 'small');
        c5.textContent = f.en_erp ? 'En el ERP (factura ' + (f.factura || '—') + ')'
          : (f.registro_ventas ? 'Registrada: ' + (ESTADOS[f.registro_ventas] || f.registro_ventas) : 'Por cargar');
        if (f.mensaje_bandeja && !f.en_erp) c5.appendChild(el('div', 'text-muted', f.mensaje_bandeja));
        tr.appendChild(c5);
        tb.appendChild(tr);
      });
      actualizarBoton(raiz);
    });
  }

  function importar(raiz) {
    const ids = Array.from(q(raiz, 'filas').querySelectorAll('input[type=checkbox]:checked')).map((i) => i.value);
    if (!ids.length) return;
    msg(raiz, 'Cargando ' + ids.length + ' notas…', 'text-muted');
    Http().post(API + 'importar/', { candidatos: ids }).then((r) => {
      if (!r.ok) { msg(raiz, 'No se cargaron: ' + JSON.stringify(r.data || {}).slice(0, 200), 'text-danger'); return; }
      const res = (r.data && r.data.resumen) || {};
      msg(raiz, 'Resultado: ' + Object.keys(res).map((k) => res[k] + ' ' + (ESTADOS[k] || k)).join(', ') + '.', 'text-success');
      verCandidatos(raiz);
      const refrescar = d.querySelector('[data-vta-nc-refrescar]');
      if (refrescar) refrescar.click();
    });
  }

  function iniciar() {
    const raiz = d.querySelector('[data-vta-ncc]');
    if (!raiz || raiz.dataset.iniciado) return;
    raiz.dataset.iniciado = '1';
    const hoy = new Date();
    q(raiz, 'hasta').value = hoy.toISOString().slice(0, 10);
    q(raiz, 'desde').value = (hoy.getFullYear() - 1) + '-01-01';
    raiz.addEventListener('shown.bs.collapse', () => { if (!q(raiz, 'buzones').children.length) cargarBuzones(raiz); });
    q(raiz, 'buscar').addEventListener('click', () => buscar(raiz));
    q(raiz, 'ver').addEventListener('click', () => verCandidatos(raiz));
    q(raiz, 'todas').addEventListener('change', () => verCandidatos(raiz));
    q(raiz, 'importar').addEventListener('click', () => importar(raiz));
    q(raiz, 'sel-todas').addEventListener('change', (e) => {
      q(raiz, 'filas').querySelectorAll('input[type=checkbox]').forEach((c) => { c.checked = e.target.checked; });
      actualizarBoton(raiz);
    });
  }

  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar); else iniciar();
  d.addEventListener('htmx:afterSwap', iniciar);
})(window, document);
