// @ts-nocheck
/**
 * Devengo Editor Module — Formulario Unificado de Nomina v4.0
 * Feature-Sliced Architecture
 *
 * Flujo unico: selector empleado + periodo + campos completos en un solo paso.
 * Namespace: window.Sintel.Empleados.DevengoEditor
 */
(function(w, d) {
    'use strict';

    const MOD          = '[DevengoEditor]';
    const API_URL      = '/api/v1/empleados/';
    const CONTAINER_ID = 'offcanvas-container-nominas';

    // Estado: indica si se está cargando un empleado preseleccionado
    let _precargarEmpleado = false;
    let _empleadoPreseleccionado = null;
    // mision auditoria nomina "correccion arquitectonica" (2026-09-10):
    // UUID del PeriodoNomina activo cuando se abre "Liquidar" desde la
    // pantalla de un periodo especifico -- null en el flujo clasico
    // (Master-Detail de nomina_list.js, sin periodo).
    let _periodoContexto = null;

    // ── Abrir formulario unificado ────────────────────────────────────────────

    async function open() {
        const empleado = w.Sintel?.Empleados?.NominaList?.getEmpleadoSeleccionado?.();
        let url = `${API_URL}devengos/render-offcanvas/crear/`;

        if (empleado?.uuid) {
            url += `?empleado=${encodeURIComponent(empleado.uuid)}`;
            _precargarEmpleado = true;
            _empleadoPreseleccionado = empleado;
        } else {
            _precargarEmpleado = false;
            _empleadoPreseleccionado = null;
        }

        console.log(`${MOD} Abriendo formulario: url=${url}, precargar=${_precargarEmpleado}`);
        try {
            await htmx.ajax('GET', url, { target: `#${CONTAINER_ID}`, swap: 'innerHTML' });
        } catch (err) {
            console.error(`${MOD} Error cargando formulario:`, err);
            w.UIManager?.notifyError('Error al cargar el formulario de nómina');
        }
    }

    // Abrir formulario con empleado específico (llamado desde botón Nueva en Master)
    // periodoUuid (opcional): mision "correccion arquitectonica" (2026-09-10) --
    // cuando se liquida desde la pantalla de un PeriodoNomina especifico
    // (tab Pendientes), vincula el Devengo a ese periodo sin forzar sus dias.
    async function openParaEmpleado(uuid, nombre, periodoUuid) {
        if (!uuid) return;
        _precargarEmpleado = true;
        _empleadoPreseleccionado = { uuid, nombre: nombre || 'Empleado' };
        _periodoContexto = periodoUuid || null;

        let url = `${API_URL}devengos/render-offcanvas/crear/?empleado=${encodeURIComponent(uuid)}`;
        if (periodoUuid) url += `&periodo=${encodeURIComponent(periodoUuid)}`;
        console.log(`${MOD} Abriendo formulario para empleado: ${nombre} (${uuid})${periodoUuid ? ` en periodo ${periodoUuid}` : ''}`);
        try {
            await htmx.ajax('GET', url, { target: `#${CONTAINER_ID}`, swap: 'innerHTML' });
        } catch (err) {
            console.error(`${MOD} Error cargando formulario:`, err);
            w.UIManager?.notifyError('Error al cargar el formulario de nómina');
        }
    }

    // Abrir formulario en modo edicion de una nomina existente (boton
    // "Editar" de la columna de acciones, tables.py::DevengoDetailTable).
    // Reutiliza el mismo flujo de "empleado preseleccionado/fijo" que
    // openParaEmpleado() -- el formulario llega pre-llenado desde el server
    // (render_offcanvas_editar), este flujo solo bloquea el selector y
    // puebla el panel de info del empleado con la misma logica ya probada.
    // periodoUuid (opcional): si se edita desde el detalle de un periodo, al guardar se
    // reabre ese panel con sus tablas refrescadas (ver htmx:afterRequest mas abajo).
    async function openEditar(devengoUuid, empleadoUuid, empleadoNombre, periodoUuid) {
        if (!devengoUuid) return;
        _precargarEmpleado = true;
        _empleadoPreseleccionado = { uuid: empleadoUuid, nombre: empleadoNombre || 'Empleado' };
        _periodoContexto = periodoUuid || null;

        const url = `${API_URL}devengos/${devengoUuid}/render-offcanvas/editar/`;
        console.log(`${MOD} Abriendo formulario de edicion: devengo=${devengoUuid}`);
        try {
            await htmx.ajax('GET', url, { target: `#${CONTAINER_ID}`, swap: 'innerHTML' });
        } catch (err) {
            console.error(`${MOD} Error cargando formulario de edicion:`, err);
            w.UIManager?.notifyError('Error al cargar el formulario de edición de nómina');
        }
    }

    // ── Helpers numéricos seguros (FASE 3) ───────────────────────────────────

    /**
     * Calcula días entre dos fechas ISO (inclusive en ambos extremos).
     * Usa T00:00:00 local para evitar ambigüedad UTC.
     * Math.round absorbe el edge-case de DST (Colombia no tiene DST, pero es defensivo).
     */
    function calcularDias(fi, ff) {
        if (!fi || !ff) return 0;
        const start = new Date(fi + 'T00:00:00');
        const end   = new Date(ff + 'T00:00:00');
        if (isNaN(start) || isNaN(end) || end < start) return 0;
        return Math.round((end - start) / 86400000) + 1;
    }

    /**
     * Parsea horas desde un string de input de usuario.
     * Acepta coma o punto como separador decimal.
     * Devuelve 0 si inválido o negativo.
     * Redondea a 1 decimal (granularidad mínima: media hora).
     */
    function _parseHoras(str) {
        if (!str && str !== 0) return 0;
        const n = parseFloat(String(str).trim().replace(',', '.'));
        if (!isFinite(n) || n < 0) return 0;
        return Math.round(n * 10) / 10;
    }

    /**
     * Formatea un valor numérico de horas como string limpio para envío al backend.
     * Evita que floats imprecisos (0.6000000000000001) lleguen al DRF DecimalField.
     * Usa toFixed(1) → "0.6" en lugar de "0.6000000000000001".
     * Si el valor es entero, omite el decimal: 2 → "2", no "2.0".
     */
    function _fmtHoras(val) {
        if (!val || val === 0) return '0';
        const r = Math.round(val * 10) / 10;
        return Number.isInteger(r) ? String(r) : r.toFixed(1);
    }

    /**
     * Sanitiza un monto monetario en COP para envío como string a DRF DecimalField.
     *
     * Casos soportados:
     *   "1.500.000"    → "1500000"      (puntos como separador de miles colombiano)
     *   "1.500.000,50" → "1500000.50"   (formato colombiano completo)
     *   "1500000,50"   → "1500000.50"   (coma como decimal)
     *   "1500000.50"   → "1500000.50"   (punto como decimal — ya válido para DRF)
     *   "1500000"      → "1500000"      (sin separadores)
     *   ""  / "0"      → "0"
     *
     * Devuelve "0" si el resultado es inválido o negativo.
     */
    function _sanitizarMonto(str) {
        if (!str || str === '') return '0';
        let s = String(str).trim();

        if (s.includes(',')) {
            // Coma presente → es separador decimal colombiano
            // Primero quitar todos los puntos (separadores de miles), luego cambiar coma
            s = s.replace(/\./g, '').replace(',', '.');
        } else {
            // Solo puntos. Heurística: si hay múltiples puntos, son miles.
            // Si hay un solo punto con 3+ dígitos a la derecha, también es miles.
            const partes = s.split('.');
            if (partes.length > 2) {
                s = partes.join('');                          // múltiples puntos → miles
            } else if (partes.length === 2 && partes[1].length >= 3) {
                s = partes.join('');                          // "1.500" → "1500"
            }
            // else: un punto con ≤2 dígitos → es decimal → dejar como está
        }

        const n = parseFloat(s);
        if (!isFinite(n) || n < 0) return '0';
        // Enviar como string exacto: entero sin decimales, o con máximo 2 decimales
        return Number.isInteger(n) ? String(Math.round(n)) : n.toFixed(2);
    }

    function _mostrarOffcanvasSeguro(el) {
        if (!el) return;
        // Tick minimo para que Bootstrap complete cualquier ciclo interno pendiente
        // antes de crear la nueva instancia (evita null.scroll en offcanvas.js)
        setTimeout(() => {
            if (!el.isConnected) return;
            try {
                w.Sintel?.Core?.mostrarOffcanvasSeguro?.(el);
            } catch (e) {
                console.warn(`${MOD} Error mostrando offcanvas:`, e);
            }
        }, 0);
    }

    // ── Preview calculo (HTMX programatico) ──────────────────────────────────

    function triggerPreviewCalculo() {
        const contrato = d.getElementById('devengo-contrato-id');
        if (!contrato?.value) return;

        const fi = d.getElementById('devengo-fecha_inicio')?.value;
        const ff = d.getElementById('devengo-fecha_fin_field')?.value;
        if (!fi || !ff) return;

        // fecha_pago no es requerida por el backend para el preview;
        // si el usuario aún no la ha llenado, usamos fecha_fin como fallback.
        const fpEl = d.getElementById('devengo-fecha_pago');
        const fp   = fpEl?.value || ff;
        if (fpEl && !fpEl.value) fpEl.value = ff;

        const wrapper = d.getElementById('devengo-campos-calculados-wrapper');
        if (!wrapper) return;

        // Sanitización previa al POST (FASE 3):
        // - dias_laborados: si el campo está vacío, calcula desde el período para no enviar "".
        // - monetarios: _sanitizarMonto() elimina puntos de miles colombianos y normaliza
        //   la coma decimal → DRF DecimalField no falla con "1.500.000" o "1.500,50".
        const dlRaw = d.getElementById('devengo-dias_laborados')?.value;
        const diasLaborados = dlRaw && dlRaw !== ''
            ? _fmtHoras(dlRaw)                        // limpia string, redondea a 1 decimal
            : String(calcularDias(fi, ff) || '');     // fallback desde fechas

        htmx.ajax('POST', `${API_URL}devengos/preview-calculo/`, {
            target: '#devengo-campos-calculados-wrapper',
            swap: 'innerHTML',
            headers: {
                // F32.9: w.getCookie ya no existe (removido en F32.7 junto con
                // lib/http.js) -- referencia muerta detectada en la
                // revalidacion de gobernanza, corregida a Sintel.Core.Http.csrf().
                'X-CSRFToken': w.Sintel?.Core?.Http?.csrf?.()
                    || d.querySelector('[name=csrfmiddlewaretoken]')?.value
            },
            values: {
                contrato:               contrato.value,
                devengo_uuid:           d.getElementById('devengo-uuid')?.value || '',
                fecha_inicio:           fi,
                fecha_fin:              ff,
                fecha_pago:             fp,
                periodo_mes:            d.getElementById('devengo-periodo_mes')?.value || '',
                dias_laborados:         diasLaborados,
                otros_devengos:         _sanitizarMonto(d.getElementById('devengo-otros_devengos')?.value),
                prestamos:              _sanitizarMonto(d.getElementById('devengo-prestamos')?.value),
                descuentos_operativos:  _sanitizarMonto(d.getElementById('devengo-descuentos_operativos')?.value),
                // Liquidaciones marcadas: el servidor las suma al neto, discriminadas por concepto.
                liquidaciones_uuid:     [...d.querySelectorAll('#liq-en-nomina-lista input[type=checkbox]:checked')].map(c => c.value),
            }
        });
    }

    // ── Liquidaciones del colaborador para asociarlas a la nomina ─────────────
    async function cargarLiquidacionesDisponibles() {
        const caja = d.getElementById('liq-en-nomina');
        const lista = d.getElementById('liq-en-nomina-lista');
        const contrato = d.getElementById('devengo-contrato-id')?.value;
        if (!caja || !lista || !contrato) return;
        const marcadas = new Set([...lista.querySelectorAll('input[type=checkbox]:checked')].map(c => c.value));
        const qs = new URLSearchParams({ contrato_id: contrato });
        if (caja.dataset.devengo) qs.set('devengo_uuid', caja.dataset.devengo);
        const resp = await fetch(`${caja.dataset.url}?${qs}`, { headers: { Accept: 'application/json' } }).catch(() => null);
        if (!resp || !resp.ok) { lista.textContent = 'No se pudieron cargar las liquidaciones.'; return; }
        const filas = await resp.json();
        lista.replaceChildren();
        if (!filas.length) { lista.textContent = 'El colaborador no tiene liquidaciones pendientes de pago.'; return; }
        filas.forEach(f => {
            const fila = d.createElement('div');
            fila.className = 'form-check mb-1';
            const cb = d.createElement('input');
            cb.type = 'checkbox'; cb.className = 'form-check-input'; cb.name = 'liquidaciones_uuid'; cb.value = f.uuid;
            cb.id = 'liq-' + f.uuid; cb.checked = f.enlazada || marcadas.has(f.uuid);
            cb.addEventListener('change', () => triggerPreviewCalculo());
            const lb = d.createElement('label');
            lb.className = 'form-check-label'; lb.htmlFor = cb.id;
            lb.textContent = `${f.tipo_display} · corte ${f.fecha_corte || ''} · $${Number(f.valor_total).toLocaleString('es-CO')}`;
            fila.append(cb, lb);
            f.advertencias.forEach(a => {
                const w = d.createElement('div');
                w.className = 'text-warning-emphasis ms-4 small'; w.textContent = a; fila.append(w);
            });
            lista.append(fila);
        });
        if (lista.querySelector('input:checked')) triggerPreviewCalculo();
    }
    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};
    w.Sintel.Empleados.cargarLiquidacionesDisponibles = cargarLiquidacionesDisponibles;

    // ── Cargar info de empleado preseleccionado (FASE 2) ──────────────────────

    async function _cargarInfoEmpleadoPreseleccionado(empleadoUuid) {
        const api = w.Sintel?.Empleados?.API;
        if (!api) {
            console.warn(`${MOD} API no disponible para cargar empleado preseleccionado`);
            return;
        }

        try {
            const resp = await fetch(api.devengos.infoEmpleado(empleadoUuid), {
                headers: { 'Accept': 'application/json' }
            });

            if (!resp.ok) {
                const err = await resp.json().catch(() => ({}));
                w.SintelFeedback?.error(err.error || 'Error cargando información del empleado');
                return;
            }

            const data = await resp.json();
            const empInput   = d.getElementById('devengo-empleado-id');
            const contrInput = d.getElementById('devengo-contrato-id');
            const infoPanel  = d.getElementById('panel-info-empleado');
            const docDisplay = d.getElementById('preselected-emp-doc');

            // Establecer campos ocultos con los IDs necesarios
            if (empInput)   empInput.value   = data.empleado.id;
            if (contrInput) contrInput.value = data.contrato.id;

            // Actualizar documento en el badge de preselección
            if (docDisplay) {
                docDisplay.textContent = `Doc: ${data.empleado.numero_documento}`;
            }

            // Actualizar panel de info con todos los datos del empleado
            const setText = (id, val) => {
                const el = d.getElementById(id);
                if (el) el.textContent = val || '—';
            };
            setText('info-numero-documento', data.empleado.numero_documento);
            setText('info-eps',              data.empleado.eps_label);
            setText('info-afp',              data.empleado.afp_label);
            setText('info-arl',              data.empleado.arl_label);
            setText('info-cargo',            data.contrato.cargo);
            setText('info-tipo-contrato',    data.contrato.tipo);

            // Actualizar referencias de horas semanales
            const hs = data.contrato.horas_semanales || 42;
            const hsRef = d.getElementById('he-ref-hs');
            if (hsRef) {
                hsRef.dataset.hsContrato = hs;
                hsRef.textContent        = hs;
            }

            // Mostrar panel de información
            if (infoPanel) infoPanel.classList.remove('d-none');

            // Disparar preview-calculo si ya hay fechas ingresadas
            const fiInput = d.getElementById('devengo-fecha_inicio');
            const ffInput = d.getElementById('devengo-fecha_fin_field');
            if (fiInput?.value && ffInput?.value) {
                const dlInput = d.getElementById('devengo-dias_laborados');
                if (dlInput && !dlInput.value) {
                    dlInput.value = calcularDias(fiInput.value, ffInput.value);
                }
                // Garantizar fecha_pago antes de disparar (el usuario puede no haberla tocado)
                const fpInput = d.getElementById('devengo-fecha_pago');
                if (fpInput && !fpInput.value) fpInput.value = ffInput.value;
                setTimeout(triggerPreviewCalculo, 300);
            }

            cargarLiquidacionesDisponibles();
            console.log(`${MOD} Empleado preseleccionado cargado: ${data.empleado.numero_documento}`);
        } catch (err) {
            console.error(`${MOD} Error cargando empleado preseleccionado:`, err);
            w.SintelFeedback?.error('Error al cargar la información del empleado');
        }
    }

    // ── Setup del formulario unificado ────────────────────────────────────────

    function setupFormUnificado() {
        const fiInput    = d.getElementById('devengo-fecha_inicio');
        const ffInput    = d.getElementById('devengo-fecha_fin_field');
        const fpInput    = d.getElementById('devengo-fecha_pago');
        const pmInput    = d.getElementById('devengo-periodo_mes');
        const dlInput    = d.getElementById('devengo-dias_laborados');
        const empInput   = d.getElementById('devengo-empleado-id');
        const contrInput = d.getElementById('devengo-contrato-id');
        const selectEmp  = d.getElementById('devengo-select-empleado');
        const diasWrap   = d.getElementById('wrapper-dias-estado');
        const infoPanel  = d.getElementById('panel-info-empleado');

        if (!fiInput || !ffInput || !selectEmp) return;

        // FASE 2: Si se precargó un empleado desde el Master-Detail,
        // saltamos el selector general y cargamos los datos automáticamente.
        if (_precargarEmpleado && _empleadoPreseleccionado?.uuid) {
            selectEmp.disabled = true;
            selectEmp.classList.add('d-none');

            // Inyectar nombre del empleado como badge en el contenedor dedicado.
            // PLAN_REDISENO_UX_NOMINA (F3): si se abrio desde un periodo
            // (tab Pendientes), el contexto visible combina "Empleado ·
            // Período" en vez de solo "Empleado seleccionado del Master".
            const container = d.getElementById('empleado-preseleccionado-label');
            if (container) {
                const periodoMes = container.dataset.periodoMes;
                const etiquetaContexto = periodoMes
                    ? `Nómina de este empleado · Período ${periodoMes}`
                    : 'Empleado seleccionado del Master';
                container.innerHTML = `
                    <div class="p-3 bg-primary-subtle rounded-2 border border-primary-subtle">
                        <div class="text-primary small fw-semibold mb-2">
                            <i class="bi bi-lock-fill me-1"></i>${etiquetaContexto}
                        </div>
                        <div class="d-flex align-items-center justify-content-between">
                            <div>
                                <div class="fw-bold text-primary">${_empleadoPreseleccionado.nombre}</div>
                                <span class="small text-primary-emphasis" id="preselected-emp-doc">Cargando...</span>
                            </div>
                            <span class="badge bg-primary text-white">
                                <i class="bi bi-check-circle me-1"></i>Fijo
                            </span>
                        </div>
                    </div>
                `;
            }

            if (infoPanel) infoPanel.classList.remove('d-none');

            // Cargar información del empleado automáticamente
            _cargarInfoEmpleadoPreseleccionado(_empleadoPreseleccionado.uuid);
        }

        // ── Actualizar panel de dias (reactivo) ───────────────────────────────
        function actualizarDias() {
            const dias = calcularDias(fiInput.value, ffInput.value);
            if (!fiInput.value || !ffInput.value) { if (diasWrap) diasWrap.innerHTML = ''; return 0; }
            if (dias <= 0) {
                if (diasWrap) diasWrap.innerHTML = `
                    <div class="alert alert-danger py-1 mb-0 small">
                        <i class="bi bi-exclamation-triangle me-1"></i>
                        La fecha fin debe ser posterior o igual a la fecha inicio.</div>`;
                return 0;
            }
            if (diasWrap) diasWrap.innerHTML = `
                <div class="card border-0 bg-primary-subtle rounded-2 px-3 py-2">
                    <span class="small fw-semibold text-primary">
                        <i class="bi bi-calendar-check me-1"></i>
                        Período: <strong>${dias}</strong> día${dias !== 1 ? 's' : ''}
                        <span class="text-muted fw-normal ms-1">(${fiInput.value} → ${ffInput.value})</span>
                    </span>
                </div>`;
            if (pmInput && fiInput.value.length >= 7) pmInput.value = fiInput.value.substring(0, 7);
            return dias;
        }

        // ── Resetear estado empleado al cambiar fechas ────────────────────────
        function resetEmpleado() {
            if (empInput)   empInput.value   = '';
            if (contrInput) contrInput.value = '';
            if (infoPanel)  infoPanel.classList.add('d-none');
            if (dlInput)    dlInput.value    = '';
            selectEmp.innerHTML = '<option value="">Seleccione un empleado...</option>';
            selectEmp.disabled  = true;
        }

        // ── Cargar empleados disponibles para el período ──────────────────────
        async function cargarEmpleados() {
            const dias = actualizarDias();
            if (!fiInput.value || !ffInput.value || dias <= 0) return;

            selectEmp.disabled = true;
            selectEmp.innerHTML = '<option value="">Buscando empleados disponibles...</option>';

            const api = w.Sintel?.Empleados?.API;
            if (!api) return;

            try {
                const url = api.devengos.empleadosDisponibles(fiInput.value, ffInput.value);
                const resp = await fetch(url, { headers: { 'Accept': 'application/json' } });
                if (!resp.ok) throw new Error('error_empleados');
                const data = await resp.json();

                if (!data.length) {
                    selectEmp.innerHTML = '<option value="">Sin empleados disponibles en este período</option>';
                    return;
                }

                selectEmp.innerHTML = '<option value="">Seleccione un empleado...</option>';
                data.forEach(emp => {
                    const opt = d.createElement('option');
                    opt.value       = emp.id;
                    opt.textContent = `${emp.nombre_completo} (${emp.numero_documento})`;
                    selectEmp.appendChild(opt);
                });
                selectEmp.disabled = false;

            } catch (err) {
                console.error(`${MOD} Error cargando empleados:`, err);
                selectEmp.innerHTML = '<option value="">Error al cargar empleados</option>';
            }
        }

        // ── Cargar info del empleado seleccionado + contrato activo ──────────
        async function cargarInfoEmpleado() {
            // FASE 2: Si está preseleccionado, no permitir cambio (bloqueado)
            if (_precargarEmpleado) {
                console.log(`${MOD} Modo preseleccionado: selector bloqueado`);
                return;
            }

            const empId = selectEmp.value;

            if (!empId) {
                if (empInput)   empInput.value   = '';
                if (contrInput) contrInput.value = '';
                if (infoPanel)  infoPanel.classList.add('d-none');
                return;
            }

            const api = w.Sintel?.Empleados?.API;
            if (!api) return;

            try {
                const resp = await fetch(api.devengos.infoEmpleado(empId), {
                    headers: { 'Accept': 'application/json' }
                });

                if (!resp.ok) {
                    const err = await resp.json().catch(() => ({}));
                    w.SintelFeedback?.error(err.error || 'El empleado no tiene contrato activo');
                    selectEmp.value = '';
                    return;
                }

                const data = await resp.json();

                // Establecer campos ocultos del formulario
                if (empInput)   empInput.value   = data.empleado.id;
                if (contrInput) contrInput.value = data.contrato.id;

                // Actualizar panel de info del empleado
                const setText = (id, val) => {
                    const el = d.getElementById(id);
                    if (el) el.textContent = val || '—';
                };
                setText('info-numero-documento', data.empleado.numero_documento);
                setText('info-eps',              data.empleado.eps_label);
                setText('info-afp',              data.empleado.afp_label);
                setText('info-arl',              data.empleado.arl_label);
                setText('info-cargo',            data.contrato.cargo);
                setText('info-tipo-contrato',    data.contrato.tipo);

                // Actualizar referencia de horas semanales y horas ordinarias del período
                const hs = data.contrato.horas_semanales || 42;
                const hsRef = d.getElementById('he-ref-hs');
                if (hsRef) {
                    hsRef.dataset.hsContrato = hs;
                    hsRef.textContent        = hs;
                }
                const diasPeriodo = calcularDias(fiInput.value, ffInput.value);
                const horasOrd = diasPeriodo > 0 ? (diasPeriodo * hs / 6).toFixed(1) : '—';
                const horasOrdEl = d.getElementById('he-horas-ordinarias');
                if (horasOrdEl) horasOrdEl.textContent = diasPeriodo > 0 ? `${horasOrd} h` : '—';

                // Pre-llenar dias_laborados con los días calculados del período
                const dias = calcularDias(fiInput.value, ffInput.value);
                if (dlInput && dias > 0) dlInput.value = dias;

                if (infoPanel) infoPanel.classList.remove('d-none');

                // Disparar preview con todos los datos disponibles
                setTimeout(triggerPreviewCalculo, 100);

            } catch (err) {
                console.error(`${MOD} Error cargando info empleado:`, err);
                w.SintelFeedback?.error('Error al cargar la información del empleado');
            }
        }

        // Si el formulario llega con fechas pre-llenadas (default de periodo
        // en creacion, o valores reales en edicion), refleja el panel de
        // dias de una vez -- sin esto quedaba vacio hasta el primer 'change'
        // manual, aunque el campo dias_laborados ya mostrara el numero correcto.
        if (fiInput.value && ffInput.value) actualizarDias();

        // ── Event listeners ───────────────────────────────────────────────────

        // Helper para modo preseleccionado: actualiza días y dispara preview
        // SIN borrar el contrato ni recargar el selector de empleados.
        function _onFechaCambiadaPreseleccionado() {
            const dias = actualizarDias();
            if (dias > 0 && dlInput && !dlInput.value) dlInput.value = dias;
            if (contrInput?.value && dias > 0) setTimeout(triggerPreviewCalculo, 150);
        }

        fiInput.addEventListener('change', () => {
            if (_precargarEmpleado) { _onFechaCambiadaPreseleccionado(); return; }
            resetEmpleado();
            cargarEmpleados();
        });

        ffInput.addEventListener('change', () => {
            if (ffInput.value && !fpInput?.value) fpInput.value = ffInput.value;
            if (_precargarEmpleado) { _onFechaCambiadaPreseleccionado(); return; }
            resetEmpleado();
            cargarEmpleados();
        });

        selectEmp.addEventListener('change', cargarInfoEmpleado);

        // Disparar preview cuando dias_laborados cambia en modo preseleccionado
        // (complementa el hx-trigger del template que sólo aplica a eventos nativos del browser)
        if (dlInput) {
            dlInput.addEventListener('change', () => {
                if (_precargarEmpleado && contrInput?.value) {
                    setTimeout(triggerPreviewCalculo, 100);
                }
            });
        }

        setupHorasExtras();
    }

    // ── Gestor de Horas Extras y Recargos ─────────────────────────────────────

    function setupHorasExtras() {
        const btnAgregar   = d.getElementById('btn-agregar-he');
        const tipoSelect   = d.getElementById('he-tipo-select');
        const horasInput   = d.getElementById('he-horas-input');
        const lista        = d.getElementById('he-lista');
        const totalRow     = d.getElementById('he-total-row');
        const totalHoras   = d.getElementById('he-total-horas');

        if (!btnAgregar || !tipoSelect || !horasInput || !lista) return;

        // Mapa tipo → campo oculto acumulador
        const campoMap = {
            diurna:      'hf-he-diurnas',
            nocturna:    'hf-he-nocturnas',
            rec_nocturno:'hf-rec-nocturno',
            festivo:     'hf-rec-festivo',
        };

        // Nombre legible por tipo
        const labelMap = {
            diurna:      'H.E. Diurna (+25%)',
            nocturna:    'H.E. Nocturna (+75%)',
            rec_nocturno:'Recargo Nocturno (+35%)',
            festivo:     'H.E. Festivo (+75%)',
        };

        // Estado acumulado en memoria (sincronizado con campos ocultos).
        // En modo edicion los hidden ya vienen pre-llenados desde el server
        // (offcanvas_crear_devengo.html) con los valores reales del devengo --
        // se siembran aqui para que "lista"/total reflejen lo ya guardado.
        const seed = (id) => parseFloat(d.getElementById(id)?.value || '0') || 0;
        const acumulado = {
            diurna:       seed('hf-he-diurnas'),
            nocturna:     seed('hf-he-nocturnas'),
            rec_nocturno: seed('hf-rec-nocturno'),
            festivo:      seed('hf-rec-festivo'),
        };

        function syncHiddenFields() {
            // _fmtHoras() convierte el float del acumulado a string limpio ("3.3" no "3.3000000000000003")
            // garantizando que DRF reciba un DecimalField válido sin imprecisión de punto flotante.
            const sync = (id, val) => {
                const el = d.getElementById(id);
                if (el) el.value = _fmtHoras(val);
            };
            sync('hf-he-diurnas',    acumulado.diurna);
            sync('hf-he-nocturnas',  acumulado.nocturna);
            sync('hf-rec-nocturno',  acumulado.rec_nocturno);
            sync('hf-rec-festivo',   acumulado.festivo);
        }

        function actualizarTotal() {
            const total = Object.values(acumulado).reduce((s, v) => s + v, 0);
            if (totalRow) totalRow.classList.toggle('d-none', total === 0);
            if (totalHoras) totalHoras.textContent = total % 1 === 0 ? total : total.toFixed(1);
        }

        function renderLista() {
            lista.innerHTML = '';
            let hayEntradas = false;
            for (const [tipo, horas] of Object.entries(acumulado)) {
                if (horas <= 0) continue;
                hayEntradas = true;
                const item = d.createElement('div');
                item.className = 'alert alert-secondary py-1 px-3 mb-1 d-flex justify-content-between align-items-center small';
                item.dataset.tipo = tipo;
                item.innerHTML = `
                    <span>
                        <i class="bi bi-clock me-1 text-primary"></i>
                        <strong>${horas % 1 === 0 ? horas : horas.toFixed(1)} h</strong>
                        — ${labelMap[tipo]}
                    </span>
                    <button type="button" class="btn btn-sm btn-outline-danger py-0 px-1 btn-quitar-he"
                            data-tipo="${tipo}" title="Quitar">
                        <i class="bi bi-x-lg"></i>
                    </button>`;
                lista.appendChild(item);
            }
            if (!hayEntradas) lista.innerHTML = '';
        }

        function refrescarPreview() {
            syncHiddenFields();
            actualizarTotal();
            renderLista();
            // Disparar preview-calculo si hay contrato activo
            setTimeout(triggerPreviewCalculo, 50);
        }

        // Agregar horas
        btnAgregar.addEventListener('click', () => {
            const tipo  = tipoSelect.value;
            // _parseHoras: acepta coma/punto, redondea a 1 decimal, bloquea negativos
            const horas = _parseHoras(horasInput.value);
            if (!tipo || horas <= 0) {
                horasInput.classList.add('is-invalid');
                setTimeout(() => horasInput.classList.remove('is-invalid'), 1500);
                return;
            }
            // Suma con redondeo a 1 decimal para evitar acumulación de error de float
            // Ej: 0.3 + 0.3 = 0.6000000000000001 → Math.round(6) / 10 = 0.6
            acumulado[tipo] = Math.round(((acumulado[tipo] || 0) + horas) * 10) / 10;
            horasInput.value = '';
            refrescarPreview();
        });

        // Quitar horas (delegado)
        lista.addEventListener('click', (e) => {
            const btn = e.target.closest('.btn-quitar-he');
            if (!btn) return;
            const tipo = btn.dataset.tipo;
            if (tipo in acumulado) {
                acumulado[tipo] = 0;
                refrescarPreview();
            }
        });

        // Si llegamos con horas ya acumuladas (modo edicion), reflejarlas de
        // una vez en la UI -- sin esto "lista"/total quedarian vacios aunque
        // los hidden ya trajeran los valores reales.
        if (Object.values(acumulado).some((v) => v > 0)) {
            actualizarTotal();
            renderLista();
        }
    }

    // ── Listener post-HTMX: activa offcanvas y configura form ────────────────

    function setupOffcanvasLoadListener() {
        // Destruir la instancia Bootstrap del offcanvas ANTES de que HTMX reemplace el DOM.
        // Sin esto, el elemento viejo queda con listeners activos (backdrop transitionend)
        // que disparan accesos nulos → offcanvas.js:116 Cannot read null.scroll.
        d.body.addEventListener('htmx:beforeSwap', function(evt) {
            if (!evt.detail.target || evt.detail.target.id !== CONTAINER_ID) return;
            const oldEl = evt.detail.target.querySelector('.offcanvas');
            if (oldEl) {
                const oldInst = w.bootstrap?.Offcanvas?.getInstance(oldEl);
                if (oldInst) { try { oldInst.dispose(); } catch (_) {} }
            }
            d.querySelectorAll('.offcanvas-backdrop').forEach(b => b.remove());
            d.body.classList.remove('offcanvas-open', 'modal-open', 'overflow-hidden');
        });

        d.body.addEventListener('htmx:afterSettle', function(evt) {
            const target = evt.detail.target;
            if (!target || target.id !== CONTAINER_ID) return;

            const offcanvasEl = target.querySelector('.offcanvas');
            if (!offcanvasEl) return;

            // BUG REAL (investigado 2026-10-09): este listener reacciona a
            // CUALQUIER swap dentro de #offcanvas-container-nominas, pero el
            // contenedor tambien recibe "offcanvas-devengo-detalle" (vista
            // solo-lectura abierta por nomina_list.js::abrirDetalleNomina(),
            // que YA llama a mostrarOffcanvasSeguro() por su cuenta). Sin
            // este guard, el mismo elemento recibia DOS llamadas a show()
            // casi simultaneas: la segunda getInstance()+dispose() corria
            // mientras la primera seguia animando su transicion, y Bootstrap
            // lanzaba "Uncaught TypeError: Cannot read properties of null
            // (reading 'scroll')" al tocar su ScrollBarHelper ya desechado.
            // Este modulo solo es responsable de "offcanvas-devengo"
            // (formulario crear/editar) -- el detalle tiene su propio owner.
            if (offcanvasEl.id !== 'offcanvas-devengo') return;

            console.log(`${MOD} Activando offcanvas: ${offcanvasEl.id}`);
            _mostrarOffcanvasSeguro(offcanvasEl);
            setupFormUnificado();
            cargarLiquidacionesDisponibles();
            d.getElementById('devengo-contrato-id')?.addEventListener('change', cargarLiquidacionesDisponibles);

            // FASE 4: Limpieza al cerrar offcanvas
            offcanvasEl.addEventListener('hide.bs.offcanvas', () => {
                console.log(`${MOD} Cerrando offcanvas - limpiando estado preseleccionado`);
                _precargarEmpleado = false;
                _empleadoPreseleccionado = null;
                _periodoContexto = null;

                // Resetear campos ocultos
                const empInput   = d.getElementById('devengo-empleado-id');
                const contrInput = d.getElementById('devengo-contrato-id');
                if (empInput)   empInput.value   = '';
                if (contrInput) contrInput.value = '';

                // Limpiar panel de info
                const infoPanel = d.getElementById('panel-info-empleado');
                if (infoPanel) infoPanel.classList.add('d-none');
            }, { once: true });
        });
    }

    // ── Listener guardar nomina (exito / error) ───────────────────────────────

    function setupHTMXListeners() {
        // Listener para éxito en guardado de nómina
        d.body.addEventListener('htmx:afterRequest', function(evt) {
            const target = evt.target;
            if (target.id !== 'btn-guardar-devengo') return;

            const esEdicion  = target.hasAttribute('hx-patch');
            target.disabled  = false;
            target.innerHTML = '<i class="bi bi-check-lg me-1"></i>' + (target.dataset.labelIdle || 'Guardar Nómina');

            if (evt.detail.successful) {
                const oc = d.getElementById('offcanvas-devengo');
                // Capturar ANTES de cerrar: hide.bs.offcanvas limpia
                // _periodoContexto de forma asincrona (setupOffcanvasLoadListener).
                const periodoAfectado = _periodoContexto;

                // Cerrar offcanvas con transición suave
                if (oc) {
                    const bsOc = bootstrap.Offcanvas.getInstance(oc);
                    if (bsOc) {
                        bsOc.hide();
                    }
                }

                // Notificar éxito y recargar ambas tablas
                w.UIManager?.notifySuccess(esEdicion ? '✓ Nómina actualizada correctamente' : '✓ Nómina registrada correctamente');

                // mision "correccion arquitectonica" (2026-09-10): si la
                // liquidacion se hizo desde la pantalla de un periodo,
                // refrescar SUS tablas Pendientes/Liquidados -- sin
                // location.reload() (FASE 16/29 de la mision).
                if (periodoAfectado) {
                    // Pequeño delay: deja terminar la transicion de cierre de
                    // ESTE offcanvas antes de reabrir el de PeriodoDetail
                    // (evita solape visual entre dos .offcanvas-end).
                    setTimeout(() => {
                        w.Sintel?.Empleados?.PeriodoDetail?.refrescarListas?.(periodoAfectado);
                    }, 350);
                }

                // Recargar Master (lista de empleados con nóminas)
                setTimeout(() => {
                    w.Sintel?.Empleados?.NominaList?.reload();
                }, 200);

                console.log(`${MOD} Nómina guardada exitosamente - sincronizando tablas`);
            }
        });

        // Listener para errores en preview-calculo
        d.body.addEventListener('htmx:responseError', function(evt) {
            const target = evt.detail.target;
            if (!target || target.id !== 'devengo-campos-calculados-wrapper') return;

            let msg = 'Error al calcular la nómina. Verifique los datos.';
            try {
                const resp = JSON.parse(evt.detail.xhr.responseText);
                msg = resp.error || resp.detail || msg;
            } catch (_) {}

            target.innerHTML = `
                <div class="alert alert-danger small">
                    <i class="bi bi-exclamation-triangle-fill me-2"></i><strong>Error:</strong> ${msg}
                </div>`;
        });
    }

    // ── Bootstrap ─────────────────────────────────────────────────────────────
    // Guard: ambas funciones registran listeners en `document.body` (persiste
    // entre recargas HTMX del modulo "empleados") — sin este guard, cada
    // recarga del script duplica el flujo completo de guardado (FE-A1/A2).
    if (!d.body.dataset.devengoEditorInitialized) {
        d.body.dataset.devengoEditorInitialized = 'true';
        setupHTMXListeners();
        setupOffcanvasLoadListener();
    }

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};
    w.Sintel.Empleados.DevengoEditor = { open, openParaEmpleado, openEditar, openDevengoOffcanvas: open, triggerPreviewCalculo };
    w.DevengosEditor = w.Sintel.Empleados.DevengoEditor;

})(window, document);
