/**
 * Cartera: registro manual de pagos e historial (con reverso para ADMIN).
 * Los botones los pinta la tabla (clientes.cartera.js) con data-cartera-accion; aqui se abren los
 * offcanvas #cartera-offcanvas-pago y #cartera-offcanvas-historial. Todo texto del servidor entra
 * por textContent (nunca innerHTML).
 */
(function(w, d) {
    'use strict';

    w.AppCliente = w.AppCliente || {};

    const MEDIOS = [
        ['', 'Sin especificar'], ['TRANSFERENCIA', 'Transferencia'], ['CONSIGNACION', 'Consignación'],
        ['PSE', 'PSE'], ['EFECTIVO', 'Efectivo'], ['CHEQUE', 'Cheque'], ['OTRO', 'Otro'],
    ];
    const ESTADO_PAGO = { CONFIRMADO: 'Confirmado', REVERSADO: 'Reversado' };
    const ORIGEN = {
        MANUAL: 'Registrado a mano', BANCOS: 'Conciliación bancaria',
        HISTORICO: 'Cobro histórico', CORREO: 'Soporte de correo',
    };

    const rol = () => (d.querySelector('.ui-cartera') || {}).dataset?.rol || '';
    const puedeRegistrar = () => ['ADMIN', 'OPERADOR'].includes(rol());
    const esAdmin = () => rol() === 'ADMIN';

    const COP = (v) => (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
        ? w.DOMUtils.formatCurrency(parseFloat(v) || 0, { minimumFractionDigits: 0 })
        : new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', minimumFractionDigits: 0 }).format(parseFloat(v) || 0);

    const fmtFecha = (iso) => {
        if (!iso) return '—';
        const [a, m, dd] = String(iso).slice(0, 10).split('-');
        return dd && m && a ? `${dd}/${m}/${a}` : String(iso);
    };

    // Igual que el servidor (business_service.valor_a_aplicar): si lo recibido supera el saldo, o le faltan
    // menos de un peso, se abona el saldo. La usa tambien el panel de comprobantes del correo.
    const ajusteAlSaldo = (recibido, saldo) => {
        const falta = Math.round((saldo - recibido) * 100);
        const abono = falta < 100 ? saldo : recibido;
        const aviso = falta === 0 || abono !== saldo ? ''
            : `Recibido ${COP(recibido)}: se abona el saldo ${COP(saldo)} y la factura queda cobrada`
                + ` (${falta < 0 ? 'sobran' : 'se ajustan'} ${COP(Math.abs(falta) / 100)}).`;
        return { abono, aviso };
    };
    w.AppCliente.ajusteAlSaldo = ajusteAlSaldo;

    // ── Utilidades de DOM (todo con textContent) ──────────────────────────────
    function el(tag, opciones = {}, hijos = []) {
        const nodo = d.createElement(tag);
        if (opciones.clase) nodo.className = opciones.clase;
        if (opciones.texto != null) nodo.textContent = opciones.texto;
        Object.entries(opciones.attrs || {}).forEach(([k, v]) => nodo.setAttribute(k, v));
        hijos.forEach((h) => h && nodo.appendChild(h));
        return nodo;
    }

    function mostrar(offcanvas) {
        if (w.UIManager?.handleOffcanvas) w.UIManager.handleOffcanvas(offcanvas, 'show');
        else if (w.bootstrap) w.bootstrap.Offcanvas.getOrCreateInstance(offcanvas).show();
    }

    function ocultar(offcanvas) {
        if (w.UIManager?.handleOffcanvas) w.UIManager.handleOffcanvas(offcanvas, 'hide');
        else if (w.bootstrap) w.bootstrap.Offcanvas.getInstance(offcanvas)?.hide();
    }

    function refrescarCartera() {
        const mod = w.AppCliente.cartera;
        if (!mod) return;
        if (mod.state?.table) mod.state.table.replaceData();
        mod.cargarCarteraKPIs?.();
    }

    function mensajesDeError(res) {
        // 400/422 de DRF: {campo: [msg]} o {detail: msg}
        const data = res?.data;
        if (!data) return { _general: ['No se pudo completar la operación.'] };
        if (typeof data === 'string') return { _general: [data] };
        const salida = {};
        Object.entries(data).forEach(([k, v]) => {
            const lista = Array.isArray(v) ? v : [v];
            salida[k === 'detail' || k === 'non_field_errors' ? '_general' : k] = lista.map((x) =>
                (x && typeof x === 'object') ? Object.values(x).flat().join(' ') : String(x));
        });
        return salida;
    }

    // ── Registrar pago ────────────────────────────────────────────────────────
    function abrirPago(fila) {
        const oc = d.getElementById('cartera-offcanvas-pago');
        const cuerpo = oc && oc.querySelector('.offcanvas-body');
        if (!cuerpo) return;
        const saldo = parseFloat(fila.saldo) || 0;
        const hoy = new Date();
        const hoyIso = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, '0')}-${String(hoy.getDate()).padStart(2, '0')}`;
        cuerpo.replaceChildren();

        const resumen = el('div', { clase: 'border rounded p-2 mb-3 small' }, [
            el('div', { clase: 'fw-semibold', texto: fila.cliente_nombre || '—' }),
            el('div', { clase: 'text-muted', texto: `Factura ${fila.numero_factura || '—'} · vence ${fmtFecha(fila.fecha_vencimiento)}` }),
            el('div', { clase: 'd-flex justify-content-between mt-2' }, [
                el('span', { texto: 'Saldo pendiente' }),
                el('strong', { clase: 'erp-num', texto: COP(saldo) }),
            ]),
        ]);

        const campo = (id, etiqueta, control, ayuda) => el('div', { clase: 'mb-3' }, [
            el('label', { clase: 'form-label', texto: etiqueta, attrs: { for: id } }),
            control,
            el('div', { clase: 'invalid-feedback', attrs: { 'data-error-de': id } }),
            ayuda ? el('div', { clase: 'form-text', texto: ayuda }) : null,
        ]);
        const valor = el('input', { clase: 'form-control erp-num', attrs: {
            id: 'cartera-pago-valor', type: 'number', min: '0.01', step: '0.01',
            value: String(saldo), required: 'required', inputmode: 'decimal' } });
        const fecha = el('input', { clase: 'form-control', attrs: {
            id: 'cartera-pago-fecha', type: 'date', max: hoyIso, value: hoyIso, required: 'required' } });
        const medio = el('select', { clase: 'form-select', attrs: { id: 'cartera-pago-medio' } },
            MEDIOS.map(([v, t]) => el('option', { texto: t, attrs: { value: v } })));
        const referencia = el('input', { clase: 'form-control', attrs: {
            id: 'cartera-pago-referencia', type: 'text', maxlength: '60', autocomplete: 'off' } });
        const obs = el('textarea', { clase: 'form-control', attrs: {
            id: 'cartera-pago-observaciones', rows: '2', maxlength: '300' } });

        const despues = el('div', { clase: 'small mb-3', attrs: { 'aria-live': 'polite' } });
        const pintarDespues = () => {
            const v = parseFloat(valor.value) || 0;
            const { abono, aviso } = v > 0 ? ajusteAlSaldo(v, saldo) : { abono: 0, aviso: '' };
            const restante = Math.round((saldo - abono) * 100) / 100;
            despues.textContent = aviso
                || `Saldo después del pago: ${COP(restante)}${restante <= 0 ? ' (queda cobrada)' : ''}`;
            despues.className = 'small mb-3 ' + (aviso ? 'text-warning-emphasis fw-semibold' : 'text-muted');
        };
        valor.addEventListener('input', pintarDespues);
        pintarDespues();

        const errorGeneral = el('div', { clase: 'alert alert-danger py-2 small d-none', attrs: { role: 'alert' } });
        const revisar = el('button', { clase: 'btn btn-primary', texto: 'Revisar pago', attrs: { type: 'submit' } });
        const cancelar = el('button', { clase: 'btn btn-outline-secondary', texto: 'Cancelar',
            attrs: { type: 'button', 'data-bs-dismiss': 'offcanvas' } });

        const form = el('form', { attrs: { novalidate: 'novalidate', id: 'cartera-pago-form' } }, [
            campo('cartera-pago-valor', 'Valor recibido', valor, 'Si supera el saldo, se abona solo el saldo.'),
            campo('cartera-pago-fecha', 'Fecha del pago', fecha, 'La fecha en que el cliente pagó, no la de hoy si fue antes.'),
            campo('cartera-pago-medio', 'Medio de pago', medio),
            campo('cartera-pago-referencia', 'Referencia bancaria', referencia, 'Número de transacción o comprobante; evita duplicar el pago.'),
            campo('cartera-pago-observaciones', 'Observaciones', obs),
            despues, errorGeneral,
            el('div', { clase: 'd-flex gap-2 justify-content-end' }, [cancelar, revisar]),
        ]);

        const limpiarErrores = () => {
            form.querySelectorAll('.is-invalid').forEach((n) => n.classList.remove('is-invalid'));
            form.querySelectorAll('[data-error-de]').forEach((n) => { n.textContent = ''; });
            errorGeneral.classList.add('d-none');
        };
        const pintarErrores = (res) => {
            const errores = mensajesDeError(res);
            const mapa = { valor: 'cartera-pago-valor', fecha: 'cartera-pago-fecha', medio: 'cartera-pago-medio',
                referencia: 'cartera-pago-referencia', observaciones: 'cartera-pago-observaciones' };
            const generales = [];
            Object.entries(errores).forEach(([k, msgs]) => {
                const id = mapa[k];
                const destino = id && form.querySelector(`[data-error-de="${id}"]`);
                if (destino) {
                    form.querySelector('#' + id).classList.add('is-invalid');
                    destino.textContent = msgs.join(' ');
                } else {
                    generales.push(msgs.join(' '));
                }
            });
            if (generales.length) {
                errorGeneral.textContent = generales.join(' ');
                errorGeneral.classList.remove('d-none');
            }
        };

        // Paso 1: validar y mostrar el resumen; paso 2: confirmar y enviar.
        form.addEventListener('submit', (e) => {
            e.preventDefault();
            limpiarErrores();
            const v = parseFloat(valor.value);
            if (!(v > 0)) { pintarErrores({ data: { valor: ['Indique un valor mayor a cero.'] } }); return; }
            if (!fecha.value) { pintarErrores({ data: { fecha: ['Indique la fecha del pago.'] } }); return; }
            mostrarConfirmacion({ v, saldo, fila, form, fecha: fecha.value, medio: medio.value,
                referencia: referencia.value.trim(), observaciones: obs.value.trim(), cuerpo, pintarErrores });
        });

        cuerpo.append(resumen, form);
        oc.querySelector('.offcanvas-title').textContent = 'Registrar pago';
        mostrar(oc);
        setTimeout(() => valor.focus(), 350);
    }

    function mostrarConfirmacion(ctx) {
        const { v, saldo, fila, form, cuerpo } = ctx;
        const filaDato = (k, val) => el('div', { clase: 'd-flex justify-content-between py-1 border-bottom small' }, [
            el('span', { clase: 'text-muted', texto: k }), el('span', { clase: 'fw-semibold text-end', texto: val || '—' })]);
        const medioTxt = (MEDIOS.find(([k]) => k === ctx.medio) || [])[1];
        const { abono, aviso } = ajusteAlSaldo(v, saldo);
        const restante = Math.round((saldo - abono) * 100) / 100;
        const error = el('div', { clase: 'alert alert-danger py-2 small d-none', attrs: { role: 'alert' } });
        const volver = el('button', { clase: 'btn btn-outline-secondary', texto: 'Volver', attrs: { type: 'button' } });
        const confirmar = el('button', { clase: 'btn btn-primary', texto: 'Confirmar y registrar pago', attrs: { type: 'button' } });
        const panel = el('div', { attrs: { id: 'cartera-pago-confirmacion' } }, [
            el('h3', { clase: 'h6 mb-2', texto: 'Revise antes de registrar' }),
            filaDato('Cliente', fila.cliente_nombre), filaDato('Factura', fila.numero_factura),
            filaDato('Valor recibido', COP(v)), filaDato('Se abona a la factura', COP(abono)),
            filaDato('Fecha', fmtFecha(ctx.fecha)),
            filaDato('Medio', medioTxt), filaDato('Referencia', ctx.referencia),
            filaDato('Saldo después', restante === 0 ? 'Queda cobrada' : COP(restante)),
            aviso ? el('div', { clase: 'alert alert-warning py-2 small mt-2 mb-0', texto: aviso }) : null,
            el('p', { clase: 'small text-muted mt-2', texto: 'El pago queda registrado a su nombre y solo un administrador puede reversarlo.' }),
            error,
            el('div', { clase: 'd-flex gap-2 justify-content-end' }, [volver, confirmar]),
        ]);
        form.classList.add('d-none');
        cuerpo.appendChild(panel);
        volver.addEventListener('click', () => { panel.remove(); form.classList.remove('d-none'); });
        confirmar.addEventListener('click', async () => {
            confirmar.disabled = true; volver.disabled = true;
            const payload = { aplicaciones: [{ cartera_uuid: fila.uuid, valor: v.toFixed(2) }], fecha: ctx.fecha };
            if (ctx.medio) payload.medio = ctx.medio;
            if (ctx.referencia) payload.referencia = ctx.referencia;
            if (ctx.observaciones) payload.observaciones = ctx.observaciones;
            const res = await w.AppCliente.carteraApi.registrarPago(payload);
            if (res.ok) {
                w.UIManager?.success?.('Pago registrado');
                ocultar(d.getElementById('cartera-offcanvas-pago'));
                refrescarCartera();
                return;
            }
            confirmar.disabled = false; volver.disabled = false;
            const errores = mensajesDeError(res);
            const todos = Object.entries(errores).map(([k, m]) => (k === '_general' ? '' : k + ': ') + m.join(' '));
            error.textContent = todos.join(' · ');
            error.classList.remove('d-none');
        });
    }

    // ── Historial y reverso ───────────────────────────────────────────────────
    async function abrirHistorial(fila) {
        const oc = d.getElementById('cartera-offcanvas-historial');
        const cuerpo = oc && oc.querySelector('.offcanvas-body');
        if (!cuerpo) return;
        oc.querySelector('.offcanvas-title').textContent = `Pagos de la factura ${fila.numero_factura || ''}`;
        cuerpo.replaceChildren(el('div', { clase: 'text-center py-4 text-muted', texto: 'Cargando pagos…' }));
        mostrar(oc);
        const res = await w.AppCliente.carteraApi.historialPagos(fila.uuid);
        if (!res.ok) {
            cuerpo.replaceChildren(el('div', { clase: 'alert alert-danger small', texto: 'No se pudo cargar el historial de pagos.' }));
            return;
        }
        pintarHistorial(cuerpo, fila, Array.isArray(res.data) ? res.data : (res.data.results || []));
    }

    function pintarHistorial(cuerpo, fila, pagos) {
        cuerpo.replaceChildren();
        cuerpo.appendChild(el('div', { clase: 'small text-muted mb-3', texto: `${fila.cliente_nombre || ''} · saldo actual ${COP(fila.saldo)}` }));
        if (!pagos.length) {
            cuerpo.appendChild(el('div', { clase: 'erp-empty', attrs: { style: 'display:block' } }, [
                el('strong', { texto: 'Sin pagos registrados' }),
                d.createTextNode(puedeRegistrar() ? 'Use «Registrar pago» cuando el cliente pague.' : 'Esta factura aún no tiene pagos.'),
            ]));
            return;
        }
        pagos.forEach((p) => {
            const monto = parseFloat(p.monto) || 0;
            const esReverso = monto < 0;
            const reversado = p.estado === 'REVERSADO';
            const tarjeta = el('div', { clase: 'border rounded p-2 mb-2' + (reversado ? ' bg-light' : '') }, [
                el('div', { clase: 'd-flex justify-content-between align-items-start gap-2' }, [
                    el('div', {}, [
                        el('div', { clase: 'fw-semibold erp-num' + (esReverso ? ' text-danger' : ''), texto: COP(monto) }),
                        el('div', { clase: 'small text-muted', texto: `${fmtFecha(p.fecha)} · ${esReverso ? 'Reverso' : (ORIGEN[p.origen] || p.origen)}` }),
                    ]),
                    el('span', { clase: 'erp-badge ' + (reversado ? 'erp-badge--pending' : 'erp-badge--ok'),
                        texto: esReverso ? 'Reverso' : (ESTADO_PAGO[p.estado] || p.estado) }),
                ]),
                (p.medio || p.referencia) ? el('div', { clase: 'small mt-1', texto: [(MEDIOS.find(([k]) => k === p.medio) || [])[1] || p.medio, p.referencia].filter(Boolean).join(' · ') }) : null,
                p.confirmado_por_nombre ? el('div', { clase: 'small text-muted', texto: `Confirmó ${p.confirmado_por_nombre}` }) : null,
                p.motivo_reverso ? el('div', { clase: 'small text-danger', texto: `Motivo: ${p.motivo_reverso}` }) : null,
                p.soporte_pdf ? el('a', { clase: 'small d-block mt-1', texto: 'Ver soporte en PDF', attrs: { href: p.soporte_pdf, target: '_blank', rel: 'noopener' } }) : null,
                p.observaciones && !esReverso ?el('div', { clase: 'small text-muted', texto: p.observaciones }) : null,
            ]);
            if (esAdmin() && monto > 0 && p.estado === 'CONFIRMADO') {
                const boton = el('button', { clase: 'btn btn-outline-danger btn-sm mt-2', texto: 'Reversar pago', attrs: { type: 'button' } });
                boton.addEventListener('click', () => formularioReverso(tarjeta, boton, p, fila, cuerpo));
                tarjeta.appendChild(boton);
            }
            if (esAdmin()) tarjeta.appendChild(botonEliminarPago(p, fila, cuerpo));
            cuerpo.appendChild(tarjeta);
        });
    }

    function formularioReverso(tarjeta, boton, pago, fila, cuerpo) {
        boton.classList.add('d-none');
        const motivo = el('textarea', { clase: 'form-control form-control-sm', attrs: {
            rows: '2', maxlength: '300', placeholder: 'Motivo del reverso (obligatorio)', 'aria-label': 'Motivo del reverso' } });
        const error = el('div', { clase: 'text-danger small mt-1 d-none', attrs: { role: 'alert' } });
        const cancelar = el('button', { clase: 'btn btn-outline-secondary btn-sm', texto: 'Cancelar', attrs: { type: 'button' } });
        const confirmar = el('button', { clase: 'btn btn-danger btn-sm', texto: 'Confirmar reverso', attrs: { type: 'button' } });
        const caja = el('div', { clase: 'mt-2' }, [
            el('div', { clase: 'small', texto: 'La factura se libera: su saldo y estado de pago se restauran. El pago queda en el historial como reversado.' }),
            motivo, error,
            el('div', { clase: 'd-flex gap-2 justify-content-end mt-2' }, [cancelar, confirmar]),
        ]);
        tarjeta.appendChild(caja);
        motivo.focus();
        cancelar.addEventListener('click', () => { caja.remove(); boton.classList.remove('d-none'); });
        confirmar.addEventListener('click', async () => {
            if (!motivo.value.trim()) { error.textContent = 'Indique el motivo del reverso.'; error.classList.remove('d-none'); return; }
            confirmar.disabled = true; cancelar.disabled = true;
            const res = await w.AppCliente.carteraApi.reversarPago({ pago_uuid: pago.uuid, motivo: motivo.value.trim() });
            if (res.ok) {
                w.UIManager?.success?.('Pago reversado');
                refrescarCartera();
                const nuevo = await w.AppCliente.carteraApi.historialPagos(fila.uuid);
                if (nuevo.ok) pintarHistorial(cuerpo, fila, Array.isArray(nuevo.data) ? nuevo.data : []);
                return;
            }
            confirmar.disabled = false; cancelar.disabled = false;
            error.textContent = Object.values(mensajesDeError(res)).flat().join(' ');
            error.classList.remove('d-none');
        });
    }

    // ── Eliminacion (solo ADMIN) ──────────────────────────────────────────────
    // La factura se conserva como no pagada; se borran la cartera, sus pagos y asientos.
    async function eliminarCartera(fila) {
        const url = `/api/v1/clientes/cartera/${fila.cartera_uuid}/`;
        if (await w.Sintel.Core.Eliminacion.confirmar(url, 'la cartera de esta factura')) refrescarCartera();
    }

    function botonEliminarPago(pago, fila, cuerpo) {
        const boton = el('button', { clase: 'btn btn-link btn-sm text-danger mt-2 ms-2',
            texto: 'Eliminar', attrs: { type: 'button', 'data-eliminar-pago': pago.uuid } });
        boton.addEventListener('click', async () => {
            const url = `/api/v1/clientes/pagos/${pago.uuid}/`;
            if (!(await w.Sintel.Core.Eliminacion.confirmar(url, 'el pago'))) return;
            refrescarCartera();
            const nuevo = await w.AppCliente.carteraApi.historialPagos(fila.uuid);
            if (nuevo.ok) pintarHistorial(cuerpo, fila, Array.isArray(nuevo.data) ? nuevo.data : []);
        });
        return boton;
    }

    // ── Estado de cuenta en PDF: se elige el cliente (o viene de la fila) ─────
    // Desde el boton del encabezado se busca al cliente por nombre o NIT; desde una fila ya viene elegido.
    function abrirEstadoCuenta(cliente) {
        const oc = d.getElementById('cartera-offcanvas-estado-cuenta');
        const cuerpo = oc && oc.querySelector('.offcanvas-body');
        if (!cuerpo) return;
        let elegido = cliente && cliente.uuid ? cliente : null;
        const hoy = new Date();
        const hoyIso = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, '0')}-${String(hoy.getDate()).padStart(2, '0')}`;

        const buscador = el('input', { clase: 'form-control', attrs: { id: 'cartera-ec-buscar', type: 'search', autocomplete: 'off',
            placeholder: 'Escriba el nombre o el NIT del cliente' } });
        const resultados = el('div', { clase: 'list-group mt-1', attrs: { role: 'listbox', 'aria-label': 'Clientes encontrados' } });
        const elegidoCaja = el('div', { clase: 'alert alert-light border d-flex justify-content-between align-items-center py-2 small d-none' });
        const corte = el('input', { clase: 'form-control', attrs: { id: 'cartera-ec-corte', type: 'date', max: hoyIso } });
        const pagadas = el('input', { clase: 'form-check-input', attrs: { id: 'cartera-ec-pagadas', type: 'checkbox' } });
        const descargar = el('a', { clase: 'btn btn-primary disabled', texto: 'Generar estado de cuenta (PDF)',
            attrs: { target: '_blank', rel: 'noopener', 'aria-disabled': 'true' } });
        const aviso = el('div', { clase: 'form-text', texto: 'Elija un cliente para generar el informe.' });

        const actualizar = () => {
            if (!elegido) {
                descargar.classList.add('disabled'); descargar.setAttribute('aria-disabled', 'true'); descargar.removeAttribute('href');
                return;
            }
            const q = new URLSearchParams({ cliente_uuid: elegido.uuid });
            if (corte.value) q.set('corte', corte.value);
            if (pagadas.checked) q.set('incluir_pagadas', '1');
            descargar.setAttribute('href', `/api/v1/clientes/cartera/estado-cuenta/?${q}`);
            descargar.classList.remove('disabled'); descargar.removeAttribute('aria-disabled');
        };
        const pintarElegido = () => {
            elegidoCaja.replaceChildren();
            elegidoCaja.classList.toggle('d-none', !elegido);
            buscador.closest('.mb-3').classList.toggle('d-none', !!elegido);
            aviso.classList.toggle('d-none', !!elegido);
            if (elegido) {
                const cambiar = el('button', { clase: 'btn btn-link btn-sm p-0', texto: 'Cambiar', attrs: { type: 'button' } });
                cambiar.addEventListener('click', () => { elegido = null; pintarElegido(); buscador.focus(); });
                elegidoCaja.append(el('span', {}, [el('strong', { texto: elegido.nombre || '' }),
                    d.createTextNode(elegido.documento ? ` · ${elegido.documento}` : '')]), cambiar);
            }
            actualizar();
        };
        let temporizador = null;
        buscador.addEventListener('input', () => {
            clearTimeout(temporizador);
            const texto = buscador.value.trim();
            if (texto.length < 2) { resultados.replaceChildren(); return; }
            temporizador = setTimeout(async () => {
                const res = await w.AppCliente.api.list({ search: texto, page_size: 8 });
                const lista = res.ok ? (Array.isArray(res.data) ? res.data : (res.data.results || [])) : [];
                resultados.replaceChildren();
                if (!lista.length) { resultados.appendChild(el('div', { clase: 'list-group-item small text-muted', texto: 'No se encontró ningún cliente.' })); return; }
                lista.forEach((c) => {
                    const item = el('button', { clase: 'list-group-item list-group-item-action small', attrs: { type: 'button', role: 'option' } }, [
                        el('strong', { texto: c.razon_social || '' }), d.createTextNode(` · ${c.numero_documento || ''}`)]);
                    item.addEventListener('click', () => {
                        elegido = { uuid: c.uuid, nombre: c.razon_social, documento: c.numero_documento };
                        resultados.replaceChildren(); buscador.value = ''; pintarElegido();
                    });
                    resultados.appendChild(item);
                });
            }, 300);
        });
        corte.addEventListener('input', actualizar);
        pagadas.addEventListener('change', actualizar);

        cuerpo.replaceChildren(
            el('p', { clase: 'small text-muted', texto: 'Informe de lo que el cliente le debe: facturas, pagos recibidos, saldo y mora. Se abre en una pestaña nueva para imprimirlo o guardarlo.' }),
            elegidoCaja,
            el('div', { clase: 'mb-3' }, [el('label', { clase: 'form-label', texto: 'Cliente', attrs: { for: 'cartera-ec-buscar' } }), buscador, resultados]),
            el('div', { clase: 'mb-3' }, [
                el('label', { clase: 'form-label', texto: 'Facturas emitidas hasta', attrs: { for: 'cartera-ec-corte' } }), corte,
                el('div', { clase: 'form-text', texto: 'Déjelo vacío para incluir todas. Los saldos y los días de mora son los de hoy.' }),
            ]),
            el('div', { clase: 'form-check mb-3' }, [
                pagadas, el('label', { clase: 'form-check-label', texto: 'Incluir también las facturas ya pagadas', attrs: { for: 'cartera-ec-pagadas' } }),
            ]),
            descargar, aviso,
        );
        pintarElegido();
        mostrar(oc);
    }

    // ── Eventos: los botones los pinta la tabla ───────────────────────────────
    d.addEventListener('click', (e) => {
        const boton = e.target.closest('[data-cartera-accion]');
        if (!boton) return;
        const tabla = w.AppCliente.cartera?.state?.table;
        const fila = tabla?.getRows().map((r) => r.getData()).find((r) => r.uuid === boton.dataset.uuid);
        if (!fila) return;
        if (boton.dataset.carteraAccion === 'pagar' && puedeRegistrar()) abrirPago(fila);
        else if (boton.dataset.carteraAccion === 'historial') abrirHistorial(fila);
        else if (boton.dataset.carteraAccion === 'eliminar') eliminarCartera(fila);
        else if (boton.dataset.carteraAccion === 'estado-cuenta') abrirEstadoCuenta({ uuid: fila.cliente_uuid, nombre: fila.cliente_nombre, documento: fila.cliente_documento });
    });

    // Boton del encabezado: informe de un cliente elegido por nombre o NIT
    d.addEventListener('click', (e) => {
        if (e.target.closest('#cartera-btn-estado-cuenta')) abrirEstadoCuenta(null);
    });

    w.AppCliente.carteraPagos = { abrirPago, abrirHistorial, abrirEstadoCuenta, puedeRegistrar };
})(window, document);