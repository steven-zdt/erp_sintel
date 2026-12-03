/**
 * Feature: bandeja de correlacion de soportes (revision humana de las propuestas del motor).
 * API: GET  /api/v1/bancos/correlacion-pagos/propuestas/?estado=&resultado=   (lista)
 *      GET  .../propuestas/<uuid>/                                          (evidencia + eventos)
 *      POST .../propuestas/<uuid>/confirmar|rechazar|revertir/  {motivo}
 *      POST .../propuestas/<uuid>/aplicar|reintentar-aplicacion/  {motivo}  (Fase 5: pago en Cartera)
 *      POST /api/v1/bancos/correlacion-pagos/ejecutar/ {modo: 'proponer'}  (actualiza la bandeja)
 * Confirmar solo vincula soporte y movimiento; «Aplicar el pago en Cartera» (sobre una confirmada) reparte el
 * cobro en las facturas propuestas por las aplicaciones de Bancos, una sola vez.
 * Todo texto del servidor se escribe con textContent.
 */
(function (w, d) {
  'use strict';

  const BASE = '/api/v1/bancos/correlacion-pagos/';
  const API = BASE + 'propuestas/';
  const el = (id) => d.getElementById(id);
  const http = () => w.Sintel && w.Sintel.Core && w.Sintel.Core.Http;
  // Pesos colombianos sin decimales, con punto de miles.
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
    CLARO_POR_EXTRACTO: ['erp-badge--ok', 'Claro por el extracto'],
    RESUELTO_CON_SOPORTE: ['erp-badge--ok', 'Resuelto con el soporte'],
    REVISION_MANUAL: ['erp-badge--pending', 'Requiere revisión'],
    SOPORTE_YA_USADO_EN_CARTERA: ['erp-badge--danger', 'Ya registrado en Cartera'],
    EXPLICADO_FUERA_DE_CARTERA: ['erp-badge--info', 'Facturas fuera de Cartera'],
  };
  const ESTADO = {
    PROPUESTA: ['erp-badge--pending', 'Por revisar'],
    CONFIRMADA: ['erp-badge--ok', 'Confirmada'],
    RECHAZADA: ['erp-badge--danger', 'Rechazada'],
    OBSOLETA: ['', 'Obsoleta'],
  };
  const MOTIVO_BUZON = {
    SIN_CLIENTE: 'El extracto no dice quién pagó',
    FACTURA_NO_DETERMINADA: 'El extracto no dice qué factura paga',
    VARIAS_FACTURAS: 'El pago cubre varias facturas',
    VALOR_DISTINTO_AL_SALDO: 'El valor no coincide con ningún saldo',
  };
  const ESTADO_FACTURA = {
    OK: 'Cuadra con el saldo',
    ABONO_PARCIAL: 'Abono parcial',
    VALOR_MAYOR_AL_SALDO: 'Valor mayor al saldo',
    YA_PAGADA: 'Ya estaba pagada',
    NO_ES_DEL_CLIENTE: 'No es de este cliente',
    NO_REGISTRADA_EN_ERP: 'No está cargada en el ERP',
    ANTERIOR_AL_CORTE: 'Anterior al corte de saldos',
  };
  const APLICACION = {
    SIN_APLICAR: ['', 'Sin aplicar en Cartera'],
    PENDIENTE_APLICACION: ['erp-badge--pending', 'Pendiente en Cartera'],
    APLICADA: ['erp-badge--ok', 'Pago aplicado'],
  };
  const ACCION = {
    CONFIRMAR: 'Confirmó',
    RECHAZAR: 'Rechazó',
    REVERTIR: 'Revirtió la confirmación',
    APLICAR: 'Aplicó el pago en Cartera',
    REINTENTAR: 'Reintentó en Cartera',
  };
  const BOTONES = ['bancos-corr-confirmar', 'bancos-corr-rechazar', 'bancos-corr-revertir',
    'bancos-corr-aplicar', 'bancos-corr-reintentar'];

  let actual = null;

  function aviso(tipo, mensaje) {
    if (w.notyf && w.notyf[tipo]) w.notyf[tipo](mensaje);
  }

  function badge(mapa, clave) {
    const [clase, texto] = mapa[clave] || ['', clave || ''];
    const s = d.createElement('span');
    s.className = 'erp-badge ' + clase;
    s.textContent = texto;
    return s;
  }

  function celda(tr, contenido, clase) {
    const td = d.createElement('td');
    if (clase) td.className = clase;
    if (contenido instanceof Node) td.appendChild(contenido);
    else td.textContent = contenido == null ? '' : contenido;
    tr.appendChild(td);
    return td;
  }

  function nodo(tag, texto, clase) {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto != null) n.textContent = texto;
    return n;
  }

  function mensajeError(r, porDefecto) {
    const datos = r && r.data;
    if (!datos) return porDefecto;
    if (typeof datos === 'string') return datos;
    const partes = [];
    Object.keys(datos).forEach((k) => {
      if (k === 'code' || k === 'error') return;
      const v = datos[k];
      partes.push(Array.isArray(v) ? v.join(' ') : String(v));
    });
    return partes.join(' ') || porDefecto;
  }

  const facturasDe = (p) => (p.asignaciones || []).map((a) => a.numero + ' ' + cop(a.monto)).join(' · ');

  // ------------------------------------------------------------------ lista
  function pintar(filas) {
    const cuerpo = el('bancos-corr-cuerpo');
    cuerpo.replaceChildren();
    el('bancos-corr-vacio').classList.toggle('d-none', filas.length > 0);
    filas.forEach((p) => {
      const tr = d.createElement('tr');
      celda(tr, fecha(p.movimiento.fecha), 'text-nowrap');
      celda(tr, cop(p.valor_movimiento), 'text-end erp-num text-nowrap');
      celda(tr, p.movimiento.descripcion, 'small');
      celda(tr, badge(RESULTADO, p.resultado)).title = MOTIVO_BUZON[p.motivo_buzon] || '';
      celda(tr, p.cliente ? p.cliente.nombre : '—');
      celda(tr, facturasDe(p) || '—', 'small');
      celda(tr, p.soporte ? (p.soporte.asunto || p.soporte.remitente) : '—', 'small text-truncate')
        .style.maxWidth = '220px';
      const est = d.createElement('div');
      est.className = 'd-flex flex-column gap-1 align-items-start';
      est.appendChild(badge(ESTADO, p.estado));
      if (p.estado === 'CONFIRMADA') est.appendChild(badge(APLICACION, p.estado_aplicacion));
      celda(tr, est);
      const b = nodo('button', 'Ver evidencia', 'btn btn-sm btn-outline-primary text-nowrap');
      b.type = 'button';
      b.addEventListener('click', () => abrir(p.uuid));
      celda(tr, b, 'text-end');
      cuerpo.appendChild(tr);
    });
  }

  async function cargar() {
    if (!el('bancos-corr-cuerpo') || !http()) return;
    const estado = el('bancos-corr-estado').value;
    const resultado = el('bancos-corr-resultado').value;
    const aplicacion = el('bancos-corr-aplicacion').value;
    const r = await http().get(API + '?page_size=200&estado=' + encodeURIComponent(estado)
      + (resultado ? '&resultado=' + encodeURIComponent(resultado) : '')
      + (aplicacion ? '&aplicacion=' + encodeURIComponent(aplicacion) : ''));
    if (!r.ok || !r.data) {
      el('bancos-corr-aviso').textContent = 'No se pudo cargar la bandeja.';
      return;
    }
    const filas = r.data.results || r.data;
    pintar(filas);
    el('bancos-corr-aviso').textContent = (r.data.count != null ? r.data.count : filas.length) + ' propuestas';
    if (estado === 'PROPUESTA' && !resultado && !aplicacion) contador(r.data.count != null ? r.data.count : filas.length);
  }

  function contador(n) {
    const c = el('bancos-corr-contador');
    if (!c) return;
    c.textContent = n;
    c.classList.toggle('d-none', !n);
  }

  async function proponer() {
    const btn = el('bancos-corr-proponer');
    btn.disabled = true;
    el('bancos-corr-aviso').textContent = 'Revisando los abonos sin aplicar…';
    try {
      const r = await http().request('POST', BASE + 'ejecutar/', { modo: 'proponer' });
      if (!r.ok) {
        el('bancos-corr-aviso').textContent = '';
        return aviso('error', mensajeError(r, 'No se pudieron actualizar las propuestas.'));
      }
      const res = r.data.resumen || {};
      aviso('success', 'Propuestas actualizadas: ' + (res.creadas || 0) + ' nuevas, '
        + (res.sin_cambio || 0) + ' sin cambio, ' + (res.obsoletas || 0) + ' obsoletas.');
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

  // Las señales del motor llegan como texto o como {codigo, fuerza, texto}.
  const texto = (x) => (x && typeof x === 'object' ? (x.texto || x.codigo || '') : String(x == null ? '' : x));

  function lista(cont, items, clase) {
    if (!Array.isArray(items) || !items.length) return;
    const ul = nodo('ul', null, 'small mb-1 ' + (clase || ''));
    items.forEach((t) => ul.appendChild(nodo('li', texto(t))));
    cont.appendChild(ul);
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
    const lectura = ev.lectura_con_soporte || ev.lectura_extracto || {};
    el('bancos-corr-titulo').textContent = 'Abono del ' + fecha(p.movimiento.fecha) + ' por ' + cop(p.valor_movimiento);
    const sub = el('bancos-corr-subtitulo');
    sub.replaceChildren(badge(RESULTADO, p.resultado), d.createTextNode(' '), badge(ESTADO, p.estado));
    if (p.estado === 'CONFIRMADA') sub.append(d.createTextNode(' '), badge(APLICACION, p.estado_aplicacion));

    const c = el('bancos-corr-cuerpo-detalle');
    c.replaceChildren();

    if (p.observacion) c.appendChild(nodo('div', p.observacion, 'alert alert-warning py-2 small mb-2'));
    if (p.resultado === 'SOPORTE_YA_USADO_EN_CARTERA') {
      c.appendChild(nodo('div', 'Este soporte ya generó un pago en Cartera desde el correo. Confirmar solo deja el '
        + 'vínculo; no aplique el movimiento a la factura o el pago quedaría doble.', 'alert alert-danger py-2 small mb-2'));
    }

    seccion(c, 'bi-bank', 'Movimiento del extracto');
    datos(c, [
      ['Fecha', fecha(p.movimiento.fecha)],
      ['Valor', cop(p.movimiento.valor)],
      ['Cuenta', p.movimiento.cuenta],
      ['Descripción', p.movimiento.descripcion],
      // Fase 6: la conciliación del banco es otra cosa que el vínculo con el soporte del correo.
      ['Conciliación bancaria', p.movimiento.conciliado ? 'Conciliado (aplicado completo)' : 'Pendiente en Bancos'],
      ['Vínculo con el soporte', p.soporte ? (p.estado === 'CONFIRMADA' ? 'Confirmado' : 'Propuesto, sin confirmar') : 'Sin soporte'],
      ['Por qué se miró el correo', MOTIVO_BUZON[p.motivo_buzon] || (p.motivo_buzon ? p.motivo_buzon : 'No hizo falta')],
    ]);

    seccion(c, 'bi-person-badge', 'Cliente y facturas');
    datos(c, [
      ['Cliente', lectura.cliente ? lectura.cliente.nombre + ' · ' + lectura.cliente.documento : 'Sin identificar'],
      ['Confianza', lectura.confianza],
      ['Diferencia', p.diferencia_valor != null ? cop(p.diferencia_valor) : ''],
    ]);
    if ((p.asignaciones || []).length) {
      tabla(c, ['Factura', 'Valor'], p.asignaciones.map((a) => [a.numero, cop(a.monto)]), [1]);
    } else {
      c.appendChild(nodo('p', 'El sistema no propone facturas para este abono.', 'small text-muted mb-1'));
    }
    lista(c, lectura.razones, 'text-muted');

    const sop = ev.soporte;
    seccion(c, 'bi-envelope-paper', 'Soporte del correo');
    if (p.soporte) {
      datos(c, [
        ['Asunto', p.soporte.asunto],
        ['Remitente', p.soporte.remitente],
        ['Fecha de pago', fecha(p.soporte.fecha_pago)],
        ['Valor', cop(p.soporte.valor)],
        ['Coincidencia', p.banda],
      ]);
      if (sop) {
        const dif = sop.diferencias && !Array.isArray(sop.diferencias) ? sop.diferencias : {};
        datos(c, [
          ['Diferencia de valor', dif.diferencia_valor != null ? cop(dif.diferencia_valor) : ''],
          ['Días entre fechas', dif.dias_entre_fechas != null ? String(dif.dias_entre_fechas) : ''],
        ]);
        lista(c, sop.senales);
        lista(c, sop.contradicciones, 'text-danger');
        if (Array.isArray(sop.diferencias)) lista(c, sop.diferencias, 'text-danger');
        if (sop.ambiguo) c.appendChild(nodo('p', 'Hay otro soporte que también podría explicar este abono.', 'small text-danger mb-1'));
      }
    } else {
      c.appendChild(nodo('p', 'Ningún soporte del correo respalda este abono.', 'small text-muted mb-1'));
    }

    const val = ev.validacion_correo;
    if (val && val.facturas && val.facturas.length) {
      seccion(c, 'bi-list-check', 'Lo que dice el correo');
      tabla(c, ['Factura', 'Valor en el correo', 'Saldo', 'Resultado'],
        val.facturas.map((f) => [f.numero || f.numero_correo, cop(f.valor_correo), cop(f.saldo),
          ESTADO_FACTURA[f.estado] || f.estado]), [1, 2]);
      lista(c, val.diferencias, 'text-danger');
    }

    if (p.estado === 'CONFIRMADA') {
      seccion(c, 'bi-cash-coin', 'Pago en Cartera');
      if (p.estado_aplicacion === 'APLICADA' || p.estado_aplicacion === 'PENDIENTE_APLICACION') {
        const nombres = {};
        (p.asignaciones || []).forEach((a) => { nombres[a.factura_uuid] = a.numero; });
        tabla(c, ['Factura', 'Aplicado', 'Fecha del cobro'], (p.aplicaciones || []).map((a) => [
          nombres[a.factura_uuid] || '—', cop(a.monto), fecha(a.fecha)]), [1]);
        datos(c, [['Aplicado por', p.aplicado_por], ['Cuándo', fechaHora(p.aplicado_en)]]);
        if (p.estado_aplicacion === 'PENDIENTE_APLICACION') {
          c.appendChild(nodo('div', 'El movimiento ya quedó aplicado en Bancos, pero Cartera no registró el abono. '
            + 'Use «Reintentar en Cartera»: no se vuelve a aplicar el movimiento.', 'alert alert-warning py-2 small mb-1'));
        }
      } else if ((p.asignaciones || []).length) {
        c.appendChild(nodo('p', 'Al aplicar se registra el cobro del ' + fecha(p.movimiento.fecha) + ' en las facturas '
          + 'de arriba (' + facturasDe(p) + ') y el movimiento queda aplicado en Bancos.', 'small text-muted mb-1'));
      } else {
        c.appendChild(nodo('p', 'No hay facturas de Cartera donde aplicar este cobro.', 'small text-muted mb-1'));
      }
    }

    seccion(c, 'bi-clock-history', 'Historial');
    const hist = [];
    hist.push('Propuesta del sistema (reglas ' + p.reglas_version + ') · ' + fechaHora(p.created_at));
    (p.eventos || []).forEach((e) => {
      hist.push((ACCION[e.accion] || e.accion) + ' · ' + (e.actor || 'sin usuario') + ' · ' + fechaHora(e.created_at)
        + (e.motivo ? ' · «' + e.motivo + '»' : ''));
    });
    if (p.estado === 'OBSOLETA' && p.motivo_estado) hist.push('Obsoleta: ' + p.motivo_estado);
    lista(c, hist);

    el('bancos-corr-motivo').value = '';
    el('bancos-corr-error').textContent = '';
    const abierta = p.estado === 'PROPUESTA';
    el('bancos-corr-confirmar').classList.toggle('d-none', !abierta);
    el('bancos-corr-rechazar').classList.toggle('d-none', !abierta);
    const confirmada = p.estado === 'CONFIRMADA';
    const sinAplicar = p.estado_aplicacion === 'SIN_APLICAR';
    // Con el pago ya aplicado, revertir exige reversar antes las aplicaciones en Bancos.
    el('bancos-corr-revertir').classList.toggle('d-none', !confirmada || !sinAplicar);
    el('bancos-corr-aplicar').classList.toggle('d-none',
      !confirmada || !sinAplicar || !(p.asignaciones || []).length);
    el('bancos-corr-reintentar').classList.toggle('d-none',
      !confirmada || p.estado_aplicacion !== 'PENDIENTE_APLICACION');
    const conAcciones = abierta || (confirmada && p.estado_aplicacion !== 'APLICADA');
    el('bancos-corr-acciones').classList.toggle('d-none', !conAcciones);
  }

  async function abrir(uuid) {
    const r = await http().get(API + uuid + '/');
    if (!r.ok || !r.data) return aviso('error', 'No se pudo abrir la propuesta.');
    pintarDetalle(r.data);
    const oc = w.bootstrap && w.bootstrap.Offcanvas.getOrCreateInstance(el('bancos-corr-detalle'));
    if (oc) oc.show();
  }

  async function revisar(accion, pregunta, exito) {
    if (!actual) return;
    const motivo = el('bancos-corr-motivo').value.trim();
    const err = el('bancos-corr-error');
    err.textContent = '';
    if ((accion === 'rechazar' || accion === 'revertir') && motivo.length < 5) {
      err.textContent = 'Escribe el motivo (al menos 5 caracteres).';
      el('bancos-corr-motivo').focus();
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
    const tab = el('tab-correlacion');
    if (!tab || tab.dataset.listo) return;
    tab.dataset.listo = '1';
    tab.addEventListener('shown.bs.tab', cargar);
    el('bancos-corr-estado').addEventListener('change', cargar);
    el('bancos-corr-resultado').addEventListener('change', cargar);
    el('bancos-corr-aplicacion').addEventListener('change', cargar);
    el('bancos-corr-proponer').addEventListener('click', proponer);
    el('bancos-corr-eliminar').addEventListener('click', async () => {
      if (!actual) return;
      if (!(await w.Sintel.Core.Eliminacion.confirmar(API + actual.uuid + '/', 'la propuesta'))) return;
      w.bootstrap?.Offcanvas.getInstance(el('bancos-corr-detalle'))?.hide();
      cargar();
    });
    el('bancos-corr-confirmar').addEventListener('click', () => revisar('confirmar', null, 'Vínculo confirmado.'));
    el('bancos-corr-rechazar').addEventListener('click', () => revisar('rechazar',
      '¿Rechazar esta propuesta? No volverá a aparecer mientras la evidencia sea la misma.', 'Propuesta rechazada.'));
    el('bancos-corr-revertir').addEventListener('click', () => revisar('revertir',
      '¿Revertir la confirmación? El soporte se desvincula y la propuesta vuelve a la bandeja.', 'Confirmación revertida.'));
    el('bancos-corr-aplicar').addEventListener('click', () => revisar('aplicar',
      () => '¿Aplicar el pago en Cartera? Se registra el cobro de ' + cop(actual.valor_movimiento) + ' en: '
        + facturasDe(actual) + '. Para deshacerlo hay que reversar las aplicaciones en Bancos.',
      'Pago aplicado en Cartera.'));
    el('bancos-corr-reintentar').addEventListener('click', () => revisar('reintentar-aplicacion', null,
      'Reintento enviado a Cartera.'));
    // El contador de la pestaña se llena al cargar el modulo, sin esperar a abrirla.
    if (http()) {
      http().get(API + '?page_size=1').then((r) => { if (r.ok && r.data) contador(r.data.count || 0); });
    }
  }

  d.addEventListener('DOMContentLoaded', init);
  d.addEventListener('htmx:afterSwap', init);
  init();
})(window, document);
