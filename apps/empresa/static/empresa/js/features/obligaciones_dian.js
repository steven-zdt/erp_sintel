/**
 * Feature: Obligaciones DIAN (pestaña de Empresa).
 *
 * Pinta GET /empresas/obligaciones-dian/ (formularios que se derivan de las responsabilidades del RUT, sin IVA)
 * y, para el F-350, el cuadre de GET /contabilidad/asientos-contables/reporte-retenciones/ del periodo a declarar.
 * Solo lectura. Se carga al abrir la pestaña (y con "Actualizar"). Texto del servidor: siempre textContent.
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Empresa = w.Sintel.Empresa || {};

  const API = '/api/v1/empresas/obligaciones-dian/';
  const API_RETENCIONES = '/api/v1/contabilidad/asientos-contables/reporte-retenciones/';
  const CONCEPTOS = {
    HONORARIOS: 'Honorarios', COMISIONES: 'Comisiones', SERVICIOS: 'Servicios',
    ARRENDAMIENTOS: 'Arrendamientos', COMPRAS: 'Compras', OTROS: 'Otros pagos',
  };
  const PERIODICIDAD = {
    MENSUAL: 'Mensual', BIMESTRAL: 'Bimestral', ANUAL: 'Anual', EVENTO: 'Por evento', CONTINUA: 'Permanente',
  };

  function el(tag, clase, texto) {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto !== undefined && texto !== null) n.textContent = texto;
    return n;
  }
  const q = (raiz, rol) => raiz.querySelector('[data-dian-' + rol + ']');
  const cop = (v) => new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }).format(Number(v || 0));

  function estado(raiz, tipo, texto) {
    const e = q(raiz, 'estado');
    if (!tipo) { e.className = 'erp-dian__estado d-none'; e.textContent = ''; return; }
    e.className = 'erp-dian__estado erp-dian__estado--' + tipo;
    e.textContent = texto;
  }

  function mensajeError(r) {
    const dato = (r && r.data) || {};
    return dato.mensaje || (dato.detail ? String(dato.detail) : 'No se pudieron consultar las obligaciones.');
  }

  function chip(texto, clase, icono) {
    const s = el('span', 'erp-dian__chip ' + clase);
    const i = el('i', 'bi ' + icono + ' me-1');
    i.setAttribute('aria-hidden', 'true');
    s.append(i, d.createTextNode(texto));
    return s;
  }

  function pintarContabilidad(tarjeta, c) {
    if (!c) return;
    const fila = el('div', 'erp-dian__chips');
    if (c.listo) {
      fila.appendChild(chip('Contabilidad lista', 'erp-dian__chip--ok', 'bi-check-circle-fill'));
    } else {
      (c.cuentas_faltantes || []).forEach((cta) => fila.appendChild(chip('Falta la cuenta ' + cta + ' en el PUC', 'erp-dian__chip--alerta', 'bi-x-octagon-fill')));
      (c.periodos_contables_sin_cerrar || []).forEach((p) => fila.appendChild(chip('Periodo contable ' + p + ' sin cerrar', 'erp-dian__chip--aviso', 'bi-exclamation-circle-fill')));
    }
    tarjeta.appendChild(fila);
  }

  /** Cuadre de retenciones del periodo (solo F-350): lo que dicen las retenciones frente a las cuentas 2365/2367. */
  async function pintarRetenciones(tarjeta, periodo) {
    const caja = el('div', 'erp-dian__retenciones');
    caja.appendChild(el('div', 'erp-dian__sub', 'Retenciones practicadas en ' + periodo));
    tarjeta.appendChild(caja);
    const r = await w.Sintel.Core.Http.request('GET', API_RETENCIONES + '?periodo=' + encodeURIComponent(periodo));
    if (!r.ok) { caja.appendChild(el('p', 'erp-dian__hint mb-0', 'No se pudo calcular el cuadre de retenciones.')); return; }
    const datos = r.data || {};
    const grilla = el('dl', 'erp-dian__datos erp-dian__datos--compacto');
    const fila = (t, v) => { const g = el('div'); g.append(el('dt', null, t), el('dd', 'text-tabular', v)); grilla.appendChild(g); };
    fila('Retefuente', cop(((datos.practicadas || {}).RETEFUENTE || {}).monto));
    fila('ReteIVA', cop(((datos.practicadas || {}).RETEIVA || {}).monto));
    caja.appendChild(grilla);
    const rtf = (datos.practicadas || {}).RETEFUENTE || {};
    const conceptos = (rtf.por_concepto || []).filter((c) => c.concepto !== 'SIN_CLASIFICAR');
    if (conceptos.length) {
      const g = el('dl', 'erp-dian__datos erp-dian__datos--compacto');
      conceptos.forEach((c) => { const x = el('div'); x.append(el('dt', null, CONCEPTOS[c.concepto] || c.concepto), el('dd', 'text-tabular', cop(c.monto))); g.appendChild(x); });
      caja.appendChild(g);
    }
    if (rtf.sin_clasificar) {
      const f = el('div', 'erp-dian__chips');
      f.appendChild(chip(rtf.sin_clasificar + ' retenciones sin concepto: el F-350 las pide por concepto', 'erp-dian__chip--aviso', 'bi-exclamation-circle-fill'));
      caja.appendChild(f);
    }
    const descuadres = (datos.cuadre || []).filter((c) => Number(c.diferencia) !== 0);
    if (descuadres.length) {
      const fila2 = el('div', 'erp-dian__chips');
      descuadres.forEach((c) => fila2.appendChild(chip(
        c.tipo + ': la cuenta ' + c.cuenta + ' difiere en ' + cop(c.diferencia), 'erp-dian__chip--aviso', 'bi-exclamation-circle-fill')));
      caja.appendChild(fila2);
    } else {
      caja.appendChild(chip('Cuadra con las cuentas del PUC', 'erp-dian__chip--ok', 'bi-check-circle-fill'));
    }
  }

  function tarjeta(ob) {
    const t = el('article', 'erp-dian__item');
    const cab = el('div', 'erp-dian__item-cab');
    cab.append(el('span', 'erp-dian__form', ob.formulario), el('span', 'erp-dian__per', PERIODICIDAD[ob.periodicidad] || ob.periodicidad));
    t.appendChild(cab);
    t.appendChild(el('div', 'erp-dian__item-nombre', ob.nombre));
    const meta = el('div', 'erp-dian__item-meta');
    meta.appendChild(el('span', null, 'Responsabilidad RUT: ' + (ob.responsabilidades_rut || []).join(', ')));
    if (ob.periodo_a_declarar) meta.appendChild(el('span', null, 'Periodo a declarar: ' + ob.periodo_a_declarar));
    if (ob.presentada) meta.appendChild(el('span', 'text-success fw-semibold', 'Presentada: formulario ' + ob.presentada.numero_formulario + (ob.presentada.fecha_pago ? ' (pago ' + ob.presentada.fecha_pago + ')' : '')));
    else if (ob.formulario === 'F-2593') meta.appendChild(el('span', 'text-warning-emphasis', 'Sin formulario cargado para este bimestre (pestaña Declaraciones presentadas)'));
    t.appendChild(meta);
    if (ob.detalle) t.appendChild(el('p', 'erp-dian__hint mb-0', ob.detalle));
    pintarContabilidad(t, ob.contabilidad);
    if (ob.historial) pintarBimestres(t, ob.historial);
    return t;
  }

  /**
   * F-2593: todos los bimestres del Simple, presentados (PDF cargado) o pendientes. "Calcular" abre el borrador del
   * bimestre en la pestaña Borradores; el ERP no presenta: se digita en MUISCA y luego se carga el PDF.
   */
  function pintarBimestres(tarjeta, h) {
    const caja = el('div', 'erp-dian__retenciones');
    const pendientes = h.pendientes || 0;
    caja.appendChild(el('div', 'erp-dian__sub', 'Bimestres del Simple · ' +
      (pendientes ? pendientes + (pendientes === 1 ? ' pendiente' : ' pendientes') : 'todos presentados')));
    const borradores = w.Sintel.Empresa.DianBorradores && d.getElementById('dian-borradores-tab');
    const wrap = el('div', 'table-responsive');
    const tabla = el('table', 'table table-sm align-middle mb-2 erp-dian__tabla');
    const cab = el('tr');
    ['Bimestre', 'Estado', ''].forEach((h2) => cab.appendChild(el('th', null, h2)));
    const thead = el('thead');
    thead.appendChild(cab);
    const cuerpo = el('tbody');
    (h.bimestres || []).slice().reverse().forEach((b) => {
      const tr = el('tr');
      tr.appendChild(el('td', 'text-nowrap', b.etiqueta));
      const est = el('td');
      if (b.estado === 'PRESENTADO') {
        est.appendChild(chip('Presentado ' + (b.numero_formulario || '') + (b.fecha_pago ? ' · pago ' + b.fecha_pago : ''), 'erp-dian__chip--ok', 'bi-check-circle-fill'));
      } else {
        est.appendChild(chip('Pendiente', 'erp-dian__chip--aviso', 'bi-exclamation-circle-fill'));
      }
      tr.appendChild(est);
      const acc = el('td', 'text-end');
      if (b.estado === 'PENDIENTE' && borradores) {
        const btn = el('button', 'btn btn-sm btn-outline-primary text-nowrap');
        btn.type = 'button';
        const i = el('i', 'bi bi-calculator me-1');
        i.setAttribute('aria-hidden', 'true');
        btn.append(i, d.createTextNode('Calcular'));
        btn.setAttribute('aria-label', 'Calcular el borrador del F-2593 ' + b.etiqueta);
        // Sin tarifa: el ERP la sugiere por los ingresos reales del bimestre (nunca la heredada de otro formulario).
        btn.addEventListener('click', () => w.Sintel.Empresa.DianBorradores.calcularF2593(b.anio, b.bimestre));
        acc.appendChild(btn);
      }
      tr.appendChild(acc);
      cuerpo.appendChild(tr);
    });
    tabla.append(thead, cuerpo);
    wrap.appendChild(tabla);
    caja.appendChild(wrap);
    if (pendientes) {
      caja.appendChild(el('p', 'erp-dian__hint mb-0',
        '«Calcular» arma el borrador casilla por casilla con los datos del ERP del bimestre (la tarifa Simple ' +
        'la sugiere el ERP por los ingresos reales; confírmela con el contador). Se presenta en MUISCA y después se carga el PDF en «Declaraciones presentadas» para que quede como presentado.'));
    }
    tarjeta.appendChild(caja);
  }

  function pintar(raiz, datos) {
    const dl = q(raiz, 'datos');
    dl.replaceChildren();
    const fila = (t, v) => { const g = el('div'); g.append(el('dt', null, t), el('dd', null, v || '—')); dl.appendChild(g); };
    fila('Empresa', datos.empresa);
    fila('NIT', datos.nit);
    fila('Último dígito del NIT', datos.ultimo_digito_nit);
    fila('Responsabilidades del RUT', (datos.responsabilidades_rut || []).join(', '));
    dl.classList.remove('d-none');

    const lista = q(raiz, 'lista');
    lista.replaceChildren();
    const obligaciones = datos.obligaciones || [];
    if (!obligaciones.length) {
      lista.appendChild(el('p', 'erp-dian__vacio', 'El RUT de la empresa no tiene responsabilidades con formularios por declarar. Carga el RUT en «Editar empresa».'));
    }
    obligaciones.forEach((ob) => {
      const t = tarjeta(ob);
      lista.appendChild(t);
      if (ob.formulario === 'F-350' && /^\d{4}-\d{2}$/.test(ob.periodo_a_declarar || '')) pintarRetenciones(t, ob.periodo_a_declarar);
    });

    const excl = q(raiz, 'excluidas');
    const textosExcl = Object.entries(datos.excluidas || {}).map(([c, m]) => c + ': ' + m);
    excl.textContent = textosExcl.join(' ');
    excl.classList.toggle('d-none', !textosExcl.length);

    const sin = q(raiz, 'sin-regla');
    const codigos = datos.sin_regla || [];
    sin.textContent = codigos.length ? 'Responsabilidades del RUT sin regla en el ERP: ' + codigos.join(', ') + '. Consúltalas con el contador.' : '';
    sin.classList.toggle('d-none', !codigos.length);

    q(raiz, 'vencimiento').textContent = 'Fechas límite: ' + String(datos.vencimiento_fuente || 'decreto de plazos vigente').replace(/\.$/, '') + '.';
  }

  async function refrescar(raiz) {
    estado(raiz, 'progreso', 'Consultando las obligaciones…');
    const r = await w.Sintel.Core.Http.request('GET', API);
    if (!r.ok) { estado(raiz, 'error', mensajeError(r)); return; }
    if (r.status === 204 || !r.data || !r.data.obligaciones) {
      estado(raiz, 'error', 'Aún no hay una empresa registrada. Carga el RUT en «Editar empresa».');
      return;
    }
    estado(raiz, null);
    pintar(raiz, r.data);
  }

  function iniciar() {
    const raiz = d.querySelector('[data-dian-root]');
    if (!raiz || raiz.dataset.dianListo) return;
    raiz.dataset.dianListo = '1';
    const b = q(raiz, 'refrescar');
    if (b) b.addEventListener('click', () => refrescar(raiz));
    // El modulo DIAN del workspace emite 'tab-activated' al abrirse: se consulta en cada apertura.
    d.addEventListener('tab-activated', (e) => { if (e.detail && e.detail.tabName === 'dian') refrescar(raiz); });
  }

  // El modulo se inyecta en el workspace despues de cargar la pagina: se observa el DOM hasta que aparezca la raiz.
  new MutationObserver(iniciar).observe(d.documentElement, { childList: true, subtree: true });
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();

  w.Sintel.Empresa.ObligacionesDian = { iniciar };
})(window, document);
