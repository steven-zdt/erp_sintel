/**
 * Feature (Fase 6): bandejas de diferencias de la correlacion, dentro de la pestaña «Correlación».
 * API: GET /api/v1/bancos/correlacion-pagos/discrepancias/?desde=&hasta=          (solo lectura)
 *      GET /api/v1/bancos/correlacion-pagos/discrepancias/exportar/?desde=&hasta= (Excel)
 * Tres bandejas: movimientos sin soporte, soportes del correo sin movimiento y discrepancias. Cada
 * movimiento muestra su conciliación bancaria aparte del vínculo con el soporte. Todo por textContent.
 */
(function (w, d) {
  'use strict';

  const API = '/api/v1/bancos/correlacion-pagos/discrepancias/';
  const el = (id) => d.getElementById(id);
  const http = () => w.Sintel && w.Sintel.Core && w.Sintel.Core.Http;
  const cop = (v) => {
    if (v === null || v === undefined || v === '') return '';
    const n = Math.round(Number(v));
    return (n < 0 ? '-$' : '$') + Math.abs(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  };
  const fecha = (v) => (v ? new Date(/^\d{4}-\d{2}-\d{2}$/.test(v) ? v + 'T00:00:00' : v)
    .toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '');
  const iso = (dt) => dt.getFullYear() + '-' + String(dt.getMonth() + 1).padStart(2, '0') + '-' + String(dt.getDate()).padStart(2, '0');

  const CONCILIACION = {
    CONCILIADO: ['erp-badge--ok', 'Conciliado'],
    PARCIAL: ['erp-badge--pending', 'Aplicado en parte'],
    PENDIENTE: ['erp-badge--danger', 'Sin aplicar'],
  };
  const LECTURA = {
    CLARO_POR_EXTRACTO: 'Claro por el extracto',
    RESUELTO_CON_SOPORTE: 'Resuelto con el soporte',
    REVISION_MANUAL: 'Requiere revisión',
    SOPORTE_YA_USADO_EN_CARTERA: 'Ya registrado en Cartera',
    EXPLICADO_FUERA_DE_CARTERA: 'Facturas fuera de Cartera',
  };
  const TIPO = {
    CLIENTE_NO_IDENTIFICADO: 'Cliente no identificado',
    PAGO_EXCEDENTE: 'Pago mayor al saldo del cliente',
    POSIBLE_DEVOLUCION: 'Posible devolución',
    REFERENCIA_REPETIDA: 'Referencia repetida',
    SOPORTE_DUPLICADO: 'Soporte duplicado',
    VINCULO_CON_DIFERENCIA: 'Vínculo con diferencia de valor',
    MOVIMIENTO_SOBREAPLICADO: 'Movimiento sobreaplicado',
    POSIBLE_DOBLE_PAGO: 'Posible doble pago',
    RIESGO_DOBLE_PAGO: 'Riesgo de doble pago',
  };

  let datos = null;
  let bandeja = 'movimientos_sin_soporte';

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

  function filtros() {
    const q = new URLSearchParams();
    if (el('bancos-dif-desde').value) q.set('desde', el('bancos-dif-desde').value);
    if (el('bancos-dif-hasta').value) q.set('hasta', el('bancos-dif-hasta').value);
    return q.toString();
  }

  function cabecera(columnas) {
    const tr = d.createElement('tr');
    columnas.forEach(([t, derecha]) => tr.appendChild(nodo('th', t, derecha ? 'text-end' : '')));
    el('bancos-dif-cabecera').replaceChildren(tr);
  }

  function fila(celdas) {
    const tr = d.createElement('tr');
    celdas.forEach(([v, clase]) => {
      const td = d.createElement('td');
      if (clase) td.className = clase;
      if (v instanceof Node) td.appendChild(v); else td.textContent = v == null ? '' : v;
      tr.appendChild(td);
    });
    return tr;
  }

  function movimiento(m) {
    const div = d.createElement('div');
    div.append(nodo('div', m.descripcion, 'small'),
      nodo('div', m.cuenta + ' · extracto ' + m.extracto + (m.documento ? ' · doc. ' + m.documento : ''), 'small text-muted'));
    return div;
  }

  function pintar() {
    const cuerpo = el('bancos-dif-cuerpo');
    cuerpo.replaceChildren();
    d.querySelectorAll('#bancos-dif-vista [data-bandeja]').forEach((b) => {
      b.classList.toggle('active', b.dataset.bandeja === bandeja);
      b.setAttribute('aria-pressed', b.dataset.bandeja === bandeja ? 'true' : 'false');
    });
    const filas = (datos && datos[bandeja]) || [];
    el('bancos-dif-vacio').classList.toggle('d-none', filas.length > 0 || !datos);
    if (bandeja === 'movimientos_sin_soporte') {
      cabecera([['Fecha'], ['Movimiento'], ['Valor', 1], ['Por aplicar', 1], ['Conciliación bancaria'],
        ['Lectura del sistema'], ['Cliente'], ['Observación']]);
      filas.forEach((m) => cuerpo.appendChild(fila([
        [fecha(m.fecha), 'text-nowrap'], [movimiento(m)], [cop(m.valor), 'text-end erp-num text-nowrap'],
        [cop(m.disponible), 'text-end erp-num text-nowrap'], [badge(CONCILIACION, m.estado_conciliacion)],
        [LECTURA[m.lectura] || m.lectura, 'small'], [m.cliente ? m.cliente.nombre : '—', 'small'],
        [m.observacion, 'small text-muted']])));
    } else if (bandeja === 'soportes_sin_movimiento') {
      cabecera([['Fecha de pago'], ['Valor', 1], ['Remitente'], ['Asunto'], ['Pagador'], ['Referencia']]);
      filas.forEach((s) => cuerpo.appendChild(fila([
        [fecha(s.fecha_pago || s.recibido_en), 'text-nowrap'], [cop(s.valor), 'text-end erp-num text-nowrap'],
        [s.remitente, 'small'], [s.asunto, 'small'], [s.pagador || '—', 'small'], [s.referencia || '—', 'small']])));
    } else {
      cabecera([['Diferencia'], ['Detalle'], ['Fecha'], ['Movimiento'], ['Valor', 1], ['Conciliación bancaria']]);
      filas.forEach((x) => {
        const m = x.movimiento;
        const tipo = nodo('span', TIPO[x.tipo] || x.tipo,
          'erp-badge ' + (x.severidad === 'error' ? 'erp-badge--danger' : 'erp-badge--pending'));
        cuerpo.appendChild(fila([
          [tipo], [x.detalle, 'small'], [m ? fecha(m.fecha) : '—', 'text-nowrap'], [m ? movimiento(m) : '—'],
          [m ? cop(m.valor) : '', 'text-end erp-num text-nowrap'], [m ? badge(CONCILIACION, m.estado_conciliacion) : '']]));
      });
    }
  }

  async function consultar() {
    if (!http()) return;
    const err = el('bancos-dif-error');
    err.textContent = '';
    el('bancos-dif-aviso').textContent = 'Revisando extractos y soportes…';
    el('bancos-dif-exportar').href = API + 'exportar/?' + filtros();
    const r = await http().get(API + '?' + filtros());
    if (!r.ok || !r.data) {
      el('bancos-dif-aviso').textContent = '';
      const dato = r && r.data;
      err.textContent = dato && typeof dato === 'object'
        ? Object.values(dato).map((v) => (Array.isArray(v) ? v.join(' ') : String(v))).join(' ')
        : 'No se pudo consultar las diferencias.';
      return;
    }
    datos = r.data;
    const res = datos.resumen;
    ['movimientos_sin_soporte', 'soportes_sin_movimiento', 'discrepancias'].forEach((k) => {
      el('bancos-dif-n-' + k).textContent = res[k];
    });
    el('bancos-dif-aviso').textContent = res.movimientos_sin_soporte + ' movimientos por ' +
      cop(res.valor_movimientos_sin_soporte) + ' sin soporte · ' + res.abonos_no_cobro + ' abonos que no son cobros (intereses, reversos)';
    pintar();
  }

  function vista(nombre) {
    const dif = nombre === 'diferencias';
    const egr = nombre === 'egresos';
    el('bancos-corr-vista-propuestas').classList.toggle('d-none', dif || egr);
    el('bancos-dif-vista').classList.toggle('d-none', !dif);
    const vistaEgr = el('bancos-egr-vista');
    if (vistaEgr) vistaEgr.classList.toggle('d-none', !egr);
    el('bancos-corr-proponer').classList.toggle('d-none', dif || egr);
    d.querySelectorAll('#tab-pane-correlacion [data-vista]').forEach((b) => {
      b.classList.toggle('active', b.dataset.vista === nombre);
      b.setAttribute('aria-selected', b.dataset.vista === nombre ? 'true' : 'false');
    });
    if (dif && !datos) consultar();
  }

  function init() {
    const raiz = el('bancos-dif-vista');
    if (!raiz || raiz.dataset.listo) return;
    raiz.dataset.listo = '1';
    const hoy = new Date();
    el('bancos-dif-desde').value = iso(new Date(hoy.getFullYear(), 0, 1));
    el('bancos-dif-hasta').value = iso(hoy);
    el('bancos-dif-exportar').href = API + 'exportar/?' + filtros();
    d.querySelectorAll('#tab-pane-correlacion [data-vista]').forEach((b) => {
      b.addEventListener('click', () => vista(b.dataset.vista));
    });
    raiz.querySelectorAll('[data-bandeja]').forEach((b) => {
      b.addEventListener('click', () => { bandeja = b.dataset.bandeja; pintar(); });
    });
    el('bancos-dif-consultar').addEventListener('click', consultar);
    ['bancos-dif-desde', 'bancos-dif-hasta'].forEach((id) => el(id).addEventListener('change', () => {
      el('bancos-dif-exportar').href = API + 'exportar/?' + filtros();
    }));
  }

  w.Sintel = w.Sintel || {};
  w.Sintel.Bancos = w.Sintel.Bancos || {};
  w.Sintel.Bancos.CorrelacionDiferencias = { consultar, vista };

  d.addEventListener('DOMContentLoaded', init);
  d.addEventListener('htmx:afterSwap', init);
  init();
})(window, document);
