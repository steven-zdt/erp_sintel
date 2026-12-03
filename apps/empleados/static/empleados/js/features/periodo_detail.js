// @ts-nocheck
/**
 * Periodo Detail — panel de gestion de un Periodo de Nomina (offcanvas
 * estatico #offcanvas-periodo-detalle, contenido renderizado por JS a partir
 * de GET .../resumen/). Muestra el estado actual, los totales agregados y
 * SOLO las acciones validas desde el estado actual (backend es la autoridad
 * real via HasRole/TRANSICIONES_VALIDAS -- este mapa es unicamente
 * para que el usuario entienda que puede hacer ahora, nunca la unica
 * verificacion).
 * Namespace: window.Sintel.Empleados.PeriodoDetail
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const MOD = '[PeriodoDetail]';
    const OC_ID   = 'offcanvas-periodo-detalle';
    const BODY_ID = 'periodo-detalle-body';
    const TITLE_ID = 'periodo-detalle-titulo';

    const ESTADO_BADGE = {
        ABIERTO:      ['bg-primary', 'bi-unlock'],
        PRELIQUIDADO: ['bg-info text-dark', 'bi-calculator'],
        EN_REVISION:  ['bg-warning text-dark', 'bi-eye'],
        APROBADO:     ['bg-info text-dark', 'bi-hand-thumbs-up'],
        PAGADO:       ['bg-success', 'bi-cash-coin'],
        CERRADO:      ['bg-secondary', 'bi-lock'],
        ANULADO:      ['bg-danger', 'bi-x-circle'],
        BLOQUEADO:    ['bg-dark', 'bi-slash-circle'],
    };

    // Acciones ofrecidas por estado -- cada una referencia un builder de URL
    // ya definido en empleados.api.js (SSoT de endpoints).
    const ACCIONES_POR_ESTADO = {
        ABIERTO:      [
            { key: 'preliquidar',      label: 'Preliquidar',          cls: 'btn-primary',        icon: 'bi-calculator' },
            { key: 'bloquear',         label: 'Bloquear',             cls: 'btn-outline-secondary', icon: 'bi-slash-circle' },
            { key: 'anular',           label: 'Anular período',       cls: 'btn-outline-danger', icon: 'bi-x-circle', confirm: '¿Anular este período? Esta acción no se puede deshacer.' },
        ],
        PRELIQUIDADO: [
            { key: 'enviarRevision',   label: 'Enviar a revisión',    cls: 'btn-primary',        icon: 'bi-send' },
            { key: 'bloquear',         label: 'Bloquear',             cls: 'btn-outline-secondary', icon: 'bi-slash-circle' },
            { key: 'anular',           label: 'Anular período',       cls: 'btn-outline-danger', icon: 'bi-x-circle', confirm: '¿Anular este período? Esta acción no se puede deshacer.' },
        ],
        EN_REVISION:  [
            // LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md):
            // "aprobar" ya NO es un boton directo -- OrdenCompraBusinessService
            // (y ahora PeriodoNominaBusinessService) bloquean esa via (403);
            // la aprobacion real pasa por el Centro de Aprobaciones del
            // Dashboard (ver nota informativa agregada en _renderAcciones()).
            { key: 'rechazarRevision', label: 'Rechazar (volver a preliquidado)', cls: 'btn-outline-warning', icon: 'bi-arrow-counterclockwise' },
            { key: 'bloquear',         label: 'Bloquear',             cls: 'btn-outline-secondary', icon: 'bi-slash-circle' },
            { key: 'anular',           label: 'Anular período',       cls: 'btn-outline-danger', icon: 'bi-x-circle', confirm: '¿Anular este período? Esta acción no se puede deshacer.' },
        ],
        APROBADO:     [
            { key: 'marcarPagado',     label: 'Marcar como pagado',   cls: 'btn-success',        icon: 'bi-cash-coin', confirm: '¿Marcar este período como pagado? Esta acción no se puede deshacer.' },
            { key: 'bloquear',         label: 'Bloquear',             cls: 'btn-outline-secondary', icon: 'bi-slash-circle' },
            { key: 'anular',           label: 'Anular período',       cls: 'btn-outline-danger', icon: 'bi-x-circle', confirm: '¿Anular este período? Esta acción no se puede deshacer.' },
        ],
        PAGADO:       [
            { key: 'cerrar',           label: 'Cerrar período',       cls: 'btn-secondary',      icon: 'bi-lock', confirm: '¿Cerrar este período? Es un estado terminal, sin transiciones de salida.' },
        ],
        CERRADO:      [],
        ANULADO:      [],
        BLOQUEADO:    [], // manejado aparte -- requiere elegir estado destino
    };

    // mision auditoria nomina "correccion arquitectonica" (2026-09-10):
    // tabs Pendientes/Liquidados (FASE 9-17) -- backend es la UNICA autoridad
    // de quien esta pendiente (EmpleadoSelector.get_empleados_pendientes_
    // para_periodo()), este modulo nunca calcula eso localmente.
    let _periodoActualUuid = null;
    let _pendientesSearchDebounce = null;

    function _money(v) {
        const n = Number(v || 0);
        // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
        if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
            return w.DOMUtils.formatCurrency(n, { minimumFractionDigits: 0, maximumFractionDigits: 0 });
        }
        return n.toLocaleString('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 });
    }

    function _esc(s) {
        return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    }

    // PLAN_REDISENO_UX_NOMINA (F3): separado de Liquidados para que el
    // buscador de Pendientes pueda refrescar SOLO esta tabla en cada
    // tecla (debounce), sin volver a pedir Liquidados en cada busqueda.
    async function _cargarPendientes(uuid, search) {
        const pendWrap = d.getElementById('periodo-pendientes-body');
        if (!pendWrap) return;

        const api = w.Sintel.Empleados.API.periodos;
        const resPend = await w.Sintel.Core.Http.request('GET', api.empleadosPendientes(uuid, search));
        const countPend = d.getElementById('periodo-tab-pendientes-count');

        if (resPend.ok) {
            const rows = resPend.data || [];
            if (countPend) countPend.textContent = rows.length;
            if (rows.length) {
                pendWrap.innerHTML = `
                <table class="table table-sm table-hover mb-0">
                  <thead><tr>
                    <th>Empleado</th><th>Documento</th><th>Cargo</th>
                    <th>Tipo contrato</th><th>Fecha ingreso</th><th class="text-end">Acción</th>
                  </tr></thead>
                  <tbody>
                    ${rows.map(e => `
                      <tr>
                        <td>${_esc(e.nombre_completo)}</td>
                        <td>${_esc(e.numero_documento)}</td>
                        <td>${_esc(e.cargo) || '<span class="text-muted">—</span>'}</td>
                        <td>${_esc(e.contrato_tipo)}</td>
                        <td>${_esc(e.fecha_ingreso)}</td>
                        <td class="text-end">
                          <button type="button" class="btn btn-sm btn-primary btn-liquidar-pendiente"
                            data-empleado-uuid="${_esc(e.uuid)}" data-empleado-nombre="${_esc(e.nombre_completo)}">
                            <i class="bi bi-cash-coin me-1"></i>Calcular nómina
                          </button>
                        </td>
                      </tr>`).join('')}
                  </tbody>
                </table>`;
            } else if (search) {
                pendWrap.innerHTML = '<p class="text-muted small p-3 mb-0">No encontramos empleados elegibles con esa búsqueda.</p>';
            } else {
                pendWrap.innerHTML = '<p class="text-muted small p-3 mb-0">No hay empleados pendientes para este período.</p>';
            }
        } else {
            pendWrap.innerHTML = '<div class="alert alert-danger m-3">No se pudo cargar la lista de pendientes.</div>';
        }
    }

    function _attachBuscadorPendientes(uuid) {
        const input = d.getElementById('periodo-pendientes-search');
        if (!input || input.dataset.bound) return;
        input.dataset.bound = '1';
        input.addEventListener('input', () => {
            clearTimeout(_pendientesSearchDebounce);
            const term = input.value.trim();
            _pendientesSearchDebounce = setTimeout(() => {
                // evita pintar una respuesta obsoleta si el usuario ya
                // cerro/cambio de periodo mientras la peticion estaba en vuelo
                if (_periodoActualUuid !== uuid) return;
                _cargarPendientes(uuid, term);
            }, 300);
        });
    }

    async function _cargarTablasEmpleados(uuid) {
        const pendWrap = d.getElementById('periodo-pendientes-body');
        const liqWrap = d.getElementById('periodo-liquidados-body');
        if (!pendWrap || !liqWrap) return;

        _attachBuscadorPendientes(uuid);

        const api = w.Sintel.Empleados.API.periodos;
        const [, resLiq] = await Promise.all([
            _cargarPendientes(uuid),
            w.Sintel.Core.Http.request('GET', api.empleadosLiquidados(uuid)),
        ]);

        const countLiq = d.getElementById('periodo-tab-liquidados-count');

        if (resLiq.ok) {
            const rows = resLiq.data || [];
            if (countLiq) countLiq.textContent = rows.length;
            liqWrap.innerHTML = rows.length ? `
                <table class="table table-sm table-hover mb-0">
                  <thead><tr>
                    <th>Empleado</th><th>Documento</th><th class="text-end">Días</th>
                    <th class="text-end">Devengado</th><th class="text-end">Deducciones</th><th class="text-end">Neto</th>
                    <th class="text-end">Acciones</th>
                  </tr></thead>
                  <tbody>
                    ${rows.map(dv => `
                      <tr>
                        <td>${_esc(dv.empleado_nombre)}</td>
                        <td>${_esc(dv.empleado_documento)}</td>
                        <td class="text-end">${_esc(dv.dias_laborados)}</td>
                        <td class="text-end">${_money(dv.total_devengado)}</td>
                        <td class="text-end">${_money(dv.total_deducciones)}</td>
                        <td class="text-end fw-semibold text-success">${_money(dv.neto_pagar)}</td>
                        <td class="text-end text-nowrap">
                          <div class="btn-group btn-group-sm">
                            <button type="button" class="btn btn-outline-primary btn-editar-liquidado solo-admin"
                              data-uuid="${_esc(dv.uuid)}" data-empleado-uuid="${_esc(dv.empleado_uuid)}"
                              data-empleado-nombre="${_esc(dv.empleado_nombre)}" title="Editar nómina" aria-label="Editar nómina">
                              <i class="bi bi-pencil"></i></button>
                            <button type="button" class="btn btn-outline-danger btn-eliminar-liquidado solo-admin"
                              data-uuid="${_esc(dv.uuid)}" title="Eliminar nómina" aria-label="Eliminar nómina">
                              <i class="bi bi-trash"></i></button>
                          </div>
                        </td>
                      </tr>`).join('')}
                  </tbody>
                </table>` : '<p class="text-muted small p-3 mb-0">Aún no hay empleados liquidados en este período.</p>';
        } else {
            liqWrap.innerHTML = '<div class="alert alert-danger m-3">No se pudo cargar la lista de liquidados.</div>';
        }
    }

    async function refrescarListas(uuid) {
        // mision "correccion arquitectonica" (2026-09-10), FASE 16/29: refresco
        // SELECTIVO del panel (re-fetch + re-render), nunca location.reload()
        // de la pagina completa. Reusa open() -- reabre el offcanvas (se oculto
        // al abrir "Liquidar", ver btn-liquidar-pendiente abajo) ya con datos
        // frescos: contadores Pendientes/Liquidados + ambas tablas.
        const target = uuid || _periodoActualUuid;
        if (!target) return;
        open(target);
    }

    function _mostrar() {
        const el = d.getElementById(OC_ID);
        if (!el) return;
        if (w.UIManager?.handleOffcanvas) {
            w.UIManager.handleOffcanvas(el, 'show');
        } else {
            w.Sintel?.Core?.mostrarOffcanvasSeguro(el);
        }
    }

    function _renderAcciones(periodo) {
        const api = w.Sintel.Empleados.API.periodos;
        const uuid = periodo.uuid;

        if (periodo.estado === 'BLOQUEADO') {
            return `
              <div class="border-top pt-3 mt-3">
                <label class="form-label small fw-semibold text-muted">Desbloquear hacia</label>
                <div class="d-flex gap-2">
                  <select class="form-select form-select-sm" id="periodo-desbloquear-destino" style="max-width:220px;">
                    <option value="ABIERTO">Abierto</option>
                    <option value="PRELIQUIDADO">Preliquidado</option>
                    <option value="EN_REVISION">En revisión</option>
                    <option value="APROBADO">Aprobado</option>
                  </select>
                  <button type="button" class="btn btn-sm btn-primary btn-accion-periodo" data-accion="desbloquear" data-uuid="${uuid}">
                    <i class="bi bi-unlock me-1"></i>Desbloquear
                  </button>
                </div>
              </div>`;
        }

        const acciones = ACCIONES_POR_ESTADO[periodo.estado] || [];
        const avisoAprobacion = periodo.estado === 'EN_REVISION'
            ? '<div class="alert alert-info small py-2 px-3 mb-2"><i class="bi bi-hourglass-split me-1"></i>Esperando autorización del administrador (<a href="/workspace/#dashboard" target="_blank">Centro de Aprobaciones</a>).</div>'
            : '';
        if (!acciones.length) {
            return avisoAprobacion || '<p class="text-muted small mb-0 mt-3">No hay acciones disponibles desde este estado.</p>';
        }
        const botones = acciones.map(a => `
            <button type="button" class="btn btn-sm ${a.cls} btn-accion-periodo" data-accion="${a.key}" data-uuid="${uuid}"
              ${a.confirm ? `data-confirm="${a.confirm.replace(/"/g, '&quot;')}"` : ''}>
              <i class="bi ${a.icon} me-1"></i>${a.label}
            </button>
        `).join('');
        return `<div class="border-top pt-3 mt-3">${avisoAprobacion}<div class="d-flex flex-wrap gap-2">${botones}</div></div>`;
    }

    // mision "Periodos de Nomina" seccion 15-19 (2026-09-11): costo real de
    // la empresa, no solo el neto pagado -- todos los valores vienen del
    // backend (PeriodoNominaSelector.get_resumen()), nunca calculados aqui.
    function _renderResumenFinanciero(data) {
        const ap = data.aportes_patronales || {};
        return `
          <div class="card mb-3">
            <div class="card-header py-2"><i class="bi bi-cash-stack me-1"></i>Resumen Financiero</div>
            <div class="card-body py-2 small">
              <div class="d-flex justify-content-between"><span>Total devengado</span><span class="fw-semibold">${_money(data.total_devengado)}</span></div>
              <div class="d-flex justify-content-between text-danger"><span>Deducciones (empleado)</span><span>- ${_money(data.total_deducciones)}</span></div>
              <div class="d-flex justify-content-between border-top pt-1 mt-1"><span class="fw-semibold">Total neto a pagar</span><span class="fw-bold text-success">${_money(data.total_neto)}</span></div>

              <div class="text-muted mt-3 mb-1" style="font-size:.75rem; text-transform:uppercase; letter-spacing:.03em;">Aportes a cargo del empleador</div>
              <div class="d-flex justify-content-between"><span>EPS</span><span>${_money(ap.eps_patronal)}</span></div>
              <div class="d-flex justify-content-between"><span>AFP</span><span>${_money(ap.pension_patronal)}</span></div>
              <div class="d-flex justify-content-between"><span>ARL</span><span>${_money(ap.arl_patronal)}</span></div>
              <div class="d-flex justify-content-between"><span>Caja de Compensación</span><span>${_money(ap.caja_compensacion)}</span></div>
              <div class="d-flex justify-content-between"><span>ICBF</span><span>${_money(ap.icbf)}</span></div>
              <div class="d-flex justify-content-between"><span>SENA</span><span>${_money(ap.sena)}</span></div>
              <div class="d-flex justify-content-between border-top pt-1 mt-1"><span class="fw-semibold">Total aportes patronales</span><span class="fw-semibold">${_money(data.total_aportes_patronales)}</span></div>

              <div class="d-flex justify-content-between border-top pt-2 mt-2"><span class="fw-bold">Costo total empresa</span><span class="fw-bold">${_money(data.costo_total_empresa)}</span></div>
            </div>
          </div>`;
    }

    function _render(data) {
        const periodo = data.periodo;
        const [badgeCls, badgeIcon] = ESTADO_BADGE[periodo.estado] || ['bg-secondary', 'bi-question-circle'];

        d.getElementById(TITLE_ID).textContent = `Período ${periodo.periodo_mes}`;

        const body = d.getElementById(BODY_ID);
        body.innerHTML = `
          <div class="d-flex align-items-center justify-content-between mb-3">
            <span class="badge ${badgeCls} fs-6"><i class="bi ${badgeIcon} me-1"></i>${periodo.estado_display}</span>
            <span class="text-muted small"><i class="bi bi-calendar-range me-1"></i>${periodo.fecha_inicio} → ${periodo.fecha_fin}</span>
          </div>

          ${data.retirados_con_pago ? `<div class="alert alert-danger py-2 px-3 small mb-3" role="alert">
            <strong>${data.retirados_con_pago} nómina(s) con fecha de pago posterior al retiro del colaborador.</strong>
            <ul class="mb-0 mt-1">${(data.retirados_con_pago_detalle || []).map(t => `<li>${_esc(t)}</li>`).join('')}</ul>
          </div>` : ''}

          <div class="row g-2 mb-3">
            <div class="col-6 col-md-3">
              <div class="border rounded p-2 text-center h-100">
                <div class="text-muted small">Empleados</div>
                <div class="fw-bold">${data.empleados_incluidos ?? 0}</div>
              </div>
            </div>
            <div class="col-6 col-md-3">
              <div class="border rounded p-2 text-center h-100">
                <div class="text-muted small">Pendientes</div>
                <div class="fw-bold ${data.pendientes ? 'text-warning' : ''}">${data.pendientes ?? 0}</div>
              </div>
            </div>
            <div class="col-6 col-md-3">
              <div class="border rounded p-2 text-center h-100">
                <div class="text-muted small">Devengado</div>
                <div class="fw-bold">${_money(data.total_devengado)}</div>
              </div>
            </div>
            <div class="col-6 col-md-3">
              <div class="border rounded p-2 text-center h-100">
                <div class="text-muted small">Neto</div>
                <div class="fw-bold text-success">${_money(data.total_neto)}</div>
              </div>
            </div>
          </div>

          ${_renderResumenFinanciero(data)}

          <div class="small mb-3">
            <div><span class="text-muted">Fecha de pago planeada:</span> ${periodo.fecha_pago}</div>
            ${periodo.creado_por_nombre ? `<div><span class="text-muted">Creado por:</span> ${periodo.creado_por_nombre}</div>` : ''}
            ${periodo.aprobado_por_nombre ? `<div><span class="text-muted">Aprobado por:</span> ${periodo.aprobado_por_nombre}</div>` : ''}
            ${periodo.pagado_por_nombre ? `<div><span class="text-muted">Pagado por:</span> ${periodo.pagado_por_nombre}</div>` : ''}
            ${periodo.observaciones ? `<div class="mt-1"><span class="text-muted">Observaciones:</span> ${periodo.observaciones}</div>` : ''}
          </div>

          <ul class="nav nav-tabs nav-tabs-sm" role="tablist">
            <li class="nav-item"><button class="nav-link active" data-bs-toggle="tab" data-bs-target="#tab-periodo-pendientes" type="button">
              Pendientes <span class="badge bg-warning text-dark ms-1" id="periodo-tab-pendientes-count">…</span>
            </button></li>
            <li class="nav-item"><button class="nav-link" data-bs-toggle="tab" data-bs-target="#tab-periodo-liquidados" type="button">
              Liquidados <span class="badge bg-success ms-1" id="periodo-tab-liquidados-count">…</span>
            </button></li>
          </ul>
          <div class="tab-content border border-top-0 rounded-bottom mb-3" style="max-height:320px; overflow-y:auto;">
            <div class="tab-pane fade show active" id="tab-periodo-pendientes">
              <div class="p-2 border-bottom bg-body-tertiary">
                <input type="text" class="form-control form-control-sm" id="periodo-pendientes-search"
                  placeholder="Buscar empleado por nombre o documento..." autocomplete="off">
              </div>
              <div id="periodo-pendientes-body">
                <div class="text-center text-muted p-3 small"><span class="spinner-border spinner-border-sm me-1"></span>Cargando...</div>
              </div>
            </div>
            <div class="tab-pane fade" id="tab-periodo-liquidados">
              <div id="periodo-liquidados-body">
                <div class="text-center text-muted p-3 small"><span class="spinner-border spinner-border-sm me-1"></span>Cargando...</div>
              </div>
            </div>
          </div>

          <div id="periodo-detalle-feedback" class="alert d-none mt-3 mb-0" role="alert"></div>

          ${_renderAcciones(periodo)}
        `;
        body.dataset.uuid = periodo.uuid;
    }

    async function _cargar(uuid) {
        const body = d.getElementById(BODY_ID);
        body.innerHTML = `
          <div class="d-flex flex-column align-items-center justify-content-center py-5 text-muted">
            <i class="bi bi-hourglass-split" style="font-size:1.6rem;"></i>
            <p class="mt-2 small mb-0">Cargando...</p>
          </div>`;
        const res = await w.Sintel.Core.Http.request('GET', w.Sintel.Empleados.API.periodos.resumen(uuid));
        if (res.ok) {
            _render(res.data);
            _cargarTablasEmpleados(uuid);
        } else {
            const alerta = document.createElement('div');
            alerta.className = 'alert alert-danger';
            alerta.textContent = `No se pudo cargar el período: ${res.data?.detail || 'error desconocido'}`;
            body.replaceChildren(alerta);
        }
    }

    function open(uuid) {
        if (!uuid) return;
        _periodoActualUuid = uuid;
        _mostrar();
        _cargar(uuid);
    }

    function _feedback(msg, tipo) {
        const fb = d.getElementById('periodo-detalle-feedback');
        if (!fb) return;
        fb.textContent = msg;
        fb.classList.remove('d-none', 'alert-success', 'alert-danger');
        fb.classList.add(tipo === 'ok' ? 'alert-success' : 'alert-danger');
    }

    async function _ejecutarAccion(accion, uuid, btn) {
        const api = w.Sintel.Empleados.API.periodos;
        const urlBuilder = api[accion];
        if (!urlBuilder) { console.error(`${MOD} Acción desconocida: ${accion}`); return; }

        let payload = undefined;
        if (accion === 'desbloquear') {
            const sel = d.getElementById('periodo-desbloquear-destino');
            payload = { estado_destino: sel?.value };
        }

        const original = btn.innerHTML;
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Procesando...';

        try {
            const res = await w.Sintel.Core.Http.request('POST', urlBuilder(uuid), payload);
            if (res.ok) {
                w.UIManager?.notifySuccess('Acción aplicada correctamente');
                w.Sintel.Empleados.PeriodoList?.reload();
                await _cargar(uuid);
            } else {
                const msg = res.data?.detail
                    || (res.data?.estado ? String(res.data.estado) : null)
                    || Object.values(res.data || {}).flat().join(' | ')
                    || 'No se pudo aplicar la acción';
                _feedback(msg, 'error');
                btn.disabled = false;
                btn.innerHTML = original;
            }
        } catch (err) {
            console.error(`${MOD} Error ejecutando ${accion}:`, err);
            _feedback('Error de conexión. Inténtelo nuevamente.', 'error');
            btn.disabled = false;
            btn.innerHTML = original;
        }
    }

    function _attach() {
        const body = d.getElementById(BODY_ID);
        if (!body) return;
        body.addEventListener('click', async (ev) => {
            const btnAccion = ev.target.closest('.btn-accion-periodo');
            if (btnAccion) {
                ev.preventDefault();
                const accion = btnAccion.dataset.accion;
                const uuid = btnAccion.dataset.uuid;
                if (btnAccion.dataset.confirm) {
                    if (!(await w.UIManager?.confirm(btnAccion.dataset.confirm))) return;
                }
                _ejecutarAccion(accion, uuid, btnAccion);
                return;
            }

            // mision "correccion arquitectonica" (2026-09-10), FASE 12: abrir
            // liquidacion individual con empleado + periodo preseleccionados.
            // Se oculta este offcanvas (dos offcanvas .offcanvas-end
            // superpuestos producen backdrops en conflicto) -- se reabre
            // automaticamente al guardar (ver htmx:afterRequest en
            // devengo_editor.js) con los datos ya refrescados.
            // Editar / eliminar una nomina ya liquidada desde este panel (pedido del usuario
            // 2026-12-01). Editar oculta este offcanvas (igual que Liquidar) y lo reabre al
            // guardar con las tablas refrescadas; eliminar pasa por la vista previa en cascada.
            const btnEditarLiq = ev.target.closest('.btn-editar-liquidado');
            if (btnEditarLiq) {
                ev.preventDefault();
                const periodoUuid = _periodoActualUuid;
                const ocInst = w.bootstrap?.Offcanvas?.getInstance(d.getElementById(OC_ID));
                if (ocInst) ocInst.hide();
                w.Sintel?.Empleados?.DevengoEditor?.openEditar?.(
                    btnEditarLiq.dataset.uuid,
                    btnEditarLiq.dataset.empleadoUuid,
                    btnEditarLiq.dataset.empleadoNombre,
                    periodoUuid
                );
                return;
            }

            const btnEliminarLiq = ev.target.closest('.btn-eliminar-liquidado');
            if (btnEliminarLiq) {
                ev.preventDefault();
                const url = w.Sintel.Empleados.API.devengos.detail(btnEliminarLiq.dataset.uuid);
                if (await w.Sintel.Core.Eliminacion.confirmar(url, 'la nómina')) {
                    w.Sintel.Empleados.PeriodoList?.reload();
                    w.Sintel.Empleados.NominaList?.reload?.();
                    refrescarListas(_periodoActualUuid);
                }
                return;
            }

            const btnLiquidar = ev.target.closest('.btn-liquidar-pendiente');
            if (btnLiquidar) {
                ev.preventDefault();
                const empUuid = btnLiquidar.dataset.empleadoUuid;
                const empNombre = btnLiquidar.dataset.empleadoNombre;
                const periodoUuid = _periodoActualUuid;
                const ocInst = w.bootstrap?.Offcanvas?.getInstance(d.getElementById(OC_ID));
                if (ocInst) ocInst.hide();
                w.Sintel?.Empleados?.DevengoEditor?.openParaEmpleado?.(empUuid, empNombre, periodoUuid);
            }
        });
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', _attach);
    } else {
        _attach();
    }

    w.Sintel.Empleados.PeriodoDetail = { open, refrescarListas };

})(window, document);
