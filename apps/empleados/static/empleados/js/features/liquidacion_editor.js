// @ts-nocheck
/**
 * Liquidacion Editor — CRUD Liquidaciones de Prestaciones Sociales
 * Namespace: window.Sintel.Empleados.LiquidacionEditor
 * Skills: htmx.md §2 | vanilla-js.md §1, §2 | ui-management.md §26
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const MOD        = '[LiquidacionEditor]';
    const API_BASE   = '/api/v1/empleados/liquidaciones-prestaciones/';
    const API_INFO   = '/api/v1/empleados/devengos/info-empleado/';
    const CONTAINER  = '#offcanvas-container-liquidaciones';
    const OC_ID      = 'offcanvas-liquidacion-crear';
    const FORM_ID    = 'form-liquidacion-crear';
    const BTN_ID     = 'btn-guardar-liquidacion-crear';
    const FEEDBACK   = 'form-liquidacion-crear-feedback';

    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    const COP = (v) => (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
        ? w.DOMUtils.formatCurrency(parseFloat(v) || 0, { minimumFractionDigits: 0, maximumFractionDigits: 0 })
        : new Intl.NumberFormat('es-CO', {
            style: 'currency', currency: 'COP', minimumFractionDigits: 0, maximumFractionDigits: 0,
        }).format(parseFloat(v) || 0);

    // ── Abrir offcanvas crear ─────────────────────────────────────────────────
    function open(empleadoUuid) {
        let url = `${API_BASE}render-offcanvas/crear/`;
        if (empleadoUuid) url += `?empleado_uuid=${empleadoUuid}`;
        htmx.ajax('GET', url, { target: CONTAINER, swap: 'innerHTML' });
    }

    // ── Abrir offcanvas detalle (solo lectura) ────────────────────────────────
    function openDetail(uuid) {
        const url = `${API_BASE}${uuid}/render-offcanvas/detalle/`;
        htmx.ajax('GET', url, { target: CONTAINER, swap: 'innerHTML' });
    }

    // ── UIManager (skill: ui-management.md §26) ───────────────────────────────
    function _mostrar(el) {
        if (w.UIManager?.handleOffcanvas) {
            w.UIManager.handleOffcanvas(el, 'show');
        } else {
            // SSoT: window.Sintel.Core.mostrarOffcanvasSeguro (AGENTS.md §26 — nunca getOrCreateInstance)
            w.Sintel?.Core?.mostrarOffcanvasSeguro(el);
        }
    }

    function _cerrar() {
        const el = d.getElementById(OC_ID);
        if (!el) return;
        if (w.UIManager?.handleOffcanvas) w.UIManager.handleOffcanvas(el, 'hide');
        else bootstrap.Offcanvas.getInstance(el)?.hide();
    }

    function _mostrarError(msg) {
        const fb = d.getElementById(FEEDBACK);
        if (!fb) return;
        fb.textContent = msg;
        fb.classList.remove('d-none', 'alert-success');
        fb.classList.add('alert-danger');
    }

    // ── Cargar info del empleado seleccionado (skill: vanilla-js.md §2) ───────
    // info-empleado devuelve: { empleado: {id, ...}, contrato: {id, cargo, salario_mensual, ...} }
    async function cargarInfoEmpleado(empleadoId, offcanvasEl) {
        const colInfo = offcanvasEl.querySelector('#col-contrato-info');
        const txtCargo = offcanvasEl.querySelector('#txt-contrato-cargo');
        const txtValores = offcanvasEl.querySelector('#txt-contrato-valores');
        const inputContratoId = offcanvasEl.querySelector('#liquidacion-crear-contrato-id');

        if (!empleadoId) {
            colInfo?.classList.add('d-none');
            if (inputContratoId) inputContratoId.value = '';
            return;
        }

        try {
            // Sintel.Core.Http inyecta JWT + CSRF (F32.7, antes window.http)
            const res = await w.Sintel.Core.Http.request('GET', `${API_INFO}?empleado=${empleadoId}`);
            if (!res.ok) throw new Error(res.data?.error || 'Empleado sin contrato activo');

            const data = res.data;
            const contrato = data.contrato || {};

            // Guardar ID del contrato para POST y UUID para simular
            if (inputContratoId) inputContratoId.value = contrato.id || '';

            // Guardar UUID del contrato como data-attr para simular
            if (inputContratoId) inputContratoId.dataset.uuid = contrato.uuid || '';

            if (txtCargo) txtCargo.textContent = `${contrato.cargo || '—'} (${contrato.tipo || '—'})`;
            if (txtValores) txtValores.textContent = `Salario: ${COP(contrato.salario_mensual)}`;
            const sueldo = offcanvasEl.querySelector(ID('sueldo'));
            const auxilio = offcanvasEl.querySelector(ID('auxilio'));
            const inicio = offcanvasEl.querySelector(ID('fecha-inicio'));
            const corte = offcanvasEl.querySelector(ID('fecha-corte'));
            if (sueldo) sueldo.value = contrato.salario_mensual ?? '';
            if (auxilio) auxilio.value = contrato.auxilio_transporte ?? '';
            if (inicio) inicio.value = contrato.fecha_inicio || '';
            if (corte) corte.dataset.inicio = contrato.fecha_inicio || '';
            colInfo?.classList.remove('d-none');
        } catch (err) {
            console.error(`${MOD} cargarInfoEmpleado:`, err);
            colInfo?.classList.add('d-none');
            if (inputContratoId) { inputContratoId.value = ''; inputContratoId.dataset.uuid = ''; }
            w.UIManager?.notifyError('El empleado seleccionado no tiene un contrato activo.');
        }
    }

    // ── Validacion en vivo de numeros y fechas ───────────────────────────────
    const ID = (s) => `#liquidacion-crear-${s}`;

    function _marcar(el, msg) {
        if (!el) return true;
        const ok = !msg;
        el.classList.toggle('is-invalid', !ok);
        const fb = el.parentNode.querySelector('.invalid-feedback');
        if (fb) fb.textContent = msg || '';
        return ok;
    }

    // Devuelve true si el formulario esta coherente (marca cada campo con su mensaje).
    function validarFormulario(oc) {
        const q = (s) => oc.querySelector(ID(s));
        let ok = true;

        const num = (el, { max = Infinity, entero = false } = {}) => {
            if (!el || el.value === '') return;
            const v = Number(el.value);
            let msg = '';
            if (!Number.isFinite(v)) msg = 'Escribe un número.';
            else if (v < 0) msg = 'No puede ser negativo.';
            else if (v > max) msg = `No puede pasar de ${max}.`;
            else if (entero && !Number.isInteger(v)) msg = 'Debe ser un número entero.';
            ok = _marcar(el, msg) && ok;
        };
        num(q('dias-salario'), { max: 31, entero: true });
        num(q('vac-tomadas'));
        num(q('variable'));
        num(q('extras'));
        num(q('indemnizacion'));
        num(q('sanciones'));

        // Fechas: la terminacion no puede ser anterior al inicio del contrato y ningun corte posterior a ella.
        const fin = q('fecha-corte');
        const inicio = fin?.dataset.inicio || '';
        if (fin && fin.value) {
            ok = _marcar(fin, inicio && fin.value < inicio
                ? 'No puede ser anterior al inicio del contrato.' : '') && ok;
        }
        oc.querySelectorAll('.liq-corte').forEach((c) => {
            if (!c.value) { _marcar(c, ''); return; }
            let msg = '';
            if (fin && fin.value && c.value > fin.value) msg = 'No puede ser posterior a la terminación.';
            else if (inicio && c.value < inicio) msg = 'No puede ser anterior al inicio del contrato.';
            ok = _marcar(c, msg) && ok;
        });
        return ok;
    }

    // Que filas del cuadro paga cada tipo (la definitiva paga todo).
    const CONCEPTOS_TIPO = {
        PRIMA_SERVICIOS: ['prima'],
        CESANTIAS: ['cesantias', 'intereses'],
        VACACIONES: ['vacaciones'],
    };
    const tipoSeleccionado = (oc) => oc.querySelector(ID('tipo'))?.value || 'LIQUIDACION_DEFINITIVA';

    // Muestra solo los campos que aplican al tipo y desactiva el resto para que no se envien.
    function aplicarTipo(oc) {
        const tipo = tipoSeleccionado(oc);
        oc.querySelectorAll('[data-liq-solo]').forEach((bloque) => {
            const aplica = bloque.dataset.liqSolo.split(' ').includes(tipo);
            bloque.classList.toggle('d-none', !aplica);
            bloque.querySelectorAll('input, select').forEach((campo) => { campo.disabled = !aplica; });
        });
        const etq = oc.querySelector(ID('fecha-etq'));
        if (etq) etq.textContent = tipo === 'LIQUIDACION_DEFINITIVA' ? 'Fecha de terminación' : 'Fecha de corte';
    }

    // Parametros de la hoja tal como los espera el backend (solo los que tienen valor).
    function _parametros(oc) {
        const form = oc.querySelector(`#${FORM_ID}`);
        const params = new URLSearchParams();
        new FormData(form).forEach((val, key) => {
            if (key === 'csrfmiddlewaretoken' || val === '') return;
            params.set(key, val);
        });
        const inputContrato = oc.querySelector(ID('contrato-id'));
        if (inputContrato?.dataset?.uuid) params.set('contrato_uuid', inputContrato.dataset.uuid);
        else if (inputContrato?.value) params.set('contrato_id', inputContrato.value);
        return params;
    }

    let _temporizador = null;
    function _recalcularPronto(oc) {
        clearTimeout(_temporizador);
        _temporizador = setTimeout(() => {
            if (oc.querySelector(ID('fecha-corte'))?.value) simularLiquidacion(oc, { silencioso: true });
        }, 500);
    }

    // Indemnizacion sugerida por la plantilla: se muestra con su explicacion y un boton para usarla.
    function _mostrarIndemnizacion(oc, info, actual) {
        const caja = oc.querySelector('#liq-indem-sugerida');
        if (!caja) return;
        if (!info) { caja.classList.add('d-none'); return; }
        const texto = oc.querySelector('#liq-indem-texto');
        const boton = oc.querySelector('#liq-indem-usar');
        const valor = parseFloat(info.valor) || 0;
        caja.classList.remove('d-none');
        texto.textContent = info.aplica
            ? `Según la plantilla (CST art. 64): ${COP(valor)} (${info.dias} días).`
            : `Sin indemnización calculada: ${info.explicacion || ''}`;
        boton.classList.toggle('d-none', !info.aplica || Math.round(valor) === Math.round(actual));
        boton.onclick = () => {
            const campo = oc.querySelector('#liquidacion-crear-indemnizacion');
            campo.value = Math.round(valor);
            campo.dispatchEvent(new Event('input', { bubbles: true }));
        };
    }

    // ── Simular liquidacion (hoja oficial) ────────────────────────────────────
    async function simularLiquidacion(offcanvasEl, { silencioso = false } = {}) {
        const inputContrato = offcanvasEl.querySelector(ID('contrato-id'));
        const fechaCorte = offcanvasEl.querySelector(ID('fecha-corte'))?.value;

        if (!inputContrato?.value && !inputContrato?.dataset?.uuid) {
            if (!silencioso) w.UIManager?.notifyError('Seleccione un empleado con contrato activo.');
            return;
        }
        if (!fechaCorte) {
            if (!silencioso) w.UIManager?.notifyError('Ingrese la fecha de terminación.');
            return;
        }
        if (!validarFormulario(offcanvasEl)) {
            if (!silencioso) w.UIManager?.notifyError('Revise los campos marcados en rojo.');
            return;
        }

        const loader = offcanvasEl.querySelector('#sim-loader-msg');
        const content = offcanvasEl.querySelector('#sim-data-content');
        if (!silencioso && loader) {
            loader.textContent = 'Calculando…';
            loader.classList.remove('d-none');
            content?.classList.add('d-none');
        }

        try {
            const parametros = _parametros(offcanvasEl);
            // La indemnizacion del art. 64 CST se calcula con la plantilla solo si la causa elegida es
            // «sin justa causa»; se SUGIERE, quien liquida decide si la usa.
            const causa = (offcanvasEl.querySelector('#liquidacion-crear-causa')?.value || '').toLowerCase();
            if (tipoSeleccionado(offcanvasEl) === 'LIQUIDACION_DEFINITIVA' && causa.includes('sin justa causa')) {
                parametros.set('sugerir_indemnizacion', 'SIN_JUSTA_CAUSA');
            }
            const res = await w.Sintel.Core.Http.request('GET', `${API_BASE}simular/?${parametros}`);
            if (!res.ok) throw new Error(res.data?.error || res.data?.detail || 'Error al calcular la liquidación');

            const h = res.data.hoja;
            if (!h) throw new Error('Este tipo de contrato no genera liquidación de prestaciones.');
            const set = (sel, val) => { const el = offcanvasEl.querySelector(sel); if (el) el.textContent = val; };
            const n = (v) => parseFloat(v) || 0;

            set('#sim-tiempo', `${h.tiempo_laborado_dias} días`);
            set('#sim-val-salario-base', COP(h.total_base_liquidacion));
            set('#sim-sanciones', n(h.sanciones_dias).toLocaleString('es-CO'));

            const todas = [
                ['Vacaciones', `${COP(h.sueldo_basico)} / 720 × ${n(h.dias_vacaciones_pendientes)}`, h.valor_vacaciones],
                ['Cesantías', `${COP(h.total_base_liquidacion)} / 360 × ${h.dias_cesantias}`, h.valor_cesantias],
                ['Intereses de cesantías', `${COP(h.valor_cesantias)} / 360 × ${h.dias_intereses} × 12 %`, h.valor_intereses_cesantias],
                ['Prima de servicios', `${COP(h.total_base_liquidacion)} / 360 × ${h.dias_prima}`, h.valor_prima],
            ];
            const incluidos = CONCEPTOS_TIPO[tipoSeleccionado(offcanvasEl)];
            const claves = ['vacaciones', 'cesantias', 'intereses', 'prima'];
            let filas = incluidos ? todas.filter((_, i) => incluidos.includes(claves[i])) : todas;
            // Con plantilla el servidor entrega el paso a paso real (divisores y porcentajes de la regla usada).
            const pasos = res.data.pasos;
            if (Array.isArray(pasos) && pasos.length) {
                filas = pasos.filter((p) => parseFloat(p.valor) >= 0 && p.concepto !== 'Total a pagar').map((p) => [p.concepto, p.formula, p.valor]);
            }
            // Sin el paso a paso del servidor (no deberia pasar) se arman las filas minimas; con el, ya vienen
            // todas (salario pendiente, horas extra, indemnizacion) y no se repiten.
            if (!(Array.isArray(pasos) && pasos.length)) {
                if (n(h.salario_pendiente)) filas.push(['Salario pendiente', `${COP(h.sueldo_basico)} / 30 × ${h.dias_salario_pendientes}`, h.salario_pendiente]);
                if (n(h.horas_extras_pendientes)) filas.push(['Horas extras pendientes', 'Según reporte', h.horas_extras_pendientes]);
                if (n(h.indemnizacion)) filas.push(['Indemnización', 'Valor ingresado', h.indemnizacion]);
            }

            const tbody = offcanvasEl.querySelector('#detalle-liquidacion-items');
            tbody.textContent = '';
            filas.forEach(([concepto, calculo, total]) => {
                const tr = d.createElement('tr');
                [concepto, calculo, COP(total)].forEach((txt, i) => {
                    const td = d.createElement('td');
                    td.textContent = txt;
                    if (i === 1) td.className = 'text-muted';
                    if (i === 2) td.className = 'text-end fw-semibold font-monospace';
                    tr.appendChild(td);
                });
                tbody.appendChild(tr);
            });

            const pl = res.data.plantilla;
            set('#sim-plantilla-usada', pl ? `Plantilla aplicada: ${pl.nombre}${pl.version ? ' v' + pl.version : ''}. Sus parámetros (porcentajes, días base, qué entra en cada base) definen este cálculo.` : '');
            set('#sim-pct-salud', res.data.porcentajes?.salud_empleado ?? '4');
            set('#sim-pct-pension', res.data.porcentajes?.pension_empleado ?? '4');
            _mostrarIndemnizacion(offcanvasEl, res.data.indemnizacion_sugerida, n(h.indemnizacion));
            set('#sim-val-devengos', COP(h.total_devengos));
            set('#sim-val-salud', COP(h.deduccion_salud));
            set('#sim-val-pension', COP(h.deduccion_pension));
            set('#sim-val-prestamos-deducidos', COP(h.otras_deducciones));
            set('#sim-val-deducciones', COP(h.total_deducciones));
            set('#sim-val-total-neto', COP(h.valor_liquidacion));
            set('#sim-letras', h.valor_en_letras);

            const deudas = n(h.otras_deducciones);
            offcanvasEl.querySelector('#sim-alert-deudas')?.classList.toggle('d-none', deudas <= 0);
            if (deudas > 0) set('#sim-val-deudas-alerta', COP(deudas));

            loader?.classList.add('d-none');
            content?.classList.remove('d-none');
        } catch (err) {
            console.error(`${MOD} simularLiquidacion:`, err);
            if (loader) { loader.textContent = err.message; loader.classList.remove('d-none'); }
            content?.classList.add('d-none');
            if (!silencioso) w.UIManager?.notifyError(err.message || 'Error al calcular la liquidación.');
        }
    }

    // ── Guardar via Sintel.Core.Http (F32.7, antes window.http) ─────────────
    async function _guardar(offcanvasEl) {
        const form = offcanvasEl.querySelector(`#${FORM_ID}`);
        const btn  = offcanvasEl.querySelector(`#${BTN_ID}`);
        if (!form || !btn) return;
        if (!form.checkValidity()) { form.reportValidity(); return; }
        if (!validarFormulario(offcanvasEl)) {
            _mostrarError('Revise los campos marcados en rojo.');
            return;
        }

        const fd = new FormData(form);
        const payload = {};
        fd.forEach((val, key) => {
            if (key === 'csrfmiddlewaretoken') return;
            if (val !== '') payload[key] = val;
        });

        // Validacion pre-envio: contrato_id es obligatorio en el backend
        if (!payload.contrato_id) {
            _mostrarError('Debe seleccionar un empleado con contrato activo antes de registrar la liquidación.');
            return;
        }
        if (!payload.fecha_corte) {
            _mostrarError('La fecha de corte es obligatoria.');
            return;
        }

        console.debug(`${MOD} _guardar payload:`, payload);

        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Guardando...';

        try {
            const res = await w.Sintel.Core.Http.request('POST', API_BASE, payload);
            if (res.ok) {
                w.UIManager?.notifySuccess('Liquidación registrada correctamente');
                _cerrar();
                w.Sintel.Empleados.LiquidacionList?.reload();
            } else {
                const errData = res.data || {};
                const msg = errData.detail
                    || Object.values(errData).flat().join(' | ')
                    || 'Error al guardar la liquidación';
                _mostrarError(msg);
                console.error(`${MOD} _guardar 400/error:`, errData);
            }
        } catch (err) {
            console.error(`${MOD} _guardar:`, err);
            _mostrarError('Error de conexión. Inténtelo nuevamente.');
        } finally {
            btn.disabled = false;
            btn.innerHTML = '<i class="bi bi-check-lg me-1"></i>Registrar Liquidación';
        }
    }

    // ── Setup del offcanvas recién cargado ────────────────────────────────────
    function _setupOffcanvas(offcanvasEl) {
        // Selector de empleado
        const selectEmp = offcanvasEl.querySelector('#liquidacion-crear-empleado-select');
        if (selectEmp && !selectEmp.dataset.bound) {
            selectEmp.dataset.bound = '1';
            selectEmp.addEventListener('change', (e) => cargarInfoEmpleado(e.target.value, offcanvasEl));
        }

        // Plantilla de reglas (cambiarla recalcula: el formulario ya reacciona a 'change')
        w.Sintel.Empleados.Plantillas?.poblarSelect(offcanvasEl.querySelector('#liquidacion-crear-plantilla'));

        // Botón simular
        const btnSim = offcanvasEl.querySelector('#btn-simular-liquidacion');
        if (btnSim && !btnSim.dataset.bound) {
            btnSim.dataset.bound = '1';
            btnSim.addEventListener('click', () => simularLiquidacion(offcanvasEl));
        }

        // Validacion en vivo + recalculo automatico al cambiar cualquier dato de la hoja
        const form = offcanvasEl.querySelector(`#${FORM_ID}`);
        if (form && !form.dataset.liqBound) {
            form.dataset.liqBound = '1';
            aplicarTipo(offcanvasEl);
            const alCambiar = (e) => {
                if (e?.target?.id === 'liquidacion-crear-tipo') aplicarTipo(offcanvasEl);
                validarFormulario(offcanvasEl);
                _recalcularPronto(offcanvasEl);
            };
            form.addEventListener('input', alCambiar);
            form.addEventListener('change', alCambiar);
        }

        // Botón guardar — reemplaza hx-post por window.http
        const btnGuardar = offcanvasEl.querySelector(`#${BTN_ID}`);
        if (btnGuardar && !btnGuardar.dataset.bound) {
            btnGuardar.dataset.bound = '1';
            btnGuardar.removeAttribute('hx-post');
            btnGuardar.removeAttribute('hx-include');
            btnGuardar.removeAttribute('hx-swap');
            btnGuardar.removeAttribute('hx-target');
            btnGuardar.addEventListener('click', () => _guardar(offcanvasEl));
        }

        // v2026-10-06: NO volver a llamar cargarInfoEmpleado() aqui cuando el
        // empleado ya viene preseleccionado desde el template Django -- esa
        // rama ({% if empleado %}) ya renderiza empleado/contrato de forma
        // estatica server-side (sin #col-contrato-info, asi que esta llamada
        // no actualizaba nada visible ni en exito). Y en el caso real que la
        // destapo -- Liquidacion Definitiva de un empleado ya RETIRADO --
        // esta llamada SI tenia un efecto, pero negativo: pega contra
        // devengos/info-empleado/, que exige estado="ACTIVO" en el empleado
        // (pensado para Nomina, no para Liquidaciones), y al fallar disparaba
        // un Swal2 de error bloqueante que tapaba el offcanvas entero sin
        // que el usuario hubiera hecho nada todavia (verificado con
        // Playwright). cargarInfoEmpleado() sigue siendo necesaria SOLO para
        // la rama del selector manual (ver 'change' arriba).
    }

    // ── Escuchar carga HTMX (skill: htmx.md §2) ──────────────────────────────
    // Guard: registrado en `document.body` (persiste entre recargas HTMX del
    // modulo "empleados") — sin este guard, cada recarga del script duplica
    // el listener y `_mostrar`/`_setupOffcanvas` se disparan N veces (FE-A1/A2).
    if (!d.body.dataset.liquidacionEditorInitialized) {
        d.body.dataset.liquidacionEditorInitialized = 'true';

        d.body.addEventListener('htmx:afterSettle', function(evt) {
            const target = evt.detail?.target;
            if (!target || target.id !== CONTAINER.replace('#', '')) return;
            const el = target.querySelector('.offcanvas');
            if (!el) return;
            _mostrar(el);
            _setupOffcanvas(el);
        });
    }

    w.Sintel.Empleados.LiquidacionEditor = { open, openDetail };

})(window, document);
