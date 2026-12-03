/**
 * Feature: soportes de pago hallados en el correo (comprobantes, desprendibles) para la conciliacion bancaria.
 * API: GET /api/v1/bancos/soportes-pago/ (?cliente= filtra y trae la asociacion), POST .../escanear/
 *      ({desde, after_uid, buzon}: con 2+ buzones activos, `buzon` es obligatorio -- ver #soportes-filtro-buzon,
 *      cargado de GET /api/v1/empresas/mail-inbox-config/?is_active=true),
 *      GET .../<uuid>/sugerencias/, POST .../<uuid>/vincular/ y .../<uuid>/estado/,
 *      GET .../auditoria-cliente/ (+ exportar/), POST .../auditoria-cliente/confirmar/.
 *      Todo texto del servidor se escribe con textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/bancos/soportes-pago/';
  const el = (id) => d.getElementById(id);
  const http = () => w.Sintel && w.Sintel.Core && w.Sintel.Core.Http;
  const cop = (v) => (v === null || v === undefined ? '' : Number(v).toLocaleString('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }));
  // Una fecha sin hora (AAAA-MM-DD) se lee en hora local: con new Date('2026-01-20') saldria el dia anterior.
  const fecha = (v) => (v ? new Date(/^\d{4}-\d{2}-\d{2}$/.test(v) ? v + 'T00:00:00' : v)
    .toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '');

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

  async function eliminar(s) {
    if (await w.Sintel.Core.Eliminacion.confirmar(API + s.uuid + '/', 'el soporte')) cargar();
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
      const asoc = s.asociacion_cliente;
      const fact = asoc && asoc.facturas && asoc.facturas.length
        ? asoc.facturas.map((f) => f.numero).join(', ') + (asoc.estado === 'CONFIRMADA' ? '' : ' (propuesta)')
        : (s.facturas_referidas || s.referencia);
      celda(tr, fact);
      celda(tr, s.asunto).title = s.motivo_clasificacion;
      const acc = d.createElement('td');
      acc.className = 'text-nowrap';
      if (s.estado === 'PENDIENTE') {
        const b = boton('Vincular', 'btn-outline-primary me-1', () => vincular(s, b));
        acc.append(b, boton('Ignorar', 'btn-outline-secondary', () => cambiarEstado(s, 'IGNORADO')));
      } else {
        acc.append(boton('Volver a pendiente', 'btn-outline-secondary', () => cambiarEstado(s, 'PENDIENTE')));
      }
      const borrar = boton('', 'btn-outline-danger ms-1 solo-admin', () => eliminar(s));
      borrar.title = 'Eliminar';
      borrar.setAttribute('aria-label', 'Eliminar soporte');
      const icono = d.createElement('i');
      icono.className = 'bi bi-trash';
      borrar.appendChild(icono);
      acc.append(borrar);
      tr.appendChild(acc);
      cuerpo.appendChild(tr);
    });
  }

  async function cargar() {
    if (!el('soportes-cuerpo') || !http()) return;
    const estado = el('soportes-filtro-estado').value;
    const cliente = el('soportes-filtro-cliente').value;
    const r = await http().get(API + '?page_size=100' + (estado ? '&estado=' + estado : '')
      + (cliente ? '&cliente=' + encodeURIComponent(cliente) : ''));
    if (r.ok && r.data) pintar(r.data.results || r.data);
  }

  // ------------------------------------------------------------ buzon a inspeccionar
  async function cargarBuzones() {
    const sel = el('soportes-filtro-buzon');
    if (!sel || sel.dataset.cargado) return;
    sel.dataset.cargado = '1';
    const r = await http().get('/api/v1/empresas/mail-inbox-config/?is_active=true&page_size=50');
    const lista = (r.ok && r.data ? (r.data.results || r.data) : [])
      .slice()
      .sort((a, b) => (a.nombre || '').localeCompare(b.nombre || ''));
    sel.replaceChildren();
    if (!lista.length) {
      sel.appendChild(new Option('Sin buzones activos', ''));
      sel.disabled = true;
      return;
    }
    let recordado = '';
    try { recordado = w.localStorage.getItem('bancos_soportes_buzon') || ''; } catch (e) { /* almacenamiento no disponible */ }
    const hayRecordado = lista.some((c) => c.uuid === recordado);
    if (lista.length > 1 && !hayRecordado) sel.appendChild(new Option('Elige un buzón…', ''));
    lista.forEach((c) => sel.appendChild(new Option(c.nombre + ' · ' + c.email_address, c.uuid)));
    if (hayRecordado) sel.value = recordado;
  }

  // ------------------------------------------------------------ auditoria de cobros por cliente
  async function cargarClientes() {
    const sel = el('soportes-filtro-cliente');
    if (!sel || sel.dataset.cargado) return;
    sel.dataset.cargado = '1';
    const r = await http().get('/api/v1/clientes/?page_size=200&ordering=razon_social');
    const lista = r.ok && r.data ? (r.data.results || r.data) : [];
    lista.forEach((c) => {
      const o = d.createElement('option');
      o.value = c.uuid;
      o.textContent = c.razon_social + (c.numero_documento ? ' · ' + c.numero_documento : '');
      sel.appendChild(o);
    });
  }

  function cambioCliente() {
    const cliente = el('soportes-filtro-cliente').value;
    el('soportes-auditar').classList.toggle('d-none', !cliente);
    const exp = el('soportes-exportar');
    exp.classList.toggle('d-none', !cliente);
    exp.href = cliente ? API + 'auditoria-cliente/exportar/?cliente=' + encodeURIComponent(cliente) : '#';
    el('soportes-auditoria').classList.add('d-none');
    cargar();
  }

  function kpi(titulo, valor, sub, clase) {
    const div = d.createElement('div');
    div.className = 'erp-kpi ' + (clase || 'erp-kpi--info');
    const cuerpo = d.createElement('div');
    cuerpo.className = 'erp-kpi__body';
    [['erp-kpi__label', titulo], ['erp-kpi__value erp-num', valor], ['erp-kpi__sub', sub]].forEach(([c, t]) => {
      const x = d.createElement('div');
      x.className = c;
      x.textContent = t;
      cuerpo.appendChild(x);
    });
    div.appendChild(cuerpo);
    return div;
  }

  async function confirmar(cliente, p, btn) {
    const lista = p.facturas.map((f) => f.numero + ' ' + cop(f.valor)).join(', ');
    const ok = w.UIManager && w.UIManager.confirm
      ? await w.UIManager.confirm('¿Registrar el pago del ' + fecha(p.fecha) + ' por ' + cop(p.valor) + ' en: ' + lista + '? Queda aplicado en Bancos y abonado en Cartera.')
      : true;
    if (!ok) return;
    btn.disabled = true;
    const r = await http().request('POST', API + 'auditoria-cliente/confirmar/', {
      cliente,
      transaccion_uuid: p.transaccion_uuid,
      soporte_uuid: p.soporte ? p.soporte.uuid : null,
      asignaciones: p.facturas.map((f) => ({ factura_uuid: f.uuid, monto: f.valor })),
    });
    btn.disabled = false;
    if (!r.ok) {
      const det = r.data && (r.data.asignaciones || r.data.detail || r.data.monto_aplicado);
      return aviso('error', det ? String(det) : 'No se pudo registrar la asociación.');
    }
    aviso('success', 'Pago registrado en sus facturas.');
    auditar();
  }

  async function auditar() {
    const cliente = el('soportes-filtro-cliente').value;
    if (!cliente) return;
    const btn = el('soportes-auditar');
    btn.disabled = true;
    const r = await http().get(API + 'auditoria-cliente/?cliente=' + encodeURIComponent(cliente));
    btn.disabled = false;
    if (!r.ok || !r.data) return aviso('error', 'No se pudo armar la auditoría del cliente.');
    const a = r.data;
    const res = a.resumen;
    el('soportes-aud-resumen').replaceChildren(
      kpi('Facturado', cop(res.facturado), res.facturas_emitidas + ' facturas válidas'),
      kpi('Recibido', cop(res.cobrado), res.pagos + ' pagos del extracto', 'erp-kpi--ok'),
      kpi('Retenciones sin certificar', cop(res.descontado_retenciones_probables),
        res.facturas_con_retencion_probable + ' facturas' + (res.retencion_habitual ? ' · ' + res.retencion_habitual : ''), 'erp-kpi--pending'),
      kpi('Descuento sin explicar', cop(res.descontado_sin_explicar), res.facturas_con_descuento_sin_explicar + ' facturas',
        Number(res.descontado_sin_explicar) > 0 ? 'erp-kpi--danger' : 'erp-kpi--info'),
      kpi('Saldo pendiente', cop(res.saldo_pendiente),
        res.facturas_sin_pago + ' sin pago · ' + res.facturas_pago_parcial + ' con pago parcial', 'erp-kpi--danger'),
    );
    const alertas = el('soportes-aud-alertas');
    alertas.replaceChildren();
    if (res.pagos_sin_asociar) {
      const al = d.createElement('div');
      al.className = 'alert alert-warning py-2 small';
      al.textContent = res.pagos_sin_asociar + ' pago(s) por ' + cop(res.valor_sin_asociar)
        + ' no corresponden a ninguna factura cargada en el ERP. Revisa el criterio en la tabla de pagos.';
      alertas.appendChild(al);
    }

    const cuerpoP = el('soportes-aud-pagos');
    cuerpoP.replaceChildren();
    a.pagos.forEach((p) => {
      const tr = d.createElement('tr');
      celda(tr, fecha(p.fecha));
      celda(tr, cop(p.valor), 'text-end');
      celda(tr, (p.banco || '').replaceAll('_', ' ') + ' ' + p.cuenta);
      celda(tr, p.facturas.map((f) => f.numero + ' ' + cop(f.valor)).join(' · ') || '—');
      const txt = { CONFIRMADA: 'Registrada', PROPUESTA: 'Propuesta', SIN_ASOCIAR: 'Sin asociar' }[p.estado];
      celda(tr, txt).title = p.razon;
      const sop = p.soporte;
      celda(tr, sop ? (sop.archivo || 'cuerpo del correo') + (sop.pagador ? ' · ' + sop.pagador : '') : '—');
      const acc = d.createElement('td');
      if (p.estado === 'PROPUESTA' && p.facturas.length) {
        const b = boton('Confirmar', 'btn-outline-primary', () => confirmar(cliente, p, b));
        acc.appendChild(b);
      }
      tr.appendChild(acc);
      cuerpoP.appendChild(tr);
    });

    const cuerpoF = el('soportes-aud-facturas');
    cuerpoF.replaceChildren();
    a.facturas.forEach((f) => {
      const tr = d.createElement('tr');
      celda(tr, f.numero + (f.nota_credito_numero ? ' (NC ' + f.nota_credito_numero + ')' : ''));
      celda(tr, fecha(f.fecha));
      celda(tr, cop(f.total), 'text-end');
      celda(tr, cop(Number(f.pagado_confirmado) + Number(f.pagado_propuesto)), 'text-end');
      celda(tr, cop(f.diferencia), 'text-end');
      const sit = celda(tr, f.situacion);
      if (/sin explicar|Sin pago|parcial/.test(f.situacion)) sit.className = 'text-danger fw-semibold';
      else if (/retencion/.test(f.situacion)) sit.className = 'text-warning-emphasis';
      celda(tr, f.explicacion);
      cuerpoF.appendChild(tr);
    });
    el('soportes-auditoria').classList.remove('d-none');
  }

  async function buscar() {
    const btn = el('soportes-buscar');
    const estado = el('soportes-estado');
    const buzonSel = el('soportes-filtro-buzon');
    const buzon = buzonSel ? buzonSel.value : '';
    if (buzonSel && !buzonSel.disabled && !buzon) {
      aviso('error', 'Elige el buzón a inspeccionar.');
      return;
    }
    try { if (buzon) w.localStorage.setItem('bancos_soportes_buzon', buzon); } catch (e) { /* almacenamiento no disponible */ }
    btn.disabled = true;
    let afterUid = null;
    let nuevos = 0;
    let revisados = 0;
    let buzonEmail = '';
    try {
      for (;;) {
        estado.textContent = 'Revisando el correo… ' + revisados + ' correos, ' + nuevos + ' soportes nuevos';
        const r = await http().request('POST', API + 'escanear/', {
          desde: el('soportes-desde').value,
          after_uid: afterUid,
          buzon: buzon || undefined,
        });
        if (!r.ok) {
          const msg = r.data && (r.data.buzon || r.data.detail || r.data.message);
          aviso('error', msg ? String(msg) : 'No se pudo revisar el buzón.');
          break;
        }
        nuevos += r.data.nuevos;
        revisados += r.data.revisados;
        buzonEmail = r.data.buzon || buzonEmail;
        afterUid = r.data.resume_after_uid;
        if (!r.data.has_more || !afterUid) {
          estado.textContent = 'Listo: ' + revisados + ' correos nuevos revisados, ' + nuevos + ' soportes nuevos'
            + (buzonEmail ? ' en ' + buzonEmail : '') + '.';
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
    el('soportes-filtro-cliente').addEventListener('change', cambioCliente);
    el('soportes-auditar').addEventListener('click', auditar);
    const tab = el('tab-soportes');
    if (tab) tab.addEventListener('shown.bs.tab', () => { cargarBuzones(); cargarClientes(); cargar(); });
  }

  d.addEventListener('DOMContentLoaded', init);
  d.addEventListener('htmx:afterSwap', init);
  init();
})(window, document);
