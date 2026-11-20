/**
 * Feature: módulo DIAN del workspace — pestañas "Declaraciones presentadas", "Liquidación del periodo", "Retenciones (F-350)" y "Exógena por tercero".
 *
 *   - Liquidación: GET /empresas/liquidacion-periodo/?fecha_inicio&fecha_fin&tarifa_simple (IVA, retenciones y anticipo Simple
 *     preliminares desde las facturas aceptadas; el contador digita en MUISCA).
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
  const API_DEC = '/api/v1/empresas/declaraciones-dian/';
  const API_LIQ = '/api/v1/empresas/liquidacion-periodo/';
  const API_EXO ='/api/v1/contabilidad/asientos-contables/reporte-auxiliar-terceros/';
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

  // ------------------------------------------------------------------ declaraciones presentadas
  const fechaCorta = (iso) => (iso ? iso.split('-').reverse().join('/') : '—');

  function pintarContrasteDeclaracion(raiz, c) {
    const caja = q(raiz, 'dec-contraste');
    caja.replaceChildren();
    caja.appendChild(el('div', 'erp-dian__sub', 'Contraste ' + c.anio + ' bimestre ' + c.periodo + ' (' + fechaCorta(c.fecha_inicio) + ' a ' + fechaCorta(c.fecha_fin) + ') · ' + c.facturas_erp + ' facturas en el ERP'));
    const t = tabla(['Concepto', 'Declarado', 'ERP', 'Diferencia', ''], [1, 2, 3]);
    c.lineas.forEach((l) => {
      const tr = el('tr');
      celda(tr, l.concepto);
      celda(tr, cop(l.declarado), 'text-end text-tabular');
      celda(tr, cop(l.erp), 'text-end text-tabular');
      celda(tr, cop(l.diferencia), 'text-end text-tabular ' + (l.coincide ? '' : 'text-danger fw-semibold'));
      celda(tr, l.coincide ? 'Coincide' : 'Revisar', l.coincide ? 'text-success' : 'text-warning-emphasis');
      t.cuerpo.appendChild(tr);
    });
    caja.appendChild(t.wrap);
    const avisos = el('ul', 'erp-dian__lista-simple');
    (c.avisos || []).forEach((a) => avisos.appendChild(el('li', null, a)));
    caja.appendChild(avisos);
  }

  async function contrastarDeclaracion(raiz, uuid, boton) {
    boton.disabled = true;
    estado(raiz, 'dec-estado', 'progreso', 'Contrastando con las facturas del ERP…');
    const r = await w.Sintel.Core.Http.request('GET', API_DEC + uuid + '/contraste/');
    boton.disabled = false;
    if (!r.ok) { estado(raiz, 'dec-estado', 'error', mensajeError(r)); return; }
    estado(raiz, 'dec-estado', null);
    pintarContrasteDeclaracion(raiz, r.data);
  }

  function pintarDeclaraciones(raiz, filas, anio) {
    const caja = q(raiz, 'dec-resultado');
    caja.replaceChildren();
    q(raiz, 'dec-contraste').replaceChildren();
    if (!filas.length) {
      caja.appendChild(el('p', 'erp-dian__vacio', 'No hay formularios 2593 cargados para ' + anio + '.'));
      return;
    }
    const t = tabla(['Bim.', 'Formulario', 'Pago', 'Tarifa', 'Ingresos brutos', 'Anticipo', 'IVA generado', 'IVA descontable', 'Lectura', ''], [3, 4, 5, 6, 7]);
    filas.slice().sort((a, b) => a.periodo - b.periodo).forEach((f) => {
      const tr = el('tr', f.vigente ? '' : 'text-muted');
      celda(tr, String(f.periodo));
      const fcel = celda(tr, f.numero_formulario);
      const a = el('a', 'ms-2', 'PDF');
      a.href = f.descarga;
      a.target = '_blank';
      a.rel = 'noopener';
      fcel.appendChild(a);
      celda(tr, fechaCorta(f.fecha_pago));
      celda(tr, f.tarifa === null ? '—' : Number(f.tarifa).toLocaleString('es-CO') + ' %', 'text-end');
      ['ingresos_brutos', 'anticipo_simple', 'iva_generado', 'iva_descontable'].forEach((k) => celda(tr, cop(f[k]), 'text-end text-tabular'));
      celda(tr, (f.advertencias || []).length ? f.advertencias.length + ' aviso(s)' : 'Cuadra', (f.advertencias || []).length ? 'text-warning-emphasis' : 'text-success');
      const acc = el('td');
      const b = el('button', 'btn btn-sm btn-outline-primary', 'Contrastar');
      b.type = 'button';
      b.addEventListener('click', () => contrastarDeclaracion(raiz, f.uuid, b));
      acc.appendChild(b);
      tr.appendChild(acc);
      t.cuerpo.appendChild(tr);
    });
    caja.appendChild(t.wrap);
  }

  /** Primera carga: abre el año más reciente que tenga formularios (si no hay ninguno, el año del campo). */
  async function primeraCargaDeclaraciones(raiz) {
    const r = await w.Sintel.Core.Http.request('GET', API_DEC + '?formulario=F-2593');
    const filas = r.ok ? (r.data.results || r.data) : [];
    if (filas.length) q(raiz, 'dec-anio').value = String(Math.max(...filas.map((f) => f.anio)));
    consultarDeclaraciones(raiz);
  }

  async function consultarDeclaraciones(raiz) {
    const anio = q(raiz, 'dec-anio').value;
    if (!/^\d{4}$/.test(anio)) { estado(raiz, 'dec-estado', 'error', 'Indica el año (AAAA).'); return; }
    estado(raiz, 'dec-estado', 'progreso', 'Consultando las declaraciones…');
    const r = await w.Sintel.Core.Http.request('GET', API_DEC + '?formulario=F-2593&anio=' + encodeURIComponent(anio));
    if (!r.ok) { estado(raiz, 'dec-estado', 'error', mensajeError(r)); return; }
    estado(raiz, 'dec-estado', null);
    pintarDeclaraciones(raiz, r.data.results || r.data, anio);
  }

  async function subirDeclaraciones(raiz) {
    const input = q(raiz, 'dec-archivo');
    const boton = q(raiz, 'dec-subir');
    const archivos = Array.from(input.files || []);
    if (!archivos.length) return;
    boton.disabled = true;
    let nuevas = 0;
    let repetidas = 0;
    const fallos = [];
    for (const archivo of archivos) {
      if (archivo.size > 10 * 1024 * 1024) { fallos.push(archivo.name + ': supera los 10 MB'); continue; }
      estado(raiz, 'dec-estado', 'progreso', 'Subiendo y leyendo ' + archivo.name + '…');
      const fd = new FormData();
      fd.append('archivo', archivo);
      const r = await w.Sintel.Core.Http.upload('POST', API_DEC, fd);
      if (!r.ok) { fallos.push(archivo.name + ': ' + mensajeError(r)); continue; }
      if (r.status === 201) nuevas += 1; else repetidas += 1;
      if (r.data && r.data.anio) q(raiz, 'dec-anio').value = String(r.data.anio);
    }
    input.value = '';
    estado(raiz, 'dec-estado', fallos.length ? 'error' : 'ok',
      nuevas + ' cargado(s), ' + repetidas + ' ya estaba(n)' + (fallos.length ? '. No se pudo: ' + fallos.join(' · ') : '.'));
    consultarDeclaraciones(raiz);
  }

  // ------------------------------------------------------------------ liquidación del periodo
  const MES_CORTO = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
  const TIPOS_PERIODO = {
    BIMESTRE: { cuantos: 6, meses: 2, nombre: (n) => 'Bimestre ' + n + ' (' + MES_CORTO[2 * n - 2] + '-' + MES_CORTO[2 * n - 1] + ')' },
    CUATRIMESTRE: { cuantos: 3, meses: 4, nombre: (n) => 'Cuatrimestre ' + n + ' (' + MES_CORTO[4 * n - 4] + '-' + MES_CORTO[4 * n - 1] + ')' },
    MES: { cuantos: 12, meses: 1, nombre: (n) => MES_CORTO[n - 1] },
  };
  const iso = (anio, mes, dia) => anio + '-' + String(mes).padStart(2, '0') + '-' + String(dia).padStart(2, '0');

  function rangoPeriodo(tipo, numero, anio) {
    const t = TIPOS_PERIODO[tipo];
    const mesIni = (numero - 1) * t.meses + 1;
    const mesFin = mesIni + t.meses - 1;
    return { inicio: iso(anio, mesIni, 1), fin: iso(anio, mesFin, new Date(anio, mesFin, 0).getDate()) };
  }

  function llenarNumeros(raiz, preferido) {
    const t = TIPOS_PERIODO[q(raiz, 'liq-tipo').value];
    const sel = q(raiz, 'liq-numero');
    sel.replaceChildren();
    for (let n = 1; n <= t.cuantos; n += 1) { const o = el('option', null, t.nombre(n)); o.value = String(n); sel.appendChild(o); }
    sel.value = String(preferido || 1);
  }

  /** Último periodo ya terminado del tipo elegido. */
  function ultimoTerminado(tipo) {
    const hoy = new Date();
    const t = TIPOS_PERIODO[tipo];
    const actual = Math.floor(hoy.getMonth() / t.meses) + 1;
    return actual > 1 ? { numero: actual - 1, anio: hoy.getFullYear() } : { numero: t.cuantos, anio: hoy.getFullYear() - 1 };
  }

  function textoResumen(r) {
    const pr = r.retenciones.practicadas;
    const aFavor = r.iva.resultado === 'A_FAVOR';
    return [
      'Liquidación preliminar ' + r.fecha_inicio + ' a ' + r.fecha_fin + ' (apoyo, no es una declaración)',
      'Ventas: base neta ' + cop(r.ventas.base_neta) + ' · IVA generado ' + cop(r.ventas.iva_neto),
      'Compras: base neta ' + cop(r.compras.base_neta) + ' · IVA candidato a descontable ' + cop(r.compras.iva_neto),
      'ReteIVA sufrida: ' + cop(r.iva.reteiva_sufrida),
      'IVA preliminar: ' + (aFavor ? 'saldo a favor ' : 'a pagar ') + cop(Math.abs(Number(r.iva.saldo_preliminar))),
      'Retefuente practicada: ' + cop(pr.RETEFUENTE) + ' · ReteIVA practicada: ' + cop(pr.RETEIVA) + ' · ReteICA practicada: ' + cop(pr.RETEICA),
      'Simple: ingresos brutos ' + cop(r.simple.ingresos_brutos) +
        (r.simple.anticipo !== null ? ' · tarifa ' + r.simple.tarifa + ' % · anticipo ' + cop(r.simple.anticipo) : ' · sin tarifa'),
    ].concat(r.simple_bimestral ? [
      'F-2593 bimestre ' + r.simple_bimestral.periodo + ': total a pagar ' +
        (r.simple_bimestral.total_a_pagar === null ? 'pendiente de datos del contador' : cop(r.simple_bimestral.total_a_pagar)),
    ] : []).join('\n');
  }

  function bloqueDatos(titulo, filas) {
    const g = el('div', 'erp-dian__item');
    g.appendChild(el('div', 'erp-dian__sub', titulo));
    const dl = el('dl', 'erp-dian__datos erp-dian__datos--compacto');
    filas.forEach(([t, v, cls]) => {
      const x = el('div');
      x.append(el('dt', null, t), el('dd', 'text-tabular ' + (cls || ''), v));
      dl.appendChild(x);
    });
    g.appendChild(dl);
    return g;
  }

  function pintarLiquidacion(raiz, r) {
    const caja = q(raiz, 'liq-resultado');
    caja.replaceChildren();
    const aFavor = r.iva.resultado === 'A_FAVOR';
    const rejilla = el('div', 'erp-dian__lista');
    rejilla.append(
      bloqueDatos('IVA (F-300)', [
        ['IVA generado en ventas', cop(r.ventas.iva_neto)],
        ['IVA de compras (candidato a descontable)', cop(r.compras.iva_neto)],
        ['ReteIVA que le practicaron', cop(r.iva.reteiva_sufrida)],
        [aFavor ? 'Saldo a favor preliminar' : 'A pagar preliminar', cop(Math.abs(Number(r.iva.saldo_preliminar))), aFavor ? 'text-success fw-semibold' : 'fw-semibold'],
      ]),
      bloqueDatos('Retenciones practicadas (F-350)', [
        ['Retención en la fuente', cop(r.retenciones.practicadas.RETEFUENTE)],
        ['ReteIVA', cop(r.retenciones.practicadas.RETEIVA)],
        ['ReteICA (declaración de ICA)', cop(r.retenciones.practicadas.RETEICA)],
      ]),
      bloqueDatos('Régimen Simple (F-2593)', [
        ['Ingresos brutos del periodo', cop(r.simple.ingresos_brutos)],
        ['Tarifa aplicada', r.simple.tarifa === null
          ? (r.simple.tarifa_sugerida ? 'Sugerida ' + r.simple.tarifa_sugerida + ' % (ver F-2593 abajo)' : 'Sin tarifa')
          : r.simple.tarifa + ' %'],
        ['Anticipo bruto (ingresos x tarifa)', r.simple.anticipo === null
          ? (r.simple_bimestral ? 'Ver F-2593 abajo' : 'Indique la tarifa') : cop(r.simple.anticipo), 'fw-semibold'],
      ]),
    );
    caja.appendChild(rejilla);

    [['Ventas', r.ventas], ['Compras', r.compras]].forEach(([nombre, lado]) => {
      caja.appendChild(el('div', 'erp-dian__sub', nombre + ': ' + lado.facturas + ' facturas y ' + lado.notas_credito + ' notas crédito'));
      const t = tabla(['Concepto', 'Base', 'IVA'], [1, 2]);
      [['Facturas', lado.base_facturas, lado.iva_facturas], ['Notas crédito (restan)', lado.base_notas_credito, lado.iva_notas_credito], ['Neto', lado.base_neta, lado.iva_neto]].forEach(([c, b, i], idx) => {
        const tr = el('tr', idx === 2 ? 'fw-semibold' : '');
        celda(tr, c);
        celda(tr, cop(b), 'text-end text-tabular');
        celda(tr, cop(i), 'text-end text-tabular');
        t.cuerpo.appendChild(tr);
      });
      lado.por_tarifa.forEach((x) => {
        const tr = el('tr', 'text-muted');
        celda(tr, 'Por items, tarifa ' + Number(x.porcentaje) + ' %');
        celda(tr, cop(x.base), 'text-end text-tabular');
        celda(tr, cop(x.iva), 'text-end text-tabular');
        t.cuerpo.appendChild(tr);
      });
      // Contratos AIU: el IVA va solo sobre la utilidad (sus items no entran al desglose por tarifa).
      const aiu = lado.aiu || { documentos: 0 };
      if (aiu.documentos) {
        [['Contratos AIU (' + aiu.documentos + '): base gravada (utilidad)', aiu.base_gravable, aiu.iva],
         ['Contratos AIU: A + I (no es base del IVA)', aiu.base_no_gravada, null]].forEach(([c, b, i]) => {
          const tr = el('tr', 'text-muted');
          celda(tr, c);
          celda(tr, cop(b), 'text-end text-tabular');
          celda(tr, i === null ? '' : cop(i), 'text-end text-tabular');
          t.cuerpo.appendChild(tr);
        });
      }
      if ((lado.modalidad_por_revisar || []).length) {
        const tr = el('tr', 'text-warning-emphasis');
        celda(tr, 'Modalidad del IVA por confirmar: ' + lado.modalidad_por_revisar.join(', '));
        celda(tr, '');
        celda(tr, '');
        t.cuerpo.appendChild(tr);
      }
      caja.appendChild(t.wrap);
    });

    const avisos = el('ul', 'erp-dian__lista-simple');
    (r.avisos || []).forEach((a) => avisos.appendChild(el('li', null, a)));
    caja.appendChild(avisos);

    if (r.simple_bimestral) pintarF2593Alineado(caja, r.simple_bimestral);
  }

  /** F-2593 del bimestre con el mismo cálculo del borrador: total, casillas con su origen, palancas y comparación. */
  function pintarF2593Alineado(caja, b) {
    const sec = el('section', 'erp-dian__item mt-3');
    sec.setAttribute('aria-label', 'F-2593 alineado con lo presentado');
    sec.appendChild(el('div', 'erp-dian__sub', 'Recibo SIMPLE F-2593 · bimestre ' + b.periodo + ' de ' + b.anio +
      ' (mismo cálculo y porcentajes de los F-2593 presentados)'));
    const total = el('p', 'fw-semibold mb-2', 'Total a pagar (ICA + anticipo SIMPLE + IVA): ' +
      (b.total_a_pagar === null ? 'falta un dato del contador' : cop(b.total_a_pagar)));
    sec.appendChild(total);
    if (b.arrastres) {
      sec.appendChild(el('p', 'small text-muted mb-2', 'Arrastres (46, 51, 69): ' +
        (b.arrastres.desde || 'sin bimestre anterior') + ' · fuente ' + b.arrastres.fuente));
    }

    if ((b.palancas || []).length) {
      const pal = el('div', 'erp-dian__nota erp-dian__nota--aviso');
      pal.appendChild(el('div', 'fw-semibold mb-1', 'Cómo pagar menos (legal; lo decide el contador)'));
      const ul = el('ul', 'erp-dian__lista-simple mb-0');
      b.palancas.forEach((p) => ul.appendChild(el('li', null, p.tema + ': ' + p.detalle)));
      pal.appendChild(ul);
      sec.appendChild(pal);
    }

    (b.secciones || []).forEach((s) => {
      sec.appendChild(el('div', 'erp-dian__sub mt-2', s.titulo));
      const t = tabla(['Casilla', 'Concepto', 'Valor', 'De dónde sale'], [2]);
      s.casillas.forEach((c) => {
        const tr = el('tr');
        celda(tr, String(c.casilla), 'text-tabular');
        celda(tr, c.concepto);
        celda(tr, c.valor === null ? '—' : (c.casilla === 36 ? c.valor + ' %' : cop(c.valor)), 'text-end text-tabular');
        celda(tr, c.origen, 'small text-muted');
        t.cuerpo.appendChild(tr);
      });
      sec.appendChild(t.wrap);
    });

    if (b.comparacion_presentado) {
      sec.appendChild(el('div', 'erp-dian__sub mt-2', 'Comparación con el F-2593 presentado de este bimestre'));
      const t = tabla(['Casilla', 'Concepto', 'ERP', 'Presentado', 'Diferencia'], [2, 3, 4]);
      b.comparacion_presentado.forEach((f) => {
        const tr = el('tr', f.diferencia && Number(f.diferencia) !== 0 ? 'table-warning' : '');
        celda(tr, String(f.casilla), 'text-tabular');
        celda(tr, f.concepto);
        celda(tr, f.erp === null ? '—' : cop(f.erp), 'text-end text-tabular');
        celda(tr, cop(f.presentado), 'text-end text-tabular');
        celda(tr, f.diferencia === null ? '—' : cop(f.diferencia), 'text-end text-tabular');
        t.cuerpo.appendChild(tr);
      });
      sec.appendChild(t.wrap);
    }

    const avisos = el('ul', 'erp-dian__lista-simple');
    (b.avisos || []).forEach((a) => avisos.appendChild(el('li', null, a)));
    sec.appendChild(avisos);
    caja.appendChild(sec);
  }

  const OPCIONALES_LIQ = [
    ['liq-tarifa-ica', 'tarifa_ica_por_mil'],
    ['liq-no-constitutivos', 'ingresos_no_constitutivos'],
    ['liq-excluidos-ica', 'ingresos_excluidos_ica'],
    ['liq-pension', 'aportes_pension'],
  ];

  async function calcularLiquidacion(raiz) {
    const tipo = q(raiz, 'liq-tipo').value;
    const numero = Number(q(raiz, 'liq-numero').value);
    const anio = Number(q(raiz, 'liq-anio').value);
    if (!(anio >= 2000 && anio <= 2100)) { estado(raiz, 'liq-estado', 'error', 'Indica el año (AAAA).'); return; }
    const { inicio, fin } = rangoPeriodo(tipo, numero, anio);
    const tarifa = q(raiz, 'liq-tarifa').value;
    let url = API_LIQ + '?fecha_inicio=' + inicio + '&fecha_fin=' + fin;
    if (tarifa !== '') url += '&tarifa_simple=' + encodeURIComponent(tarifa);
    if (tipo === 'BIMESTRE') {
      OPCIONALES_LIQ.forEach(([rol, param]) => {
        const campo = q(raiz, rol);
        if (campo && campo.value !== '') url += '&' + param + '=' + encodeURIComponent(campo.value);
      });
    }
    estado(raiz, 'liq-estado', 'progreso', 'Calculando con las facturas del periodo…');
    q(raiz, 'liq-copiar').disabled = true;
    const r = await w.Sintel.Core.Http.request('GET', url);
    if (!r.ok) { estado(raiz, 'liq-estado', 'error', mensajeError(r)); return; }
    estado(raiz, 'liq-estado', null);
    raiz._liquidacion = r.data;
    const sugerida = r.data.simple && r.data.simple.tarifa_sugerida;
    q(raiz, 'liq-tarifa').placeholder = sugerida ? 'sugerida ' + sugerida + ' %' : 'la define el contador';
    pintarLiquidacion(raiz, r.data);
    q(raiz, 'liq-copiar').disabled = false;
  }

  async function copiarLiquidacion(raiz) {
    try {
      await w.navigator.clipboard.writeText(textoResumen(raiz._liquidacion));
      estado(raiz, 'liq-estado', 'ok', 'Resumen copiado.');
    } catch (e) {
      estado(raiz, 'liq-estado', 'error', 'El navegador no permitió copiar. Selecciona el texto de las tablas.');
    }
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
    const ult = ultimoTerminado('BIMESTRE');
    llenarNumeros(raiz, ult.numero);
    q(raiz, 'liq-anio').value = String(ult.anio);
    q(raiz, 'liq-tipo').addEventListener('change', () => {
      const u = ultimoTerminado(q(raiz, 'liq-tipo').value);
      llenarNumeros(raiz, u.numero);
      q(raiz, 'liq-anio').value = String(u.anio);
      // Los datos del F-2593 solo aplican a un bimestre.
      q(raiz, 'liq-opcionales').classList.toggle('d-none', q(raiz, 'liq-tipo').value !== 'BIMESTRE');
    });
    q(raiz, 'liq-calcular').addEventListener('click', () => calcularLiquidacion(raiz));
    q(raiz, 'liq-copiar').addEventListener('click', () => copiarLiquidacion(raiz));
    q(raiz, 'dec-anio').value = String(ult.anio);
    q(raiz, 'dec-consultar').addEventListener('click', () => consultarDeclaraciones(raiz));
    const archivoDec = q(raiz, 'dec-archivo');
    if (archivoDec) {
      archivoDec.addEventListener('change', () => { q(raiz, 'dec-subir').disabled = !archivoDec.files.length; });
      q(raiz, 'dec-subir').addEventListener('click', () => subirDeclaraciones(raiz));
    }
    q(raiz, 'ret-consultar').addEventListener('click', () => consultarRetenciones(raiz, false));
    q(raiz, 'exo-consultar').addEventListener('click', () => consultarExogena(raiz));
    const pestana = (id, fn) => { const t = d.getElementById(id); if (t) t.addEventListener('shown.bs.tab', fn); };
    pestana('dian-declaraciones-tab', () => { if (!raiz.dataset.dianDecCargado) { raiz.dataset.dianDecCargado = '1'; primeraCargaDeclaraciones(raiz); } });
    pestana('dian-liquidacion-tab', () => { if (!raiz.dataset.dianLiqCargado) { raiz.dataset.dianLiqCargado = '1'; calcularLiquidacion(raiz); } });
    pestana('dian-retenciones-tab', () => { if (!raiz.dataset.dianRetCargado) { raiz.dataset.dianRetCargado = '1'; consultarRetenciones(raiz, false); } });
    pestana('dian-exogena-tab', () => { if (!raiz.dataset.dianExoCargado) { raiz.dataset.dianExoCargado = '1'; consultarExogena(raiz); } });
  }

  new MutationObserver(iniciar).observe(d.documentElement, { childList: true, subtree: true });
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();

  w.Sintel.Empresa.DianModulo = { iniciar };
})(window, document);
