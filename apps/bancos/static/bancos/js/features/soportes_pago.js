/**
 * Feature: soportes de pago hallados en el correo (comprobantes, desprendibles) para la conciliacion bancaria.
 * API: GET /api/v1/bancos/soportes-pago/, POST .../escanear/, GET .../<uuid>/sugerencias/,
 *      POST .../<uuid>/vincular/ y .../<uuid>/estado/. Todo texto del servidor se escribe con textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/bancos/soportes-pago/';
  const el = (id) => d.getElementById(id);
  const http = () => w.Sintel && w.Sintel.Core && w.Sintel.Core.Http;
  const cop = (v) => (v === null || v === undefined ? '' : Number(v).toLocaleString('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }));
  const fecha = (v) => (v ? new Date(v).toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '');

  function celda(tr, contenido, clase) {
    const td = d.createElement('td');
    if (clase) td.className = clase;
    td.textContent = contenido == null ? '' : contenido;
    tr.appendChild(td);
    return td;
  }

  function boton(texto, clase, onClick) {
    const b = d.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-sm ' + clase;
    b.textContent = texto;
    b.addEventListener('click', onClick);
    return b;
  }

  function aviso(tipo, mensaje) {
    if (w.notyf && w.notyf[tipo]) w.notyf[tipo](mensaje);
  }

  async function cambiarEstado(s, estado) {
    const r = await http().request('POST', API + s.uuid + '/estado/', { estado });
    if (!r.ok) return aviso('error', 'No se pudo actualizar el soporte.');
    cargar();
  }

  async function vincular(s, btn) {
    btn.disabled = true;
    const r = await http().get(API + s.uuid + '/sugerencias/');
    btn.disabled = false;
    const movs = r.ok && Array.isArray(r.data) ? r.data : [];
    if (!movs.length) return aviso('info', 'No hay un movimiento del extracto con ese monto y fecha. Carga el extracto del mes o revisa el monto.');
    const m = movs[0];
    const descr = fecha(m.fecha) + ' · ' + cop(m.valor) + ' · ' + (m.descripcion || '');
    const ok = w.UIManager && w.UIManager.confirm
      ? await w.UIManager.confirm('Vincular este soporte con el movimiento: ' + descr + '?')
      : true;
    if (!ok) return;
    const v = await http().request('POST', API + s.uuid + '/vincular/', { transaccion: m.uuid });
    if (!v.ok) return aviso('error', 'No se pudo vincular el soporte.');
    aviso('success', 'Soporte vinculado al movimiento.');
    cargar();
  }

  function pintar(items) {
    const cuerpo = el('soportes-cuerpo');
    cuerpo.replaceChildren();
    el('soportes-vacio').classList.toggle('d-none', items.length > 0);
    items.forEach((s) => {
      const tr = d.createElement('tr');
      celda(tr, fecha(s.recibido_en));
      celda(tr, s.clase_display);
      celda(tr, s.sentido === 'ENTRADA' ? 'Nos pagaron' : (s.sentido === 'SALIDA' ? 'Pagamos' : ''));
      celda(tr, s.pagador || s.beneficiario);
      celda(tr, (s.banco || '').replaceAll('_', ' '));
      celda(tr, cop(s.monto), 'text-end');
      celda(tr, s.cuenta_origen_mascara);
      celda(tr, s.cuenta_destino_mascara + (s.cuenta_bancaria_nombre ? ' (' + s.cuenta_bancaria_nombre + ')' : ''));
      celda(tr, s.facturas_referidas || s.referencia);
      celda(tr, s.asunto).title = s.motivo_clasificacion;
      const acc = d.createElement('td');
      acc.className = 'text-nowrap';
      if (s.estado === 'PENDIENTE') {
        const b = boton('Vincular', 'btn-outline-primary me-1', () => vincular(s, b));
        acc.append(b, boton('Ignorar', 'btn-outline-secondary', () => cambiarEstado(s, 'IGNORADO')));
      } else {
        acc.append(boton('Volver a pendiente', 'btn-outline-secondary', () => cambiarEstado(s, 'PENDIENTE')));
      }
      tr.appendChild(acc);
      cuerpo.appendChild(tr);
    });
  }

  async function cargar() {
    if (!el('soportes-cuerpo') || !http()) return;
    const estado = el('soportes-filtro-estado').value;
    const r = await http().get(API + '?page_size=100' + (estado ? '&estado=' + estado : ''));
    if (r.ok && r.data) pintar(r.data.results || r.data);
  }

  async function buscar() {
    const btn = el('soportes-buscar');
    const estado = el('soportes-estado');
    btn.disabled = true;
    let afterUid = null;
    let nuevos = 0;
    let revisados = 0;
    try {
      for (;;) {
        estado.textContent = 'Revisando el correo… ' + revisados + ' correos, ' + nuevos + ' soportes nuevos';
        const r = await http().request('POST', API + 'escanear/', { desde: el('soportes-desde').value, after_uid: afterUid });
        if (!r.ok) {
          const msg = r.data && (r.data.buzon || r.data.detail || r.data.message);
          aviso('error', msg ? String(msg) : 'No se pudo revisar el buzón.');
          break;
        }
        nuevos += r.data.nuevos;
        revisados += r.data.revisados;
        afterUid = r.data.resume_after_uid;
        if (!r.data.has_more || !afterUid) {
          estado.textContent = 'Listo: ' + revisados + ' correos revisados, ' + nuevos + ' soportes nuevos.';
          break;
        }
      }
    } finally {
      btn.disabled = false;
      cargar();
    }
  }

  async function aprenderCuentas() {
    const btn = el('soportes-cuentas');
    btn.disabled = true;
    try {
      const r = await http().request('POST', API + 'aprender-cuentas/', { modo: 'aplicar' });
      if (!r.ok) return aviso('error', 'No se pudieron actualizar las cuentas de los clientes.');
      const props = r.data.propuestas || [];
      const incompletas = props.filter((p) => p.estado === 'INCOMPLETA').length;
      el('soportes-estado').textContent = r.data.creadas + ' cuentas registradas en clientes'
        + (incompletas ? ' · ' + incompletas + ' soportes no traen la cuenta completa (banco, tipo o número); complétala en el cliente.' : '.');
      aviso(r.data.creadas ? 'success' : 'info', r.data.creadas + ' cuentas registradas.');
    } finally {
      btn.disabled = false;
    }
  }

  function init() {
    const b = el('soportes-buscar');
    if (!b || b.dataset.listo) return;
    b.dataset.listo = '1';
    b.addEventListener('click', buscar);
    el('soportes-cuentas').addEventListener('click', aprenderCuentas);
    el('soportes-filtro-estado').addEventListener('change', cargar);
    const tab = el('tab-soportes');
    if (tab) tab.addEventListener('shown.bs.tab', cargar);
  }

  d.addEventListener('DOMContentLoaded', init);
  d.addEventListener('htmx:afterSwap', init);
  init();
})(window, document);
