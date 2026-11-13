/**
 * cuentas_pagar_soportes.js - Comprobantes de pago saliente hallados en el correo (Entrega 4 de CxP).
 * Simetrico de clientes.cartera.soportes.js. Un correo encontrado es solo un CANDIDATO: la factura no cambia
 * hasta que la persona registra el pago con ese comprobante (cuentas_pagar_editor.js llama a confirmar-soporte/).
 * Todo texto del servidor entra por textContent.
 */
(function (w, d) {
  'use strict';

  const API_URL = '/api/v1/proveedores/cuentas-pagar/';
  const NIVEL = {
    ALTO: ['erp-badge--ok', 'Coincidencia alta'],
    MEDIO: ['erp-badge--info', 'Coincidencia media'],
    BAJO: ['erp-badge--pending', 'Coincidencia baja']
  };

  const COP = (v) => '$' + Math.round(Number(v) || 0).toLocaleString('es-CO');
  const fmtFecha = (iso) => {
    if (!iso) return '—';
    const [a, m, dd] = String(iso).slice(0, 10).split('-');
    return dd && m && a ? `${dd}/${m}/${a}` : String(iso);
  };
  // Fecha local (AAAA-MM-DD) de un instante ISO: la fecha de recepcion del correo en el buzon.
  const fechaLocal = (iso) => {
    if (!iso) return '';
    const f = new Date(iso);
    if (isNaN(f.getTime())) return '';
    return `${f.getFullYear()}-${String(f.getMonth() + 1).padStart(2, '0')}-${String(f.getDate()).padStart(2, '0')}`;
  };
  const csrf = () => w.Sintel?.CSRFToken || d.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

  function el(tag, opciones, hijos) {
    const o = opciones || {};
    const n = d.createElement(tag);
    if (o.clase) n.className = o.clase;
    if (o.texto != null) n.textContent = o.texto;
    Object.entries(o.attrs || {}).forEach(([k, v]) => n.setAttribute(k, v));
    (hijos || []).forEach((h) => h && n.appendChild(h));
    return n;
  }

  function textoError(data, respaldo) {
    if (!data) return respaldo;
    if (typeof data === 'string') return data;
    if (data.detail) return textoError(data.detail, respaldo);
    const partes = [];
    Object.keys(data).forEach((k) => {
      if (k === 'code') return;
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

  const raiz = () => d.querySelector('#cxp-soportes-correo');
  const lista = () => d.querySelector('#cxp-soportes-lista');
  const estado = (texto, error) => {
    const e = d.querySelector('#cxp-soportes-estado');
    if (!e) return;
    e.textContent = texto || '';
    e.className = 'small ms-2 ' + (error ? 'text-danger' : 'text-muted');
  };

  function pintarCandidatos(candidatos) {
    const zona = lista();
    if (!zona) return;
    zona.replaceChildren();
    if (!candidatos.length) {
      zona.appendChild(el('div', { clase: 'small text-muted', texto: 'Sin comprobantes que coincidan. Prueba de nuevo o registra el pago a mano.' }));
      return;
    }
    candidatos.forEach((c) => {
      const [claseNivel, textoNivel] = NIVEL[c.nivel] || NIVEL.BAJO;
      const usar = el('button', { clase: 'btn btn-primary btn-sm mt-2', texto: 'Usar este comprobante', attrs: { type: 'button' } });
      usar.addEventListener('click', () => usarComprobante(c));
      zona.appendChild(el('div', { clase: 'border rounded p-2 mb-2 small' }, [
        el('div', { clase: 'd-flex justify-content-between align-items-start gap-2' }, [
          el('div', { clase: 'fw-semibold erp-num', texto: c.monto ? COP(c.monto) : 'Valor no identificado' }),
          el('span', { clase: 'erp-badge ' + claseNivel, texto: textoNivel })
        ]),
        el('div', { texto: c.asunto || '(sin asunto)' }),
        el('div', { clase: 'text-muted', texto: `De ${c.remitente || '—'} · recibido ${fmtFecha(fechaLocal(c.recibido_en))}` }),
        el('div', { clase: 'text-muted', texto: `Fecha en el comprobante: ${c.fecha_pago ? fmtFecha(c.fecha_pago) : 'no identificada'}` + (c.nombre_adjunto ? ` · ${c.nombre_adjunto}` : '') }),
        el('ul', { clase: 'mb-0 ps-3 mt-1' }, (c.razones || []).map((r) => el('li', { texto: r }))),
        usar
      ]));
    });
  }

  /** Rellena el formulario con lo leido del comprobante; la persona lo revisa y registra el pago. */
  function usarComprobante(c) {
    const form = d.querySelector('#form-abono-cuentas-pagar');
    const r = raiz();
    if (!form || !r) return;
    const saldo = parseFloat(r.dataset.saldo) || 0;
    const detectado = parseFloat(c.monto) || 0;
    const sugerido = detectado > 0 ? Math.min(detectado, saldo) : saldo;
    const monto = form.querySelector('#monto_abono_cuentas_pagar');
    const fecha = form.querySelector('#fecha_abono_cuentas_pagar');
    const medio = form.querySelector('#medio_abono_cuentas_pagar');
    const referencia = form.querySelector('#referencia_abono_cuentas_pagar');
    if (monto) monto.value = String(sugerido);
    const propuesta = c.fecha_pago || fechaLocal(c.recibido_en);
    if (fecha) {
      fecha.value = propuesta || '';
      fecha.dataset.propuesta = propuesta || '';
    }
    if (medio && /PSE/i.test(c.banco || '')) medio.value = 'PSE';
    if (referencia && c.referencia) referencia.value = c.referencia;
    d.querySelector('#soporte_correo_cuentas_pagar').value = c.uuid;
    const origen = c.fecha_pago ? 'la fecha leída del comprobante'
      : propuesta ? 'la fecha de recepción del correo (el comprobante no trae fecha)'
        : 'ninguna: indica la fecha del pago';
    const aviso = d.querySelector('#cxp-soportes-usando');
    aviso.replaceChildren(
      d.createTextNode(`Usando el comprobante «${c.asunto || 'sin asunto'}» (${c.monto ? COP(c.monto) : 'valor no identificado'}). Fecha: ${origen}. `
        + 'Revisa los datos y pulsa «Registrar pago». '),
      (() => {
        const quitar = el('button', { clase: 'btn btn-link btn-sm p-0 align-baseline', texto: 'Quitar', attrs: { type: 'button' } });
        quitar.addEventListener('click', quitarComprobante);
        return quitar;
      })()
    );
    aviso.classList.remove('d-none');
    lista()?.replaceChildren();
    estado('');
  }

  function quitarComprobante() {
    const campo = d.querySelector('#soporte_correo_cuentas_pagar');
    if (campo) campo.value = '';
    const fecha = d.querySelector('#fecha_abono_cuentas_pagar');
    if (fecha) delete fecha.dataset.propuesta;
    d.querySelector('#cxp-soportes-usando')?.classList.add('d-none');
  }

  async function buscar(btn) {
    const r = raiz();
    if (!r) return;
    const uuid = r.dataset.cxpUuid;
    btn.disabled = true;
    estado('Buscando comprobantes ya indexados…');
    try {
      let res = await llamar('GET', `${API_URL}${uuid}/soportes-candidatos/`);
      if (!res.ok) {
        estado(textoError(res.data, 'No se pudieron consultar los comprobantes.'), true);
        return;
      }
      let candidatos = Array.isArray(res.data) ? res.data : [];
      if (!candidatos.length) {
        // Nada indexado que sirva: se pide a Bancos que revise el buzon (solo lectura).
        estado('Revisando el buzón de correo…');
        res = await llamar('POST', `${API_URL}${uuid}/buscar-soportes/`, {});
        if (!res.ok) {
          estado(textoError(res.data, 'No se pudo consultar el buzón de correo.'), true);
          return;
        }
        const resumen = res.data || {};
        candidatos = resumen.candidatos || [];
        estado(`Revisados ${resumen.revisados ?? 0} correos, ${resumen.nuevos ?? 0} nuevos.`
          + (resumen.has_more ? ' Hay más correos: vuelve a buscar.' : ''));
      } else {
        estado(`${candidatos.length} comprobante(s) posible(s).`);
      }
      pintarCandidatos(candidatos);
    } finally {
      btn.disabled = false;
    }
  }

  d.addEventListener('click', (e) => {
    const btn = e.target.closest('#btn-buscar-soportes-cxp');
    if (btn) {
      e.preventDefault();
      buscar(btn);
    }
  });

  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  w.Sintel.Proveedores.CuentasPagarSoportes = { buscar: buscar, quitar: quitarComprobante };
})(window, document);
