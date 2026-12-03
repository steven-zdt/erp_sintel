/**
 * Feature: bandeja de correlacion de EGRESOS (debitos del extracto -> pago a proveedores).
 * API: GET  /api/v1/bancos/correlacion-egresos/propuestas/?estado=&aplicacion=   (lista)
 *      GET  .../propuestas/<uuid>/                                              (evidencia + historial)
 *      POST .../propuestas/<uuid>/confirmar|rechazar|revertir/  {motivo}
 *      POST .../propuestas/<uuid>/aplicar|reintentar-aplicacion/  {motivo}      (abona la CxP)
 *      POST /api/v1/bancos/correlacion-egresos/ejecutar/ {modo: 'proponer'}      (actualiza la bandeja)
 * Confirmar no mueve saldos; «Aplicar el pago» abona la cuenta por pagar con la fecha del movimiento, una sola vez.
 * Todo texto del servidor se escribe con textContent.
 */
(function (w, d) {
  'use strict';

  const BASE = '/api/v1/bancos/correlacion-egresos/';
  const API = BASE + 'propuestas/';
  const el = (id) => d.getElementById(id);
  const http = () => w.Sintel && w.Sintel.Core && w.Sintel.Core.Http;
  const cop = (v) => {
    if (v === null || v === undefined || v === '') return '';
    const n = Math.round(Number(v));
    return (n < 0 ? '-$' : '$') + Math.abs(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  };
  const fecha = (v) => (v ? new Date(/^\d{4}-\d{2}-\d{2}$/.test(v) ? v + 'T00:00:00' : v)
    .toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '');
  const fechaHora = (v) => (v ? new Date(v).toLocaleString('es-CO', {
    day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');

  const RESULTADO = {
    VALOR_UNICO: ['erp-badge--ok', 'Valor igual al saldo de una factura'],
    COMBINACION_UNICA: ['erp-badge--info', 'Valor igual a la suma de varias facturas'],
  };
  const ESTADO = {
    PROPUESTA: ['erp-badge--pending', 'Por revisar'],
    CONFIRMADA: ['erp-badge--ok', 'Confirmada'],
    RECHAZADA: ['erp-badge--danger', 'Rechazada'],
    OBSOLETA: ['', 'Obsoleta'],
  };
  const APLICACION = {
    SIN_APLICAR: ['', 'Sin aplicar'],
    PENDIENTE_APLICACION: ['erp-badge--pending', 'Pendiente en Cuentas por Pagar'],
    APLICADA: ['erp-badge--ok', 'Pago aplicado'],
  };
  const ACCION = {
    PROPONER: 'Propuesta del sistema',
    CONFIRMAR: 'Confirmó',
    RECHAZAR: 'Rechazó',
    REVERTIR: 'Revirtió la confirmación',
    APLICAR: 'Aplicó el pago',
    REINTENTAR: 'Reintentó en Cuentas por Pagar',
    OBSOLETAR: 'Quedó obsoleta',
  };
  const BOTONES = ['bancos-egr-confirmar', 'bancos-egr-rechazar', 'bancos-egr-revertir',
    'bancos-egr-aplicar', 'bancos-egr-reintentar'];

  let actual = null;

  function aviso(tipo, mensaje) {
    if (w.notyf && w.notyf[tipo]) w.notyf[tipo](mensaje);
  }

  function nodo(tag, texto, clase) {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto != null) n.textContent = texto;
    return n;
  }

  function badge(mapa, clave) {
    const [clase, texto] = mapa[clave] || ['', clave || ''];
    return nodo('span', texto, 'erp-badge ' + clase);
  }

  function celda(tr, contenido, clase) {
    const td = d.createElement('td');
    if (clase) td.className = clase;
    if (contenido instanceof Node) td.appendChild(contenido);
    else td.textContent = contenido == null ? '' : contenido;
    tr.appendChild(td);
    return td;
  }

  function mensajeError(r, porDefecto) {
    const datos = r && r.data;
    if (!datos) return porDefecto;
    if (typeof datos === 'string') return datos;
    const partes = [];
    Object.keys(datos).forEach((k) => {
      if (k === 'code' || k === 'error') return;
      const v = datos[k];
      partes.push(Array.isArray(v) ? v.join(' ') : (v && typeof v === 'object' ? Object.values(v).join(' ') : String(v)));
    });
    return partes.join(' ') || porDefecto;
  }

  const facturasDe = (p) => (p.asignaciones || []).map((a) => a.numero + ' ' + cop(a.monto)).join(' · ');

  function contador(n) {
    const c = el('bancos-egr-contador');
    if (!c) return;
    c.textContent = n;
    c.classList.toggle('d-none', !n);
  }

  // ------------------------------------------------------------------ lista
  function pintar(filas) {
    const cuerpo = el('bancos-egr-cuerpo');
    cuerpo.replaceChildren();
    el('bancos-egr-vacio').classList.toggle('d-none', filas.length > 0);
    filas.forEach((p) => {
      const tr = d.createElement('tr');
      celda(tr, fecha(p.fecha_movimiento), 'text-nowrap');
      celda(tr, cop(p.valor_movimiento), 'text-end erp-num text-nowrap');
      celda(tr, p.descripcion, 'small');
      celda(tr, badge(RESULTADO, p.resultado));
      celda(tr, p.proveedor_nombre || '—', 'small');
      celda(tr, facturasDe(p) || '—', 'small');
      const est = nodo('div', null, 'd-flex flex-column gap-1 align-items-start');
      est.appendChild(badge(ESTADO, p.estado));
      if (p.estado === 'CONFIRMADA') est.appendChild(badge(APLICACION, p.estado_aplicacion));
      celda(tr, est);
      const b = nodo('button', 'Ver detalle', 'btn btn-sm btn-outline-primary text-nowrap');
      b.type = 'button';
      b.addEventListener('click', () => abrir(p.uuid));
      celda(tr, b, 'text-end');
      cuerpo.appendChild(tr);
    });
  }

  async function cargar() {
    if (!el('bancos-egr-cuerpo') || !http()) return;
    const estado = el('bancos-egr-estado').value;
    const aplicacion = el('bancos-egr-aplicacion').value;
    const r = await http().get(API + '?page_size=200&estado=' + encodeURIComponent(estado)
      + (aplicacion ? '&aplicacion=' + encodeURIComponent(aplicacion) : ''));
    if (!r.ok || !r.data) {
      el('bancos-egr-aviso').textContent = 'No se pudo cargar la bandeja.';
      return;
    }
    const filas = r.data.results || r.data;
    const total = r.data.count != null ? r.data.count : filas.length;
    pintar(filas);
    el('bancos-egr-aviso').textContent = total + ' propuestas';
    if (estado === 'PROPUESTA' && !aplicacion) contador(total);
  }

  async function proponer() {
    const btn = el('bancos-egr-proponer');
    btn.disabled = true;
    el('bancos-egr-aviso').textContent = 'Revisando los débitos sin aplicar…';
    try {
      const r = await http().request('POST', BASE + 'ejecutar/', { modo: 'proponer' });
      if (!r.ok) {
        el('bancos-egr-aviso').textContent = '';
        return aviso('error', mensajeError(r, 'No se pudieron actualizar las propuestas.'));
      }
      aviso('success', 'Propuestas actualizadas: ' + (r.data.creadas || 0) + ' nuevas, '
        + (r.data.actualizadas || 0) + ' sin cambio, ' + (r.data.obsoletas || 0) + ' obsoletas.');
    } finally {
      btn.disabled = false;
      cargar();
    }
  }

  // ------------------------------------------------------------------ detalle
  function seccion(cont, icono, titulo) {
    const h = nodo('p', null, 'erp-section mb-1 mt-3');
    const i = nodo('i', null, 'bi ' + icono);
    i.setAttribute('aria-hidden', 'true');
    h.append(i, d.createTextNode(titulo));
    cont.appendChild(h);
  }

  function datos(cont, pares) {
    const dl = nodo('dl', null, 'row small mb-0');
    pares.filter(([, v]) => v !== null && v !== undefined && v !== '').forEach(([k, v]) => {
      dl.append(nodo('dt', k, 'col-sm-4 text-muted fw-normal'), nodo('dd', v, 'col-sm-8 mb-1'));
    });
    cont.appendChild(dl);
  }

  function tabla(cont, cabeceras, filas, derecha) {
    const wrap = nodo('div', null, 'table-responsive');
    const t = nodo('table', null, 'table table-sm small align-middle mb-1');
    const tr = d.createElement('tr');
    cabeceras.forEach((c, i) => tr.appendChild(nodo('th', c, derecha.includes(i) ? 'text-end' : '')));
    const thead = d.createElement('thead');
    thead.appendChild(tr);
    const tbody = d.createElement('tbody');
    filas.forEach((f) => {
      const fila = d.createElement('tr');
      f.forEach((v, i) => fila.appendChild(nodo('td', v, derecha.includes(i) ? 'text-end erp-num' : '')));
      tbody.appendChild(fila);
    });
    t.append(thead, tbody);
    wrap.appendChild(t);
    cont.appendChild(wrap);
  }

  function pintarDetalle(p) {
    actual = p;
    const ev = p.evidencia || {};
    el('bancos-egr-titulo').textContent = 'Débito del ' + fecha(p.fecha_movimiento) + ' por ' + cop(p.valor_movimiento);
    const sub = el('bancos-egr-subtitulo');
    sub.replaceChildren(badge(RESULTADO, p.resultado), d.createTextNode(' '), badge(ESTADO, p.estado));
    if (p.estado === 'CONFIRMADA') sub.append(d.createTextNode(' '), badge(APLICACION, p.estado_aplicacion));

    const c = el('bancos-egr-cuerpo-detalle');
    c.replaceChildren();

    seccion(c, 'bi-bank', 'Movimiento del extracto');
    datos(c, [
      ['Fecha', fecha(p.fecha_movimiento)],
      ['Valor', cop(p.valor_movimiento)],
      ['Descripción', p.descripcion],
    ]);

    seccion(c, 'bi-receipt', 'Facturas de compra que explican el débito');
    datos(c, [['Proveedor', p.proveedor_nombre]]);
    tabla(c, ['Factura', 'Saldo a pagar'], (p.asignaciones || []).map((a) => [a.numero, cop(a.monto)]), [1]);
    if (ev.criterio) c.appendChild(nodo('p', ev.criterio, 'small text-muted mb-1'));

    seccion(c, 'bi-cash-coin', 'Pago en Cuentas por Pagar');
    if (p.estado === 'CONFIRMADA' && p.estado_aplicacion === 'APLICADA') {
      datos(c, [['Aplicado por', p.aplicado_por_nombre], ['Cuándo', fechaHora(p.aplicado_en)]]);
    } else if (p.estado === 'CONFIRMADA' && p.estado_aplicacion === 'PENDIENTE_APLICACION') {
      c.appendChild(nodo('div', 'El movimiento ya quedó aplicado en Bancos, pero Cuentas por Pagar no registró el '
        + 'abono. Use «Reintentar»: no se vuelve a aplicar el movimiento.', 'alert alert-warning py-2 small mb-1'));
    } else if (p.estado === 'CONFIRMADA') {
      c.appendChild(nodo('p', 'Al aplicar se abona cada factura con la fecha del movimiento (' + fecha(p.fecha_movimiento)
        + ') y el débito queda aplicado en Bancos. Para deshacerlo hay que reversar la aplicación en Bancos.',
      'small text-muted mb-1'));
    } else {
      c.appendChild(nodo('p', 'Primero hay que confirmar la propuesta.', 'small text-muted mb-1'));
    }

    seccion(c, 'bi-clock-history', 'Historial');
    const ul = nodo('ul', null, 'small mb-1');
    (p.historial || []).forEach((e) => {
      ul.appendChild(nodo('li', (ACCION[e.accion] || e.accion) + ' · ' + (e.actor || 'sistema') + ' · '
        + fechaHora(e.cuando) + (e.motivo ? ' · «' + e.motivo + '»' : '')));
    });
    c.appendChild(ul);
    if (p.estado === 'OBSOLETA' && p.motivo_estado) c.appendChild(nodo('p', 'Obsoleta: ' + p.motivo_estado, 'small text-muted'));

    el('bancos-egr-motivo').value = '';
    el('bancos-egr-error').textContent = '';
    const abierta = p.estado === 'PROPUESTA';
    const confirmada = p.estado === 'CONFIRMADA';
    const sinAplicar = p.estado_aplicacion === 'SIN_APLICAR';
    el('bancos-egr-confirmar').classList.toggle('d-none', !abierta);
    el('bancos-egr-rechazar').classList.toggle('d-none', !abierta);
    el('bancos-egr-revertir').classList.toggle('d-none', !confirmada || !sinAplicar);
    el('bancos-egr-aplicar').classList.toggle('d-none', !confirmada || !sinAplicar || !(p.asignaciones || []).length);
    el('bancos-egr-reintentar').classList.toggle('d-none', !confirmada || p.estado_aplicacion !== 'PENDIENTE_APLICACION');
    el('bancos-egr-acciones').classList.toggle('d-none', !(abierta || (confirmada && p.estado_aplicacion !== 'APLICADA')));
  }

  async function abrir(uuid) {
    const r = await http().get(API + uuid + '/');
    if (!r.ok || !r.data) return aviso('error', 'No se pudo abrir la propuesta.');
    pintarDetalle(r.data);
    const oc = w.bootstrap && w.bootstrap.Offcanvas.getOrCreateInstance(el('bancos-egr-detalle'));
    if (oc) oc.show();
  }

  async function revisar(accion, pregunta, exito) {
    if (!actual) return;
    const motivo = el('bancos-egr-motivo').value.trim();
    const err = el('bancos-egr-error');
    err.textContent = '';
    if ((accion === 'rechazar' || accion === 'revertir') && motivo.length < 5) {
      err.textContent = 'Escribe el motivo (al menos 5 caracteres).';
      el('bancos-egr-motivo').focus();
      return;
    }
    const q = typeof pregunta === 'function' ? pregunta() : pregunta;
    if (q && w.UIManager && w.UIManager.confirm && !(await w.UIManager.confirm(q))) return;
    const botones = BOTONES.map(el);
    botones.forEach((b) => { b.disabled = true; });
    try {
      const r = await http().request('POST', API + actual.uuid + '/' + accion + '/', { motivo });
      if (!r.ok) {
        err.textContent = mensajeError(r, 'No se pudo completar la acción.');
        return;
      }
      aviso('success', exito);
      pintarDetalle(r.data);
      cargar();
    } finally {
      botones.forEach((b) => { b.disabled = false; });
    }
  }

  function init() {
    const raiz = el('bancos-egr-vista');
    if (!raiz || raiz.dataset.listo) return;
    raiz.dataset.listo = '1';
    const pill = el('bancos-corr-ver-egresos');
    if (pill) pill.addEventListener('click', cargar);
    el('bancos-egr-estado').addEventListener('change', cargar);
    el('bancos-egr-aplicacion').addEventListener('change', cargar);
    el('bancos-egr-proponer').addEventListener('click', proponer);
    el('bancos-egr-eliminar').addEventListener('click', async () => {
      if (!actual) return;
      if (!(await w.Sintel.Core.Eliminacion.confirmar(API + actual.uuid + '/', 'la propuesta'))) return;
      w.bootstrap?.Offcanvas.getInstance(el('bancos-egr-detalle'))?.hide();
      cargar();
    });
    el('bancos-egr-confirmar').addEventListener('click', () => revisar('confirmar', null, 'Propuesta confirmada.'));
    el('bancos-egr-rechazar').addEventListener('click', () => revisar('rechazar',
      '¿Rechazar esta propuesta? No volverá a aparecer mientras la evidencia sea la misma.', 'Propuesta rechazada.'));
    el('bancos-egr-revertir').addEventListener('click', () => revisar('revertir',
      '¿Revertir la confirmación? La propuesta vuelve a la bandeja.', 'Confirmación revertida.'));
    el('bancos-egr-aplicar').addEventListener('click', () => revisar('aplicar',
      () => '¿Aplicar el pago? Se abonan ' + cop(actual.valor_movimiento) + ' en: ' + facturasDe(actual)
        + ', con la fecha del movimiento. Para deshacerlo hay que reversar la aplicación en Bancos.',
      'Pago aplicado en Cuentas por Pagar.'));
    el('bancos-egr-reintentar').addEventListener('click', () => revisar('reintentar-aplicacion', null,
      'Reintento enviado a Cuentas por Pagar.'));
    // El contador de la pestaña se llena al cargar el modulo.
    if (http()) {
      http().get(API + '?page_size=1').then((r) => { if (r.ok && r.data) contador(r.data.count || 0); });
    }
  }

  d.addEventListener('DOMContentLoaded', init);
  d.addEventListener('htmx:afterSwap', init);
  init();
})(window, document);
