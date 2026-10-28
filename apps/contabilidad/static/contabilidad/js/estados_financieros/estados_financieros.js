/**
 * Pantalla de estados financieros NIIF: pinta las tablas que entrega la API
 * (/asientos-contables/reporte-estados-financieros/) y enlaza la descarga en Excel y PDF.
 */
(function () {
  'use strict';
  const BASE = '/api/v1/contabilidad/asientos-contables/';
  const $ = (id) => document.getElementById(id);

  function esc(valor) {
    const d = document.createElement('div');
    d.textContent = valor == null ? '' : String(valor);
    return d.innerHTML;
  }

  function formato(valor, tipo) {
    if (valor === null || valor === undefined || valor === '') return '';
    const n = Number(valor);
    if (!Number.isFinite(n)) return esc(valor);
    const texto = new Intl.NumberFormat('es-CO', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
    const mostrado = tipo === 'porcentaje' ? texto + ' %' : texto;
    return n < 0 ? '<span class="ctb-ef-neg">' + esc(mostrado) + '</span>' : esc(mostrado);
  }

  function fechaLarga(iso) {
    const [a, m, d] = iso.split('-');
    return d + '/' + m + '/' + a;
  }

  function tabla(t) {
    const unaColumna = t.columnas.length === 1;
    let html = '<div class="card border-0 shadow-sm"><div class="card-body">';
    html += '<h6 class="fw-bold mb-0">' + esc(t.titulo) + '</h6>';
    if (t.subtitulo) html += '<div class="text-muted small mb-2">' + esc(t.subtitulo) + '</div>';
    html += '<div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0 ctb-ef-tabla">';
    if (!unaColumna) {
      html += '<thead><tr>' + t.columnas.map(([titulo, tipo]) =>
        '<th class="' + (tipo === 'texto' ? '' : 'num') + '">' + esc(titulo) + '</th>').join('') + '</tr></thead>';
    }
    html += '<tbody>' + t.filas.map(([estilo, celdas]) =>
      '<tr class="ctb-ef-' + esc(estilo) + '">' + celdas.map((v, i) => {
        const tipo = t.columnas[i][1];
        if (tipo === 'texto') return '<td class="' + (unaColumna ? 'ctb-ef-texto' : '') + '">' + esc(v) + '</td>';
        return '<td class="num">' + formato(v, tipo) + '</td>';
      }).join('') + '</tr>').join('') + '</tbody></table></div>';
    (t.pie || []).forEach((p) => {
      const alerta = p.indexOf('ATENCIÓN') === 0;
      html += '<div class="small mt-2 ' + (alerta ? 'text-danger fw-semibold' : 'text-muted') + '">'
        + '<i class="bi ' + (alerta ? 'bi-exclamation-triangle' : 'bi-check-circle') + ' me-1"></i>' + esc(p) + '</div>';
    });
    return html + '</div></div>';
  }

  function pintar(paquete) {
    $('ctb-ef-empresa').textContent = paquete.empresa
      ? paquete.empresa + (paquete.nit ? ' · NIT ' + paquete.nit : '') + ' · al ' + fechaLarga(paquete.corte)
      : 'Al ' + fechaLarga(paquete.corte);
    // Los tres estados principales van en pestanas; las notas se agrupan en una sola.
    const principales = paquete.tablas.slice(0, 3);
    const notas = paquete.tablas.slice(3);
    const secciones = principales.map((t) => ({ nombre: t.titulo.replace('Estado de ', ''), html: tabla(t) }));
    secciones.push({
      nombre: 'Notas',
      html: '<div class="d-grid gap-3">' + notas.map(tabla).join('') + '</div>',
    });
    $('ctb-ef-tabs').innerHTML = secciones.map((s, i) =>
      '<li class="nav-item" role="presentation"><button type="button" class="nav-link' + (i === 0 ? ' active' : '')
      + '" data-bs-toggle="pill" data-bs-target="#ctb-ef-panel-' + i + '" role="tab">' + esc(s.nombre) + '</button></li>').join('');
    $('ctb-ef-paneles').innerHTML = '<div class="tab-content">' + secciones.map((s, i) =>
      '<div class="tab-pane fade' + (i === 0 ? ' show active' : '') + '" id="ctb-ef-panel-' + i + '" role="tabpanel">'
      + s.html + '</div>').join('') + '</div>';
    $('ctb-ef-contenido').hidden = false;
  }

  function estado(icono, titulo, detalle) {
    const el = $('ctb-ef-estado');
    el.hidden = false;
    el.innerHTML = '<i class="bi ' + icono + '"></i><strong>' + esc(titulo) + '</strong>' + esc(detalle);
  }

  function enlaces(parametros) {
    ['xlsx', 'pdf'].forEach((f) => {
      const a = $('ctb-ef-' + f);
      a.href = BASE + 'reporte-estados-financieros-export/?' + parametros + '&formato=' + f;
      a.classList.remove('disabled');
      a.removeAttribute('aria-disabled');
    });
  }

  async function generar() {
    const corte = $('ctb-ef-corte').value;
    if (!corte) {
      estado('bi-calendar-event', 'Falta la fecha de corte', 'Elige hasta qué fecha quieres los estados.');
      $('ctb-ef-contenido').hidden = true;
      return;
    }
    const sin = $('ctb-ef-sin-comparativo').checked;
    const parametros = 'corte=' + encodeURIComponent(corte) + (sin ? '&sin_comparativo=true' : '');
    const boton = $('ctb-ef-generar');
    boton.disabled = true;
    estado('bi-hourglass-split', 'Generando los estados…', 'Esto toma unos segundos.');
    $('ctb-ef-contenido').hidden = true;
    try {
      const res = await window.Sintel.Core.Http.get(BASE + 'reporte-estados-financieros/?' + parametros);
      if (!res.ok) throw new Error('No se pudieron generar los estados financieros.');
      pintar(res.data);
      $('ctb-ef-estado').hidden = true;
      enlaces(parametros);
    } catch (e) {
      estado('bi-exclamation-triangle', 'No se pudieron generar los estados', e.message || 'Intenta de nuevo.');
    } finally {
      boton.disabled = false;
    }
  }

  function init() {
    if (!$('ui-contabilidad-estados-financieros')) return;
    $('ctb-ef-corte').value = new Date().getFullYear() + '-12-31';
    $('ctb-ef-generar').addEventListener('click', generar);
    document.querySelectorAll('#ctb-ef-xlsx, #ctb-ef-pdf').forEach((a) =>
      a.addEventListener('click', (ev) => { if (a.classList.contains('disabled')) ev.preventDefault(); }));
  }
  document.addEventListener('DOMContentLoaded', init);
})();
