/**
 * Cartera: comprobantes de pago hallados en el correo.
 * Un correo es solo un CANDIDATO: la factura no cambia hasta que una persona lo confirma aqui.
 * Panel #cartera-offcanvas-soportes; todo texto del servidor entra por textContent.
 */
(function(w, d) {
    'use strict';

    w.AppCliente = w.AppCliente || {};

    const NIVEL = {
        ALTO: ['erp-badge--ok', 'Coincidencia alta'],
        MEDIO: ['erp-badge--info', 'Coincidencia media'],
        BAJO: ['erp-badge--pending', 'Coincidencia baja'],
    };
    const MEDIOS = [
        ['', 'Sin especificar'], ['TRANSFERENCIA', 'Transferencia'], ['CONSIGNACION', 'Consignación'],
        ['PSE', 'PSE'], ['EFECTIVO', 'Efectivo'], ['CHEQUE', 'Cheque'], ['OTRO', 'Otro'],
    ];

    const rol = () => ((d.querySelector('.ui-cartera') || {}).dataset || {}).rol || '';
    const puedeConfirmar = () => ['ADMIN', 'OPERADOR'].includes(rol());

    const COP = (v) => new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', minimumFractionDigits: 0 }).format(parseFloat(v) || 0);

    const fmtFecha = (iso) => {
        if (!iso) return '—';
        const [a, m, dd] = String(iso).slice(0, 10).split('-');
        return dd && m && a ? `${dd}/${m}/${a}` : String(iso);
    };
    // Fecha local (AAAA-MM-DD) de un instante ISO: la fecha de recepcion del correo en el buzon.
    const fechaLocal = (isoInstante) => {
        if (!isoInstante) return '';
        const f = new Date(isoInstante);
        if (isNaN(f.getTime())) return '';
        return `${f.getFullYear()}-${String(f.getMonth() + 1).padStart(2, '0')}-${String(f.getDate()).padStart(2, '0')}`;
    };

    function el(tag, opciones = {}, hijos = []) {
        const nodo = d.createElement(tag);
        if (opciones.clase) nodo.className = opciones.clase;
        if (opciones.texto != null) nodo.textContent = opciones.texto;
        Object.entries(opciones.attrs || {}).forEach(([k, v]) => nodo.setAttribute(k, v));
        hijos.forEach((h) => h && nodo.appendChild(h));
        return nodo;
    }

    const mostrar = (oc) => {
        if (w.UIManager && w.UIManager.handleOffcanvas) w.UIManager.handleOffcanvas(oc, 'show');
        else if (w.bootstrap) w.bootstrap.Offcanvas.getOrCreateInstance(oc).show();
    };

    function refrescarCartera() {
        const mod = w.AppCliente.cartera;
        if (!mod) return;
        if (mod.state && mod.state.table) mod.state.table.replaceData();
        if (mod.cargarCarteraKPIs) mod.cargarCarteraKPIs();
    }

    function textoError(res) {
        const data = res && res.data;
        if (!data) return 'No se pudo completar la operación.';
        if (typeof data === 'string') return data;
        return Object.entries(data).map(([k, v]) => {
            const lista = (Array.isArray(v) ? v : [v]).map((x) => (x && typeof x === 'object') ? Object.values(x).flat().join(' ') : String(x));
            return (k === 'detail' || k === 'non_field_errors' ? '' : k + ': ') + lista.join(' ');
        }).join(' · ');
    }

    function abrir(fila) {
        const oc = d.getElementById('cartera-offcanvas-soportes');
        const cuerpo = oc && oc.querySelector('.offcanvas-body');
        if (!cuerpo) return;
        oc.querySelector('.offcanvas-title').textContent = `Comprobante de la factura ${fila.numero_factura || ''}`;
        mostrar(oc);
        pintarLista(cuerpo, fila);
        cargarCandidatos(cuerpo, fila);
    }

    async function cargarCandidatos(cuerpo, fila) {
        const zona = cuerpo.querySelector('[data-soportes-lista]');
        if (!zona) return;
        zona.replaceChildren(el('div', { clase: 'text-center py-3 text-muted small', texto: 'Buscando comprobantes ya indexados…' }));
        const res = await w.AppCliente.carteraApi.soportesCandidatos(fila.uuid);
        if (!res.ok) {
            zona.replaceChildren(el('div', { clase: 'alert alert-danger small', texto: textoError(res) }));
            return;
        }
        const lista = Array.isArray(res.data) ? res.data : ((res.data && res.data.results) || []);
        pintarCandidatos(zona, cuerpo, fila, lista);
    }

    function pintarLista(cuerpo, fila) {
        cuerpo.replaceChildren();
        cuerpo.appendChild(el('div', { clase: 'small text-muted mb-2', texto: `${fila.cliente_nombre || ''} · saldo ${COP(fila.saldo)}` }));
        cuerpo.appendChild(el('div', { clase: 'alert alert-secondary py-2 small', attrs: { role: 'note' },
            texto: 'Un correo encontrado no es un pago. Revise el comprobante y confirme: solo entonces se aplica a la factura.' }));
        const boton = el('button', { clase: 'btn btn-outline-primary btn-sm mb-3', attrs: { type: 'button', id: 'cartera-soportes-buscar' } }, [
            el('i', { clase: 'bi bi-envelope me-1', attrs: { 'aria-hidden': 'true' } }),
            d.createTextNode('Buscar en el correo'),
        ]);
        const estado = el('span', { clase: 'small text-muted ms-2', attrs: { 'aria-live': 'polite' } });
        boton.addEventListener('click', async () => {
            boton.disabled = true;
            estado.className = 'small text-muted ms-2';
            estado.textContent = 'Revisando el buzón…';
            const res = await w.AppCliente.carteraApi.buscarSoportes(fila.uuid, {});
            boton.disabled = false;
            if (!res.ok) { estado.textContent = textoError(res); estado.className = 'small text-danger ms-2'; return; }
            const r = res.data || {};
            estado.textContent = `Revisados ${r.revisados ?? 0} correos, ${r.nuevos ?? 0} nuevos.` + (r.has_more ? ' Hay más correos: vuelva a buscar.' : '');
            const zona = cuerpo.querySelector('[data-soportes-lista]');
            if (zona) pintarCandidatos(zona, cuerpo, fila, r.candidatos || []);
        });
        cuerpo.append(el('div', {}, [boton, estado]), el('div', { attrs: { 'data-soportes-lista': '' } }));
    }

    function pintarCandidatos(zona, cuerpo, fila, candidatos) {
        zona.replaceChildren();
        if (!candidatos.length) {
            zona.appendChild(el('div', { clase: 'erp-empty', attrs: { style: 'display:block' } }, [
                el('strong', { texto: 'Sin comprobantes que coincidan' }),
                d.createTextNode('Pruebe «Buscar en el correo» o registre el pago a mano.'),
            ]));
            return;
        }
        candidatos.forEach((c) => {
            const [claseNivel, textoNivel] = NIVEL[c.nivel] || NIVEL.BAJO;
            const usar = el('button', { clase: 'btn btn-primary btn-sm mt-2', texto: 'Usar este comprobante', attrs: { type: 'button' } });
            usar.addEventListener('click', () => pintarConfirmacion(cuerpo, fila, c));
            zona.appendChild(el('div', { clase: 'border rounded p-2 mb-2' }, [
                el('div', { clase: 'd-flex justify-content-between align-items-start gap-2' }, [
                    el('div', { clase: 'fw-semibold erp-num', texto: c.monto ? COP(c.monto) : 'Valor no identificado' }),
                    el('span', { clase: 'erp-badge ' + claseNivel, texto: textoNivel }),
                ]),
                el('div', { clase: 'small', texto: c.asunto || '(sin asunto)' }),
                el('div', { clase: 'small text-muted', texto: `De ${c.remitente || '—'} · recibido ${fmtFecha(fechaLocal(c.recibido_en))}` }),
                el('div', { clase: 'small text-muted', texto: `Fecha en el comprobante: ${c.fecha_pago ? fmtFecha(c.fecha_pago) : 'no identificada'}` + (c.nombre_adjunto ? ` · ${c.nombre_adjunto}` : '') }),
                el('ul', { clase: 'small mb-0 ps-3 mt-1' }, (c.razones || []).map((r) => el('li', { texto: r }))),
                puedeConfirmar() ? usar : null,
            ]));
        });
    }

    function pintarConfirmacion(cuerpo, fila, c) {
        const saldo = parseFloat(fila.saldo) || 0;
        const detectado = parseFloat(c.monto) || 0;
        const sugerido = detectado > 0 ? detectado : saldo;  // lo recibido; el abono se ajusta al saldo
        const fechaComprobante = c.fecha_pago || '';
        const fechaCorreo = fechaLocal(c.recibido_en);
        const fechaInicial = fechaComprobante || fechaCorreo;
        const origen = fechaComprobante ? 'Fecha leída del comprobante.'
            : fechaCorreo ? 'El comprobante no trae fecha: se propone la de recepción del correo.'
                : 'No hay fecha en el comprobante ni en el correo: indíquela.';
        let fechaTocada = false;
        cuerpo.replaceChildren();

        const campo = (id, etiqueta, control, ayuda) => el('div', { clase: 'mb-3' }, [
            el('label', { clase: 'form-label', texto: etiqueta, attrs: { for: id } }), control,
            ayuda ? el('div', { clase: 'form-text', texto: ayuda }) : null]);
        const valor = el('input', { clase: 'form-control erp-num', attrs: { id: 'cartera-soporte-valor', type: 'number',
            min: '0.01', step: '0.01', value: String(sugerido) } });
        const ajuste = el('div', { clase: 'small text-warning-emphasis fw-semibold mb-3', attrs: { 'aria-live': 'polite' } });
        const pintarAjuste = () => {
            const v = parseFloat(valor.value) || 0;
            ajuste.textContent = v > 0 ? w.AppCliente.ajusteAlSaldo(v, saldo).aviso : '';
        };
        valor.addEventListener('input', pintarAjuste);
        pintarAjuste();
        const fecha = el('input', { clase: 'form-control', attrs: { id: 'cartera-soporte-fecha', type: 'date', value: fechaInicial } });
        fecha.addEventListener('input', () => { fechaTocada = true; });
        const medio = el('select', { clase: 'form-select', attrs: { id: 'cartera-soporte-medio' } },
            MEDIOS.map(([v, t]) => el('option', { texto: t, attrs: { value: v } })));
        const referencia = el('input', { clase: 'form-control', attrs: { id: 'cartera-soporte-referencia', type: 'text', maxlength: '60', value: c.referencia || '' } });
        const error = el('div', { clase: 'alert alert-danger py-2 small d-none', attrs: { role: 'alert' } });
        const volver = el('button', { clase: 'btn btn-outline-secondary', texto: 'Volver', attrs: { type: 'button' } });
        const confirmar = el('button', { clase: 'btn btn-primary', texto: 'Confirmar y aplicar pago', attrs: { type: 'button' } });

        cuerpo.append(
            el('div', { clase: 'border rounded p-2 mb-3 small' }, [
                el('div', { clase: 'fw-semibold', texto: 'Datos extraídos del correo (sin validar)' }),
                el('div', { texto: `De ${c.remitente || '—'} · ${c.asunto || '(sin asunto)'}` }),
                el('div', { texto: `Valor detectado: ${c.monto ? COP(c.monto) : 'no identificado'} · fecha en el comprobante: ${c.fecha_pago ? fmtFecha(c.fecha_pago) : 'no identificada'}` }),
            ]),
            el('h3', { clase: 'h6', texto: 'Datos que usted confirma' }),
            campo('cartera-soporte-valor', 'Valor recibido para esta factura', valor, `Saldo pendiente: ${COP(saldo)}. Si lo supera, se abona solo el saldo.`),
            ajuste,
            campo('cartera-soporte-fecha', 'Fecha efectiva del pago', fecha, origen),
            campo('cartera-soporte-medio', 'Medio de pago', medio),
            campo('cartera-soporte-referencia', 'Referencia', referencia),
            error,
            el('div', { clase: 'd-flex gap-2 justify-content-end' }, [volver, confirmar]),
        );
        volver.addEventListener('click', () => { pintarLista(cuerpo, fila); cargarCandidatos(cuerpo, fila); });
        confirmar.addEventListener('click', async () => {
            const v = parseFloat(valor.value);
            const fallo = (m) => { error.textContent = m; error.classList.remove('d-none'); };
            error.classList.add('d-none');
            if (!(v > 0)) return fallo('Indique un valor mayor a cero.');
            if (!fecha.value) return fallo('Indique la fecha efectiva del pago.');
            confirmar.disabled = true; volver.disabled = true;
            const payload = { soporte_uuid: c.uuid, aplicaciones: [{ cartera_uuid: fila.uuid, valor: v.toFixed(2) }] };
            // Solo se envia la fecha si la persona la cambio: si no, el servidor decide el origen.
            if (fechaTocada || !fechaInicial) payload.fecha = fecha.value;
            if (medio.value) payload.medio = medio.value;
            if (referencia.value.trim()) payload.referencia = referencia.value.trim();
            const res = await w.AppCliente.carteraApi.confirmarSoporte(payload);
            if (!res.ok) { confirmar.disabled = false; volver.disabled = false; fallo(textoError(res)); return; }
            if (w.UIManager && w.UIManager.success) w.UIManager.success('Pago registrado desde el comprobante');
            refrescarCartera();
            pintarResultado(cuerpo, res.data || {});
        });
    }

    function pintarResultado(cuerpo, ev) {
        cuerpo.replaceChildren();
        const adjuntoTxt = ev.adjunto_estado === 'GUARDADO' ? 'El adjunto original quedó guardado.'
            : ev.adjunto_estado === 'SIN_ADJUNTO' ? 'El correo no traía adjunto.'
                : 'No se pudo recuperar el adjunto del buzón; el pago sí quedó registrado.';
        const enlace = (href, texto) => el('a', { clase: 'btn btn-outline-primary btn-sm', texto, attrs: { href, target: '_blank', rel: 'noopener' } });
        cuerpo.append(
            el('div', { clase: 'alert alert-success small', attrs: { role: 'status' },
                texto: `Pago aplicado con fecha efectiva ${fmtFecha(ev.fecha_efectiva)}.` }),
            el('p', { clase: 'small text-muted', texto: adjuntoTxt }),
            el('div', { clase: 'd-flex gap-2 flex-wrap' }, [
                ev.pdf ? enlace(ev.pdf, 'Ver soporte en PDF') : null,
                ev.adjunto ? enlace(ev.adjunto, 'Descargar adjunto original') : null,
            ]),
        );
    }

    d.addEventListener('click', (e) => {
        const boton = e.target.closest('[data-cartera-accion="soportes"]');
        if (!boton || !puedeConfirmar()) return;
        const mod = w.AppCliente.cartera;
        const filas = (mod && mod.state && mod.state.table) ? mod.state.table.getRows().map((r) => r.getData()) : [];
        const fila = filas.find((r) => r.uuid === boton.dataset.uuid);
        if (fila) abrir(fila);
    });

    w.AppCliente.carteraSoportes = { abrir };
})(window, document);
