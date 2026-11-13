/**
 * revision_manual.js - Bandeja de revision manual de facturas con fecha de emision no confiable.
 * API: /api/v1/facturas/revision-manual/ (listar, xml, corregir, descartar). Todo texto del servidor se
 * pinta con textContent (nunca innerHTML).
 */
(function () {
  'use strict';
  const Http = window.Sintel && window.Sintel.Core && window.Sintel.Core.Http;
  if (!Http) return;
  const API = '/api/v1/facturas/revision-manual/';
  const FUENTES = [
    ['REPRESENTACION_GRAFICA', 'Representación gráfica (PDF) de la factura'],
    ['CORREO_PROVEEDOR', 'Confirmación escrita del emisor'],
    ['CONSULTA_DIAN', 'Consulta del documento en la DIAN (por CUFE)'],
    ['OTRO', 'Otro soporte'],
  ];
  const MOTIVOS = {
    fecha_emision_ausente: 'El XML no trae fecha de emisión',
    fecha_emision_invalida: 'La fecha del XML es inválida o imposible',
  };

  function el(tag, attrs, text) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => e.setAttribute(k, v));
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function mensaje(data) {
    if (!data) return 'Error desconocido.';
    if (data.errores) return Object.values(data.errores).join(' ');
    if (typeof data === 'string') return data;
    const partes = [];
    Object.values(data).forEach((v) => partes.push(Array.isArray(v) ? v.join(' ') : String(v)));
    return data.message || partes.join(' ');
  }
  function aviso(texto, tipo) {
    const box = document.getElementById('fact-rev-feedback');
    if (!box) return;
    box.textContent = texto || '';
    box.className = 'small mb-2 ' + (tipo === 'ok' ? 'text-success' : 'text-danger');
  }

  function tarjeta(r) {
    const card = el('div', { class: 'card mb-2' });
    const body = el('div', { class: 'card-body py-2' });
    const fila = el('div', { class: 'd-flex justify-content-between align-items-start' });
    const info = el('div');
    info.appendChild(el('div', { class: 'fw-semibold' }, `${r.numero || r.nombre_archivo || 'Documento'} · NIT emisor ${r.emisor_nit || '—'}`));
    info.appendChild(el('div', { class: 'small text-danger' }, MOTIVOS[r.motivo] || r.motivo));
    info.appendChild(el('div', { class: 'small text-muted' },
      `Origen: ${r.origen === 'CORREO' ? 'buzón de correo' : 'carga manual'} · intentos: ${r.intentos} · valor extraído: ${r.valor_extraido || '(vacío)'}`));
    fila.appendChild(info);
    fila.appendChild(el('span', { class: 'badge ' + (r.estado === 'PENDIENTE' ? 'bg-warning text-dark' : r.estado === 'CORREGIDA' ? 'bg-success' : 'bg-secondary') }, r.estado));
    body.appendChild(fila);

    if (r.estado !== 'PENDIENTE') {
      const nota = r.estado === 'CORREGIDA'
        ? `Fecha confirmada: ${(r.fecha_confirmada || '').slice(0, 10)} · fuente: ${r.fuente_soporte} · ${r.referencia_soporte}`
        : `Descartada: ${r.motivo_correccion}`;
      body.appendChild(el('div', { class: 'small mt-1' }, nota));
      card.appendChild(body);
      return card;
    }

    const acciones = el('div', { class: 'mt-2 d-flex gap-2' });
    const btnXml = el('button', { type: 'button', class: 'btn btn-outline-secondary btn-sm' }, 'Ver XML');
    const btnCorr = el('button', { type: 'button', class: 'btn btn-primary btn-sm solo-escritura' }, 'Confirmar fecha con soporte');
    const btnDesc = el('button', { type: 'button', class: 'btn btn-outline-danger btn-sm solo-escritura' }, 'Descartar');
    acciones.append(btnXml, btnCorr, btnDesc);
    body.appendChild(acciones);

    const xmlBox = el('pre', { class: 'small bg-light border rounded p-2 mt-2 d-none', style: 'max-height:240px;overflow:auto;white-space:pre-wrap;' });
    body.appendChild(xmlBox);
    btnXml.addEventListener('click', async () => {
      if (!xmlBox.classList.contains('d-none')) { xmlBox.classList.add('d-none'); return; }
      const res = await Http.request('GET', `${API}${r.uuid}/xml/`);
      if (!res.ok) { aviso(mensaje(res.data)); return; }
      xmlBox.textContent = res.data.xml_text;
      xmlBox.classList.remove('d-none');
    });

    const form = el('form', { class: 'mt-2 border-top pt-2 d-none', novalidate: '' });
    const fecha = el('input', { type: 'date', class: 'form-control form-control-sm mb-1', required: '' });
    fecha.max = new Date().toISOString().slice(0, 10);
    const fuente = el('select', { class: 'form-select form-select-sm mb-1' });
    FUENTES.forEach(([v, t]) => fuente.appendChild(el('option', { value: v }, t)));
    const ref = el('textarea', { class: 'form-control form-control-sm mb-1', rows: '2', placeholder: 'Referencia verificable del soporte (p. ej. «PDF SETT1001, recuadro Fecha de emisión»)' });
    const mot = el('textarea', { class: 'form-control form-control-sm mb-1', rows: '2', placeholder: 'Motivo de la corrección' });
    const enviar = el('button', { type: 'submit', class: 'btn btn-success btn-sm' }, 'Confirmar y cargar a Facturas');
    form.append(el('label', { class: 'small fw-semibold' }, 'Fecha de emisión que muestra el soporte'), fecha, fuente, ref, mot, enviar);
    body.appendChild(form);
    btnCorr.addEventListener('click', () => form.classList.toggle('d-none'));
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      enviar.disabled = true;
      const res = await Http.request('POST', `${API}${r.uuid}/corregir/`, {
        fecha_emision: fecha.value, fuente_soporte: fuente.value,
        referencia_soporte: ref.value.trim(), motivo: mot.value.trim(),
      });
      enviar.disabled = false;
      if (!res.ok) { aviso(mensaje(res.data)); return; }
      aviso('Factura cargada con la fecha confirmada.', 'ok');
      cargar();
    });

    const formDesc = el('form', { class: 'mt-2 border-top pt-2 d-none', novalidate: '' });
    const motDesc = el('textarea', { class: 'form-control form-control-sm mb-1', rows: '2', placeholder: 'Motivo para descartar (mín. 10 caracteres)' });
    const okDesc = el('button', { type: 'submit', class: 'btn btn-danger btn-sm' }, 'Confirmar descarte');
    formDesc.append(motDesc, okDesc);
    body.appendChild(formDesc);
    btnDesc.addEventListener('click', () => formDesc.classList.toggle('d-none'));
    formDesc.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      okDesc.disabled = true;
      const res = await Http.request('POST', `${API}${r.uuid}/descartar/`, { motivo: motDesc.value.trim() });
      okDesc.disabled = false;
      if (!res.ok) { aviso(mensaje(res.data)); return; }
      aviso('Documento descartado.', 'ok');
      cargar();
    });
    card.appendChild(body);
    return card;
  }

  async function cargar() {
    const lista = document.getElementById('fact-rev-lista');
    if (!lista) return;
    const estado = document.getElementById('fact-rev-filtro').value;
    const res = await Http.request('GET', API + (estado ? `?estado=${encodeURIComponent(estado)}` : ''));
    lista.replaceChildren();
    if (!res.ok) { aviso(mensaje(res.data)); return; }
    const filas = Array.isArray(res.data) ? res.data : (res.data.results || []);
    if (!filas.length) {
      lista.appendChild(el('p', { class: 'text-muted' }, 'No hay documentos en esta bandeja.'));
    }
    filas.forEach((r) => lista.appendChild(tarjeta(r)));
    const resumen = await Http.request('GET', API + 'resumen/');
    if (resumen.ok) document.getElementById('fact-rev-count').textContent = resumen.data.pendientes;
  }

  document.addEventListener('click', (e) => {
    const b = e.target.closest('[data-action="revision-manual"]');
    if (!b) return;
    const oc = document.getElementById('offcanvas-fact-revision');
    if (!oc) return;
    window.bootstrap.Offcanvas.getOrCreateInstance(oc).show();
    cargar();
  });
  document.addEventListener('change', (e) => { if (e.target.id === 'fact-rev-filtro') cargar(); });
  document.addEventListener('click', (e) => { if (e.target.closest('#fact-rev-refrescar')) cargar(); });
})();
