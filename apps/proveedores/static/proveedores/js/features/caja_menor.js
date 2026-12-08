/**
 * caja_menor.js - Caja Menor dentro de Cuentas por pagar (D-P7).
 * Fondo mensual: resumen, egresos con soporte, aprobacion (ADMIN), reposicion y cierre con arqueo.
 * La logica y los permisos viven en el servidor; aqui solo se muestran/ocultan acciones segun el rol.
 * Todo texto del servidor entra por textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/proveedores/caja-menor/';
  const ESTADO = {
    PENDIENTE: ['erp-badge--pending', 'Por aprobar'],
    APROBADO: ['erp-badge--ok', 'Aprobado'],
    RECHAZADO: ['erp-badge--danger', 'Rechazado'],
    ANULADO: ['erp-badge--danger', 'Anulado']
  };
  const SOPORTE = {
    FACTURA: 'Factura',
    DOCUMENTO_EQUIVALENTE: 'Doc. equivalente',
    RECIBO: 'Recibo',
    OTRO: 'Otro'
  };

  let fondos = [];
  let actual = null; // detalle del fondo elegido
  let accionMotivo = null; // {url, texto, boton}

  const $ = (sel, raiz) => (raiz || d).querySelector(sel);
  const vista = () => $('#cmj-vista');
  const rol = () => (vista() && vista().dataset.rol) || '';
  const esAdmin = () => rol() === 'ADMIN';
  const csrf = () => w.Sintel?.CSRFToken || d.querySelector('[name=csrfmiddlewaretoken]')?.value || '';
  const COP = (v) => '$' + Math.round(Number(v) || 0).toLocaleString('es-CO');
  const num = (v) => Number(v) || 0;

  function fmtFecha(iso) {
    if (!iso) return '—';
    const [a, m, dd] = String(iso).slice(0, 10).split('-');
    return dd && m && a ? `${dd}/${m}/${a}` : String(iso);
  }
  function nombreMes(iso) {
    const f = new Date(String(iso).slice(0, 10) + 'T00:00:00Z');
    return f.toLocaleDateString('es-CO', { month: 'long', year: 'numeric', timeZone: 'UTC' });
  }
  function el(tag, opciones, hijos) {
    const o = opciones || {};
    const n = d.createElement(tag);
    if (o.clase) n.className = o.clase;
    if (o.texto != null) n.textContent = o.texto;
    Object.entries(o.attrs || {}).forEach(([k, v]) => n.setAttribute(k, v));
    (hijos || []).forEach((h) => h && n.appendChild(h));
    return n;
  }
  function aviso(texto, ok) {
    if (w.UIManager?.[ok ? 'notifySuccess' : 'notifyError']) w.UIManager[ok ? 'notifySuccess' : 'notifyError'](texto);
  }
  function textoError(data, respaldo) {
    if (!data) return respaldo;
    if (typeof data === 'string') return data;
    if (data.detail) return textoError(data.detail, respaldo);
    const partes = [];
    Object.keys(data).forEach((k) => {
      if (k === 'code' || k === 'detail_code') return;
      const v = data[k];
      partes.push(Array.isArray(v) ? v.join(' ') : (v && typeof v === 'object' ? Object.values(v).join(' ') : String(v)));
    });
    return partes.join(' ') || respaldo;
  }
  async function llamar(metodo, url, cuerpo) {
    const r = await fetch(url, {
      method: metodo,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrf() },
      body: cuerpo ? JSON.stringify(cuerpo) : undefined
    });
    const data = await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, data };
  }

  // ------------------------------------------------------------------ carga y pintado
  async function cargarFondos(elegir) {
    const res = await llamar('GET', API + 'fondos/');
    if (!res.ok) {
      mostrarAviso(textoError(res.data, 'No se pudo cargar la caja menor.'));
      return;
    }
    fondos = Array.isArray(res.data) ? res.data : (res.data.results || []);
    const sel = $('#cmj-mes');
    sel.replaceChildren();
    const hoy = new Date();
    const mesActual = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, '0')}-01`;
    if (esAdmin() && !fondos.some((f) => f.periodo === mesActual)) {
      sel.appendChild(el('option', { texto: `${nombreMes(mesActual)} — sin abrir`, attrs: { value: 'nuevo' } }));
    }
    fondos.forEach((f) => sel.appendChild(el('option', {
      texto: `${nombreMes(f.periodo)}${f.estado === 'CERRADO' ? ' (cerrado)' : ''}`,
      attrs: { value: f.uuid }
    })));
    if (!sel.options.length) {
      sel.appendChild(el('option', { texto: 'Sin fondos', attrs: { value: '' } }));
    }
    const objetivo = elegir && [...sel.options].some((o) => o.value === elegir) ? elegir : sel.options[0].value;
    sel.value = objetivo;
    await cargarDetalle();
  }

  function mostrarAviso(texto) {
    const a = $('#cmj-aviso');
    a.textContent = texto || '';
    a.classList.toggle('d-none', !texto);
  }

  async function cargarDetalle() {
    const uuid = $('#cmj-mes').value;
    actual = null;
    if (!uuid || uuid === 'nuevo') {
      pintar();
      return;
    }
    const res = await llamar('GET', `${API}fondos/${uuid}/`);
    if (!res.ok) {
      mostrarAviso(textoError(res.data, 'No se pudo cargar el fondo.'));
      return;
    }
    actual = res.data;
    pintar();
  }

  function tarjeta(clase, icono, titulo, valor, sub) {
    return el('div', { clase: 'erp-kpi ' + clase, attrs: { role: 'group', 'aria-label': titulo } }, [
      el('span', { clase: 'erp-kpi__icon' }, [el('i', { clase: 'bi ' + icono })]),
      el('div', { clase: 'erp-kpi__body' }, [
        el('div', { clase: 'erp-kpi__label', texto: titulo }),
        el('div', { clase: 'erp-kpi__value erp-num', texto: valor }),
        el('div', { clase: 'erp-kpi__sub', texto: sub })
      ])
    ]);
  }

  function pintar() {
    const f = actual;
    const kpis = $('#cmj-kpis');
    const cuerpo = $('#cmj-egresos');
    kpis.replaceChildren();
    cuerpo.replaceChildren();
    $('#cmj-reposiciones-panel').classList.add('d-none');
    const abierto = !!f && f.estado === 'ABIERTO';
    const mostrar = (id, si) => $(id).classList.toggle('d-none', !si);
    mostrar('#cmj-btn-egreso', abierto);
    mostrar('#cmj-btn-reponer', abierto && esAdmin());
    mostrar('#cmj-btn-cerrar', abierto && esAdmin());
    mostrar('#cmj-btn-abrir', !f && esAdmin() && $('#cmj-mes').value === 'nuevo');
    mostrar('#cmj-btn-eliminar-fondo', !!f && esAdmin());

    if (!f) {
      mostrarAviso(esAdmin()
        ? 'Todavía no hay fondo este mes. Ábrelo con el monto que defina la empresa.'
        : 'Todavía no hay un fondo de caja menor abierto. Pídele a un administrador que lo abra.');
      cuerpo.appendChild(filaVacia('Sin movimientos.'));
      return;
    }
    mostrarAviso(f.estado === 'CERRADO'
      ? `Mes cerrado el ${fmtFecha(f.cerrado_at)}. Efectivo contado ${COP(f.efectivo_contado)}`
        + (num(f.diferencia) !== 0 ? ` (diferencia ${COP(f.diferencia)}: ${f.explicacion_diferencia})` : '.')
      : '');
    const r = f.resumen;
    kpis.appendChild(el('div', { clase: 'erp-kpi-grid erp-kpi-grid--compact', attrs: { style: '--erp-kpi-min:170px;' } }, [
      tarjeta(num(r.disponible) <= 0 ? 'erp-kpi--danger' : 'erp-kpi--ok', 'bi-cash-stack', 'Disponible', COP(r.disponible),
        `de ${COP(r.monto_asignado)} · custodio ${f.custodio}`),
      tarjeta('erp-kpi--info', 'bi-receipt', 'Gastado', COP(r.egresos_aprobados), 'Egresos aprobados'),
      tarjeta(num(r.egresos_pendientes) > 0 ? 'erp-kpi--pending' : 'erp-kpi--info', 'bi-hourglass-split',
        'Por aprobar', COP(r.egresos_pendientes), 'Reservan saldo'),
      tarjeta('erp-kpi--info', 'bi-arrow-repeat', 'Por reponer', COP(r.por_reponer),
        f.tope_egreso ? `Tope por egreso ${COP(f.tope_egreso)}` : 'Sin tope por egreso')
    ]));

    if (!f.egresos.length) cuerpo.appendChild(filaVacia('Sin egresos este mes.'));
    f.egresos.forEach((e) => cuerpo.appendChild(filaEgreso(e, abierto)));

    const repos = $('#cmj-reposiciones');
    repos.replaceChildren();
    f.reposiciones.forEach((p) => {
      const fila = el('li', {
        texto: `${fmtFecha(p.fecha)} · ${COP(p.valor)}${p.nota ? ' · ' + p.nota : ''} · ${p.registrado_por}`
      });
      if (esAdmin()) {
        fila.appendChild(botonBorrar('ms-2', () => eliminar(`reposiciones/${p.uuid}/`, 'la reposición')));
      }
      repos.appendChild(fila);
    });
    $('#cmj-reposiciones-panel').classList.toggle('d-none', !f.reposiciones.length);
  }

  function filaVacia(texto) {
    const td = el('td', { texto, clase: 'text-muted text-center py-4', attrs: { colspan: '6' } });
    return el('tr', {}, [td]);
  }

  function boton(texto, clase, icono, fn) {
    const b = el('button', { clase: 'btn btn-sm ' + clase, attrs: { type: 'button' } }, [
      el('i', { clase: 'bi ' + icono + ' me-1' }), d.createTextNode(texto)
    ]);
    b.addEventListener('click', fn);
    return b;
  }

  function botonBorrar(clase, fn) {
    const b = el('button', {
      clase: 'btn btn-sm btn-outline-danger ' + clase,
      attrs: { type: 'button', title: 'Eliminar', 'aria-label': 'Eliminar' }
    }, [el('i', { clase: 'bi bi-trash' })]);
    b.addEventListener('click', fn);
    return b;
  }

  async function eliminar(ruta, nombre, elegir) {
    if (!(await w.Sintel.Core.Eliminacion.confirmar(API + ruta, nombre))) return;
    await cargarFondos(elegir === undefined ? actual && actual.uuid : elegir);
  }

  function filaEgreso(e, fondoAbierto) {
    const [claseBadge, textoBadge] = ESTADO[e.estado] || ['erp-badge--info', e.estado];
    // Dos juegos de botones: en movil van dentro de la celda del beneficiario (la columna Acciones no cabe en 390 px).
    const armarAcciones = (clase) => {
      const acciones = el('div', { clase });
      if (esAdmin() && e.estado === 'PENDIENTE' && fondoAbierto) {
        acciones.appendChild(boton('Aprobar', 'btn-outline-success', 'bi-check-lg', () => aprobar(e)));
        acciones.appendChild(boton('Rechazar', 'btn-outline-danger', 'bi-x-lg', () => pedirMotivo(e, 'rechazar')));
      }
      if (esAdmin() && e.estado === 'APROBADO' && fondoAbierto) {
        acciones.appendChild(boton('Anular', 'btn-outline-danger', 'bi-arrow-counterclockwise', () => pedirMotivo(e, 'anular')));
      }
      if (esAdmin()) {
        acciones.appendChild(botonBorrar('', () => eliminar(`egresos/${e.uuid}/`, 'el egreso')));
      }
      return acciones;
    };
    const soporte = `${SOPORTE[e.soporte_tipo] || e.soporte_tipo} ${e.soporte_referencia}`;
    const detalle = [e.concepto];
    if (e.factura) detalle.push(`Paga la factura ${e.factura}`);
    if (e.categoria) detalle.push(e.categoria);
    if (e.motivo) detalle.push(`Motivo: ${e.motivo}`);
    return el('tr', {}, [
      el('td', { texto: fmtFecha(e.fecha), clase: 'text-nowrap' }),
      el('td', {}, [
        el('div', { texto: e.beneficiario, clase: 'fw-semibold' }),
        el('div', { texto: detalle.join(' · '), clase: 'small text-muted' }),
        el('div', { texto: `Registró ${e.registrado_por}`, clase: 'small text-muted' }),
        el('div', { texto: soporte, clase: 'small d-md-none' }),
        armarAcciones('d-flex gap-1 flex-wrap mt-1 d-md-none')
      ]),
      el('td', { texto: soporte, clase: 'small d-none d-md-table-cell' }),
      el('td', { texto: COP(e.valor), clase: 'text-end erp-num' }),
      el('td', {}, [el('span', { clase: 'erp-badge ' + claseBadge, texto: textoBadge })]),
      el('td', { clase: 'd-none d-md-table-cell' }, [armarAcciones('d-flex justify-content-end gap-1 flex-wrap')])
    ]);
  }

  // ------------------------------------------------------------------ acciones sobre egresos
  async function aprobar(e) {
    const res = await llamar('POST', `${API}egresos/${e.uuid}/aprobar/`);
    if (!res.ok) {
      aviso(textoError(res.data, 'No se pudo aprobar el egreso.'), false);
      return;
    }
    aviso('Egreso aprobado.', true);
    await cargarDetalle();
  }

  function pedirMotivo(e, accion) {
    const rechazar = accion === 'rechazar';
    accionMotivo = { url: `${API}egresos/${e.uuid}/${accion}/`, verbo: rechazar ? 'Egreso rechazado.' : 'Egreso anulado.' };
    $('#cmj-motivo-texto').textContent = rechazar
      ? `Rechazar el egreso de ${COP(e.valor)} a ${e.beneficiario}. Queda el motivo en el historial.`
      : `Anular el egreso de ${COP(e.valor)} a ${e.beneficiario}. Si pagaba una factura, el pago se reversa.`;
    const b = $('#cmj-motivo-btn');
    b.textContent = rechazar ? 'Rechazar egreso' : 'Anular egreso';
    $('#cmj-motivo').value = '';
    abrirPanel('cmj-form-motivo', rechazar ? 'Rechazar egreso' : 'Anular egreso');
  }

  // ------------------------------------------------------------------ panel lateral
  const FORMULARIOS = ['cmj-form-abrir', 'cmj-form-egreso', 'cmj-form-reponer', 'cmj-form-cerrar', 'cmj-form-motivo'];

  function abrirPanel(idForm, titulo) {
    FORMULARIOS.forEach((id) => $('#' + id).classList.toggle('d-none', id !== idForm));
    $('#cmj-offcanvas-titulo').textContent = titulo;
    errorPanel('');
    const panel = $('#cmj-offcanvas');
    w.bootstrap?.Offcanvas.getOrCreateInstance(panel).show();
  }
  function cerrarPanel() {
    const panel = $('#cmj-offcanvas');
    w.bootstrap?.Offcanvas.getInstance(panel)?.hide();
  }
  function errorPanel(texto) {
    const a = $('#cmj-alerta');
    a.textContent = texto || '';
    a.classList.toggle('d-none', !texto);
  }

  async function enviar(form, metodo, url, cuerpo, mensaje, elegir) {
    const boton = $('button[type=submit]', form);
    boton.disabled = true;
    try {
      const res = await llamar(metodo, url, cuerpo);
      if (!res.ok) {
        errorPanel(textoError(res.data, 'No se pudo completar la acción.'));
        return;
      }
      cerrarPanel();
      aviso(mensaje, true);
      await cargarFondos(elegir || (actual && actual.uuid));
    } finally {
      boton.disabled = false;
    }
  }

  async function abrirFormAbrir() {
    abrirPanel('cmj-form-abrir', 'Abrir el fondo del mes');
    $('#cmj-abrir-monto').value = '';
    $('#cmj-abrir-tope').value = '';
    const sel = $('#cmj-abrir-custodio');
    sel.replaceChildren(el('option', { texto: 'Yo (quien abre el fondo)', attrs: { value: '' } }));
    const res = await llamar('GET', API + 'fondos/custodios/');
    if (res.ok) {
      (Array.isArray(res.data) ? res.data : []).forEach((p) =>
        sel.appendChild(el('option', { texto: `${p.nombre} (${p.rol === 'ADMIN' ? 'administrador' : 'operador'})`, attrs: { value: p.uuid } })));
    }
  }

  function hoyISO() {
    const h = new Date();
    return `${h.getFullYear()}-${String(h.getMonth() + 1).padStart(2, '0')}-${String(h.getDate()).padStart(2, '0')}`;
  }

  function abrirFormEgreso() {
    abrirPanel('cmj-form-egreso', 'Registrar egreso');
    const form = $('#cmj-form-egreso');
    form.reset();
    $('#cmj-egr-fecha').value = hoyISO();
    const libre = actual ? num(actual.resumen.disponible_libre) : 0;
    $('#cmj-egr-nota').textContent = `Saldo libre ${COP(libre)}`
      + (actual && actual.tope_egreso ? ` · tope por egreso ${COP(actual.tope_egreso)}` : '')
      + (esAdmin() ? '. Lo que registra un administrador queda aprobado.' : '. Un administrador lo aprobará.');
  }

  function abrirFormReponer() {
    abrirPanel('cmj-form-reponer', 'Reponer el fondo');
    $('#cmj-form-reponer').reset();
    $('#cmj-rep-max').textContent = COP(actual.resumen.por_reponer);
  }

  function abrirFormCerrar() {
    abrirPanel('cmj-form-cerrar', 'Cerrar el mes');
    $('#cmj-form-cerrar').reset();
    $('#cmj-cer-esperado').textContent = COP(actual.resumen.disponible);
    $('#cmj-cer-diferencia').textContent = '';
  }

  // ------------------------------------------------------------------ eventos
  function vistaCaja(si) {
    $('#cxp-vista-obligaciones').classList.toggle('d-none', si);
    vista().classList.toggle('d-none', !si);
    $('#cxp-ver-obligaciones').classList.toggle('active', !si);
    $('#cxp-ver-caja').classList.toggle('active', si);
    $('#cxp-ver-obligaciones').setAttribute('aria-pressed', String(!si));
    $('#cxp-ver-caja').setAttribute('aria-pressed', String(si));
    if (si) cargarFondos(actual && actual.uuid);
  }

  d.addEventListener('click', (e) => {
    if (e.target.closest('#cxp-ver-caja')) return vistaCaja(true);
    if (e.target.closest('#cxp-ver-obligaciones')) return vistaCaja(false);
    if (e.target.closest('#cmj-btn-abrir')) return abrirFormAbrir();
    if (e.target.closest('#cmj-btn-egreso')) return abrirFormEgreso();
    if (e.target.closest('#cmj-btn-reponer')) return abrirFormReponer();
    if (e.target.closest('#cmj-btn-cerrar')) return abrirFormCerrar();
    if (e.target.closest('#cmj-btn-eliminar-fondo') && actual) {
      return eliminar(`fondos/${actual.uuid}/`, 'el fondo del mes', null);
    }
  });

  d.addEventListener('change', (e) => {
    if (e.target.closest('#cmj-mes')) cargarDetalle();
  });

  d.addEventListener('input', (e) => {
    if (!e.target.closest('#cmj-cer-contado') || !actual) return;
    const contado = e.target.value === '' ? null : num(e.target.value);
    const dif = contado == null ? null : contado - num(actual.resumen.disponible);
    $('#cmj-cer-diferencia').textContent = dif == null ? ''
      : dif === 0 ? 'Cuadra con lo esperado.'
        : `Diferencia: ${dif > 0 ? 'sobran' : 'faltan'} ${COP(Math.abs(dif))}. Explícala abajo.`;
  });

  d.addEventListener('submit', (e) => {
    const form = e.target;
    // getAttribute: en un formulario con un campo llamado "id", form.id es ese campo y no el texto.
    if (!(form.getAttribute('id') || '').startsWith('cmj-form-')) return;
    e.preventDefault();
    if (!form.reportValidity()) return;
    if (form.id === 'cmj-form-abrir') {
      const cuerpo = { periodo: hoyISO(), monto_asignado: $('#cmj-abrir-monto').value };
      if ($('#cmj-abrir-tope').value) cuerpo.tope_egreso = $('#cmj-abrir-tope').value;
      if ($('#cmj-abrir-custodio').value) cuerpo.custodio_uuid = $('#cmj-abrir-custodio').value;
      enviar(form, 'POST', API + 'fondos/', cuerpo, 'Fondo abierto.', null);
    } else if (form.id === 'cmj-form-egreso') {
      const cuerpo = {
        fecha: $('#cmj-egr-fecha').value,
        valor: $('#cmj-egr-valor').value,
        beneficiario: $('#cmj-egr-beneficiario').value,
        concepto: $('#cmj-egr-concepto').value,
        soporte_tipo: $('#cmj-egr-soporte-tipo').value,
        soporte_referencia: $('#cmj-egr-soporte-ref').value,
        categoria: $('#cmj-egr-categoria').value
      };
      enviar(form, 'POST', `${API}fondos/${actual.uuid}/egresos/`, cuerpo, 'Egreso registrado.');
    } else if (form.id === 'cmj-form-reponer') {
      enviar(form, 'POST', `${API}fondos/${actual.uuid}/reposiciones/`,
        { valor: $('#cmj-rep-valor').value, nota: $('#cmj-rep-nota').value }, 'Reposición registrada.');
    } else if (form.id === 'cmj-form-cerrar') {
      enviar(form, 'POST', `${API}fondos/${actual.uuid}/cerrar/`,
        { efectivo_contado: $('#cmj-cer-contado').value, explicacion: $('#cmj-cer-explicacion').value }, 'Mes cerrado.');
    } else if (form.id === 'cmj-form-motivo' && accionMotivo) {
      enviar(form, 'POST', accionMotivo.url, { motivo: $('#cmj-motivo').value }, accionMotivo.verbo);
    }
  });

  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  w.Sintel.Proveedores.CajaMenor = { recargar: cargarFondos };
})(window, document);
