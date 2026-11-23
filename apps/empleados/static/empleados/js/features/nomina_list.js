// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * Nomina List Module — Master-Detail.
 *
 * PLAN_REDISENO_UX_NOMINA (2026-10-09): el Master paso de listar empleados
 * con nomina a listar PERIODOS -- flujo pedido: barra lateral de periodos,
 * clic en un periodo muestra las nominas YA creadas en ese periodo, cada
 * fila es un empleado con su nomina de ese periodo (columna Acciones sin
 * cambios). Reutiliza el MISMO endpoint que la pestaña "Periodos de
 * Nomina" (PeriodoNominaViewSet.dt()), solo con la mayoria de columnas
 * ocultas -- no es un segundo listado de periodos independiente.
 *
 * Panel Izquierdo (Master, #tabla-nomina-master): periodos, DataTables 3.x
 * (mismo patron ya validado en Ventas/Bancos/Facturas/Clientes/
 * Proveedores/Compras/Gastos/Empleados), poblado via ajax contra
 * POST /api/v1/empleados/periodos-nomina/dt/. Cada fila lleva
 * data-periodo-uuid (ver createdRow) -- el click en una fila carga el
 * panel Detail.
 *
 * Panel Derecho (Detail, #nomina-detail-panel): nominas creadas en el
 * periodo seleccionado (header + tabla, renderizados server-side juntos
 * porque el header depende del periodo) -- sigue en django-tables2 + HTMX,
 * no es un listado plano independiente (NominaPeriodoDetailTableView,
 * DevengoSelector.get_by_periodo() -- misma fuente que la pestaña
 * "Periodos de Nomina" / tab Liquidados).
 *
 * Namespace: window.Sintel.Empleados.NominaList
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const TABLA_MASTER_SELECTOR = '#tabla-nomina-master';
    const TABLA_MASTER_URL = '/api/v1/empleados/periodos-nomina/dt/';
    const DETAIL_PANEL = '#nomina-detail-panel';
    let _masterTablaInicializada = false;

    let periodoActivoUuid = null;

    var BADGE_ESTADO_PERIODO = {
        ABIERTO: 'erp-badge--info', PRELIQUIDADO: 'erp-badge--info', EN_REVISION: 'erp-badge--pending',
        APROBADO: 'erp-badge--info', PAGADO: 'erp-badge--ok', CERRADO: '',
        ANULADO: 'erp-badge--danger', BLOQUEADO: 'erp-badge--danger',
    };

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    // Columna unica combinada (mismo aspecto que el master anterior:
    // identificador + badge de conteo) -- el resto de columnas del dt()
    // compartido con "Periodos de Nomina" quedan ocultas (ver COLUMNS).
    function renderPeriodoMaster(value, type, row) {
        var cls = BADGE_ESTADO_PERIODO[row.estado] || '';
        var n = row.empleados_count || 0;
        return '<div class="d-flex align-items-start justify-content-between gap-1 py-1">' +
            '<div class="lh-sm"><div class="fw-semibold small">' + escapeHtml(value) + '</div>' +
            '<div class="mt-1"><span class="erp-badge ' + cls + '">' + escapeHtml(row.estado_display || row.estado) + '</span></div></div>' +
            '<span class="small text-muted flex-shrink-0 mt-1" title="Pagos de nómina en este período"><i class="bi bi-people me-1"></i>' + n + '</span>' +
            '</div>';
    }

    // Misma estructura de 8 columnas que periodo_list.js (fields_map/
    // column_filters de PeriodoNominaViewSet.dt() son por indice) -- solo la
    // columna 0 es visible aqui, las demas se ocultan sin dejar de existir
    // (evita romper el contrato de indices del endpoint compartido).
    var COLUMNS = [
        { data: 'periodo_mes', title: 'Período', render: renderPeriodoMaster },
        { data: null, title: 'Vigencia', visible: false, orderable: false },
        { data: 'fecha_pago', title: 'Fecha de Pago', visible: false },
        { data: 'empleados_count', title: 'Empleados', visible: false, orderable: false },
        { data: 'pendientes_count', title: 'Pendientes', visible: false, orderable: false },
        { data: 'total_neto_periodo', title: 'Total Neto', visible: false, orderable: false },
        { data: null, title: 'Estado', visible: false },
        { data: null, title: '', visible: false, orderable: false, searchable: false },
    ];

    function initMasterTabla() {
        if (_masterTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_MASTER_SELECTOR, TABLA_MASTER_URL, COLUMNS, {
            pageLength: 20,
            order: [[0, 'desc']],
            createdRow: function (tr, rowData) {
                tr.setAttribute('data-periodo-uuid', rowData.uuid);
                tr.classList.add('fila-master-nomina');
                tr.style.cursor = 'pointer';
            },
        });
        _masterTablaInicializada = true;
    }

    /**
     * empleados.module.js invoca init() al activarse el sub-tab "Nominas" --
     * initMasterTabla() es idempotente (guard _masterTablaInicializada),
     * seguro llamarla tambien aqui.
     */
    function init() {
        initMasterTabla();
    }

    function redraw() {}

    function reload() {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_MASTER_SELECTOR);
        }
        if (periodoActivoUuid && w.htmx) {
            const detailPanel = d.querySelector(DETAIL_PANEL);
            if (detailPanel) {
                w.htmx.ajax('GET', `/ui/empleados/nominas/periodo/detalle/tabla/?periodo_uuid=${periodoActivoUuid}`, {
                    target: DETAIL_PANEL,
                    swap: 'innerHTML',
                });
            }
        }
    }

    // PLAN_REDISENO_UX_NOMINA: el master ya no selecciona un empleado fijo
    // (ahora selecciona un periodo) -- se mantiene exportado por
    // compatibilidad con devengo_editor.js::open() (uso sin argumentos, hoy
    // sin ningun boton que lo dispare en esta pestaña), que ya maneja bien
    // el caso "sin empleado preseleccionado".
    function getEmpleadoSeleccionado() {
        return null;
    }

    // ── Seleccion de fila en el Master: resaltado visual + carga del Detail ──

    function attachMasterListeners() {
        d.body.addEventListener('click', (ev) => {
            const row = ev.target.closest(TABLA_MASTER_SELECTOR + ' tbody tr[data-periodo-uuid]');
            if (!row) return;
            d.querySelectorAll(TABLA_MASTER_SELECTOR + ' .fila-master-nomina').forEach((r) => r.classList.remove('table-active', 'fw-bold'));
            row.classList.add('table-active', 'fw-bold');
            periodoActivoUuid = row.dataset.periodoUuid || null;
            if (periodoActivoUuid && w.htmx) {
                w.htmx.ajax('GET', `/ui/empleados/nominas/periodo/detalle/tabla/?periodo_uuid=${periodoActivoUuid}`, {
                    target: DETAIL_PANEL,
                    swap: 'innerHTML',
                });
            }
        });
    }

    // ── Acciones del Detail (nueva nomina / anular) ──────────────────────────

    async function anularDevengo(uuid) {
        if (!uuid) return;
        if (!(await w.UIManager?.confirm('¿Confirma anular esta nómina? La operación no puede revertirse.'))) return;
        try {
            // T-9: delega a la SSoT de endpoints (empleados.api.js).
            const resp = await w.Sintel.Core.Http.request('POST', w.Sintel.Empleados.API.devengos.anular(uuid));
            if (resp.ok) {
                w.UIManager?.notifySuccess('Nómina anulada correctamente');
                reload();
            } else {
                w.UIManager?.handleError(resp);
            }
        } catch (err) {
            console.error('[NominaList] Error anulando:', err);
            w.UIManager?.notifyError('Error al anular la nómina');
        }
    }

    // Correccion del ADMIN: anula una nomina aprobada/pagada con motivo; reversa su asiento.
    async function anularContabilizada(uuid) {
        if (!uuid) return;
        const motivo = w.prompt('Motivo de la anulación (mínimo 15 caracteres). La nómina se conserva anulada y su asiento se reversa con fecha de hoy, en borrador. No cambia PILA ni DIAN.');
        if (motivo === null) return;
        if (motivo.trim().length < 15) {
            w.UIManager?.notifyError('El motivo debe tener al menos 15 caracteres.');
            return;
        }
        try {
            const resp = await w.Sintel.Core.Http.request('POST', w.Sintel.Empleados.API.devengos.anularContabilizada(uuid), { motivo: motivo.trim() });
            if (resp.ok) {
                w.UIManager?.notifySuccess('Nómina anulada. Apruebe el reverso en Contabilidad.');
                reload();
            } else {
                w.UIManager?.handleError(resp);
            }
        } catch (err) {
            console.error('[NominaList] Error anulando contabilizada:', err);
            w.UIManager?.notifyError('Error al anular la nómina');
        }
    }

    // feature 2026-10-09: eliminar una nomina DEFINITIVAMENTE (hard delete,
    // no "anular") -- pedido explicito del usuario. DevengoViewSet.destroy()
    // ya existia y ya eliminaba en duro sin restriccion de estado; mismo
    // patron ya probado en liquidacion_list.js/eliminarLiquidacion.
    async function eliminarDevengo(uuid) {
        if (!uuid) return;
        const motivo = w.prompt('Eliminar esta nómina de forma DEFINITIVA, en cualquier estado. Queda una copia de respaldo y, si tiene asiento, se reversa con fecha de hoy. Escriba el motivo (mínimo 15 caracteres):');
        if (motivo === null) return;
        try {
            const resp = await w.Sintel.Core.Http.request('POST', w.Sintel.Empleados.API.devengos.eliminarDefinitivo(uuid), { motivo: motivo.trim() });
            if (resp.ok) {
                w.UIManager?.notifySuccess('Nómina eliminada correctamente');
                reload();
            } else {
                w.UIManager?.handleError(resp);
            }
        } catch (err) {
            console.error('[NominaList] Error eliminando:', err);
            w.UIManager?.notifyError('Error al eliminar la nómina');
        }
    }

    // feature 2026-09-10: "Ver" detalle de una nomina (solo lectura) --
    // mismo patron ya probado en liquidacion_list.js/abrirDetalleLiquidacion.
    // DEUDA-31: envia esta nomina individual al Centro de Aprobaciones --
    // nunca aprueba directo (mismo criterio que PeriodoNomina: aprobar
    // siempre pasa por el Centro de Aprobaciones del Dashboard).
    async function enviarRevisionIndividual(uuid) {
        if (!uuid) return;
        try {
            const resp = await w.Sintel.Core.Http.request('POST', w.Sintel.Empleados.API.devengos.enviarRevisionIndividual(uuid));
            if (resp.ok) {
                w.UIManager?.notifySuccess('Nómina enviada a revisión. Apruébala desde el Centro de Aprobaciones del Dashboard.');
                reload();
            } else {
                w.UIManager?.handleError(resp);
            }
        } catch (err) {
            console.error('[NominaList] Error enviando a revision individual:', err);
            w.UIManager?.notifyError('Error al enviar la nómina a revisión');
        }
    }

    // DEUDA-31: registro manual de pago de esta nomina individual (requiere
    // que ya este APROBADA via Centro de Aprobaciones).
    async function marcarPagadoIndividual(uuid) {
        if (!uuid) return;
        if (!(await w.UIManager?.confirm('¿Confirma registrar el pago de esta nómina individual? Es un registro manual, no ejecuta ninguna transferencia bancaria.'))) return;
        try {
            const resp = await w.Sintel.Core.Http.request('POST', w.Sintel.Empleados.API.devengos.marcarPagadoIndividual(uuid));
            if (resp.ok) {
                w.UIManager?.notifySuccess('Pago de la nómina registrado correctamente');
                reload();
            } else {
                w.UIManager?.handleError(resp);
            }
        } catch (err) {
            console.error('[NominaList] Error marcando pagado individual:', err);
            w.UIManager?.notifyError('Error al registrar el pago de la nómina');
        }
    }

    function abrirDetalleNomina(uuid) {
        const url = `/api/v1/empleados/devengos/${uuid}/render-offcanvas/detalle/`;
        const container = d.getElementById('offcanvas-container-nominas');
        if (!container) {
            console.error('[NominaList] No se encontro #offcanvas-container-nominas');
            return;
        }
        w.htmx.ajax('GET', url, { target: container, swap: 'innerHTML' }).then(() => {
            const el = container.querySelector('.offcanvas');
            if (el) {
                // SSoT: window.Sintel.Core.mostrarOffcanvasSeguro (AGENTS.md §26 — nunca getOrCreateInstance)
                w.Sintel?.Core?.mostrarOffcanvasSeguro(el);
            }
        });
    }

    function attachDetailListeners() {
        const panel = d.querySelector(DETAIL_PANEL);
        if (!panel) return;

        panel.addEventListener('click', (ev) => {
            const btnNueva = ev.target.closest('.btn-nueva-nomina-header');
            if (btnNueva) {
                ev.preventDefault();
                const uuid = btnNueva.dataset.empleadoUuid;
                const nombre = btnNueva.dataset.empleadoNombre;
                w.Sintel?.Empleados?.DevengoEditor?.openParaEmpleado?.(uuid, nombre);
                return;
            }

            // Pedido explicito del usuario (2026-10-09): agregar un empleado
            // pendiente a este periodo SIN salir de la pestaña "Nominas".
            // Reutiliza PeriodoDetail (misma pantalla de "Periodos de
            // Nomina": busqueda de pendientes + "Calcular nomina", ya
            // protegida contra doble pago por UniqueConstraint
            // uniq_nomina_activo_per_empleado_periodo + validate() del
            // serializer) -- nunca una segunda implementacion de alta.
            const btnAgregar = ev.target.closest('.btn-agregar-empleado-periodo');
            if (btnAgregar) {
                ev.preventDefault();
                const periodoUuid = btnAgregar.dataset.periodoUuid;
                if (periodoUuid) w.Sintel?.Empleados?.PeriodoDetail?.open?.(periodoUuid);
                return;
            }

            const btnVer = ev.target.closest('.btn-ver-nomina');
            if (btnVer) {
                ev.preventDefault();
                abrirDetalleNomina(btnVer.dataset.uuid);
                return;
            }

            const btnEditar = ev.target.closest('.btn-editar-nomina');
            if (btnEditar) {
                ev.preventDefault();
                w.Sintel?.Empleados?.DevengoEditor?.openEditar?.(
                    btnEditar.dataset.uuid,
                    btnEditar.dataset.empleadoUuid,
                    btnEditar.dataset.empleadoNombre
                );
                return;
            }

            const btnAnular = ev.target.closest('.btn-anular-nomina');
            if (btnAnular) {
                ev.preventDefault();
                anularDevengo(btnAnular.dataset.uuid);
                return;
            }

            const btnAnularCont = ev.target.closest('.btn-anular-contabilizada');
            if (btnAnularCont) {
                ev.preventDefault();
                anularContabilizada(btnAnularCont.dataset.uuid);
                return;
            }

            const btnEliminar = ev.target.closest('.btn-eliminar-nomina');
            if (btnEliminar) {
                ev.preventDefault();
                eliminarDevengo(btnEliminar.dataset.uuid);
                return;
            }

            const btnEnviarRevisionInd = ev.target.closest('.btn-enviar-revision-individual');
            if (btnEnviarRevisionInd) {
                ev.preventDefault();
                enviarRevisionIndividual(btnEnviarRevisionInd.dataset.uuid);
                return;
            }

            const btnMarcarPagadoInd = ev.target.closest('.btn-marcar-pagado-individual');
            if (btnMarcarPagadoInd) {
                ev.preventDefault();
                marcarPagadoIndividual(btnMarcarPagadoInd.dataset.uuid);
            }
        });
    }

    function setup() {
        initMasterTabla();
        attachMasterListeners();
        attachDetailListeners();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', setup);
    } else {
        setup();
    }

    w.Sintel.Empleados.NominaList = {
        init, reload, redraw, anularDevengo, eliminarDevengo, getEmpleadoSeleccionado,
        enviarRevisionIndividual, marcarPagadoIndividual,
    };

})(window, document);
