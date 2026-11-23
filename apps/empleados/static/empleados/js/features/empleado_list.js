// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * Empleado List Module — tabla "Empleados" (directorio) es DataTables 3.x
 * (#tabla-empleados, mismo patron ya validado en Ventas/Bancos/Facturas/
 * Clientes/Proveedores/Compras/Gastos -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/empleados/dt/. EmpleadoTable/EmpleadoTableView
 * (django-tables2) retirados. Contratos/Resoluciones/Nominas/Liquidaciones
 * siguen en django-tables2/HTMX -- no migradas en esta pasada.
 * Namespace: window.Sintel.Empleados.EmpleadoList
 *
 * Este archivo maneja: init de la tabla, acciones de fila
 * (ver/editar/eliminar), y el resumen de estadisticas (panel-resumen-empleados,
 * endpoint JSON aparte -- no es una grilla y no cambia con esta migracion).
 */
(function (w, d) {
    'use strict';

    window.Sintel = window.Sintel || {};
    window.Sintel.Empleados = window.Sintel.Empleados || {};

    const TABLA_EMPLEADOS_SELECTOR = '#tabla-empleados';
    const TABLA_EMPLEADOS_URL = '/api/v1/empleados/dt/';
    let _empleadosTablaInicializada = false;

    let empleadoIdEliminar = null;

    var BADGE_ESTADO_EMPLEADO = {
        ACTIVO: ['erp-badge--ok', 'bi-check-circle-fill', 'Activo'],
        // Rediseño 2026-10-29: el retirado queda inactivo, fuera de nuevas nominas, en la cola de borrado del Admin.
        RETIRADO: ['', 'bi-archive', 'Inactivo · espera borrado'],
    };

    function esAdmin() {
        var raiz = d.getElementById('ui-empleados-list');
        return !!raiz && raiz.dataset.rol === 'ADMIN';
    }

    function escapeHtmlEmpleado(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function relativoIngreso(iso) {
        var f = new Date(iso + 'T00:00:00');
        if (isNaN(f.getTime())) return '';
        var hoy = new Date();
        var meses = (hoy.getFullYear() - f.getFullYear()) * 12 + (hoy.getMonth() - f.getMonth());
        if (meses < 1) return 'ingresó este mes';
        if (meses < 12) return meses + (meses === 1 ? ' mes' : ' meses') + ' en la empresa';
        var anios = Math.floor(meses / 12);
        return anios + (anios === 1 ? ' año' : ' años') + ' en la empresa';
    }

    // Foto (si hay) o iniciales en el avatar comun; el nombre y el documento van juntos.
    function renderNombreEmpleado(data, type, row) {
        var nombre = ((row.primer_nombre || '') + ' ' + (row.primer_apellido || '')).trim();
        var ini = ((row.primer_nombre || '?').slice(0, 1) + (row.primer_apellido || '').slice(0, 1)).toUpperCase() || '?';
        var color = row.estado === 'RETIRADO' ? '#94a3b8' : '#2563eb';
        var avatar = row.foto_url
            ? '<img src="' + escapeHtmlEmpleado(row.foto_url) + '" alt="" class="erp-avatar" style="object-fit:cover">'
            : '<span class="erp-avatar" style="--avatar-bg:' + color + '" aria-hidden="true">' + escapeHtmlEmpleado(ini) + '</span>';
        var doc = row.numero_documento ? '<div class="erp-party__meta">Doc. ' + escapeHtmlEmpleado(row.numero_documento) + '</div>' : '';
        return '<div class="erp-party">' + avatar + '<div class="lh-sm"><div class="erp-party__name">' + escapeHtmlEmpleado(nombre || '—') + '</div>' + doc + '</div></div>';
    }

    function renderEstadoEmpleado(value) {
        var cfg = BADGE_ESTADO_EMPLEADO[value] || ['', 'bi-question-circle', value || 'N/A'];
        var titulo = value === 'RETIRADO' ? ' title="Contrato terminado: no entra en nuevas nóminas. Solo el Admin puede borrarlo."' : '';
        return '<span class="erp-badge ' + cfg[0] + '"' + titulo + '><i class="bi ' + cfg[1] + '"></i>' + escapeHtmlEmpleado(cfg[2]) + '</span>';
    }

    function renderIngresoEmpleado(value) {
        if (!value) return '<span class="text-muted">—</span>';
        var f = new Date(value + 'T00:00:00');
        var txt = isNaN(f.getTime()) ? escapeHtmlEmpleado(value) : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
        return '<div class="erp-date lh-sm"><div class="erp-date__main">' + txt + '</div><div class="erp-date__rel">' + relativoIngreso(value) + '</div></div>';
    }

    function renderCargoEmpleado(value) {
        if (!value) return '<span class="text-muted">Sin cargo</span>';
        return '<span class="erp-badge"><i class="bi bi-briefcase"></i>' + escapeHtmlEmpleado(value) + '</span>';
    }

    function renderContactoEmpleado(data, type, row) {
        var filas = [];
        if (row.email) filas.push('<div class="small text-truncate" style="max-width:220px" title="' + escapeHtmlEmpleado(row.email) + '"><i class="bi bi-envelope text-muted me-1"></i>' + escapeHtmlEmpleado(row.email) + '</div>');
        if (row.telefono) filas.push('<div class="small"><i class="bi bi-telephone text-muted me-1"></i>' + escapeHtmlEmpleado(row.telefono) + '</div>');
        return filas.length ? filas.join('') : '<span class="text-muted">—</span>';
    }

    function renderAccionesEmpleado(data, type, row) {
        var nombre = ((row.primer_nombre || '') + ' ' + (row.primer_apellido || '')).trim();
        // PLAN_REDISENO_UX_NOMINA (F3): "Finalizar relacion laboral" como
        // entrada propia (solo visible si ACTIVO) -- antes el retiro solo se
        // podia iniciar encontrando el select Estado dentro de "Editar", sin
        // ninguna senal de que esa es una accion distinta e irreversible.
        var btnRetiro = row.estado === 'ACTIVO'
            ? '<button type="button" class="btn btn-outline-warning btn-retirar-empleado" data-uuid="' + escapeHtmlEmpleado(row.uuid) + '" title="Finalizar relación laboral" aria-label="Finalizar relación laboral"><i class="bi bi-box-arrow-right"></i></button>'
            : '';
        // Purga protegida: solo el Admin y solo sobre inactivos (el backend lo exige igual).
        var btnBorrar = (row.estado === 'RETIRADO' && esAdmin())
            ? '<button type="button" class="btn btn-outline-danger btn-eliminar-empleado solo-admin" data-uuid="' + escapeHtmlEmpleado(row.uuid) + '" data-nombre="' + escapeHtmlEmpleado(nombre) + '" data-doc="' + escapeHtmlEmpleado(row.numero_documento || '') + '" title="Borrar definitivamente (en espera de borrado)" aria-label="Borrar colaborador"><i class="bi bi-trash"></i></button>'
            : '';
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-ver-empleado" data-uuid="' + escapeHtmlEmpleado(row.uuid) + '" title="Ver ficha" aria-label="Ver ficha"><i class="bi bi-eye"></i></button>' +
            '<button type="button" class="btn btn-outline-secondary btn-editar-empleado solo-admin" data-uuid="' + escapeHtmlEmpleado(row.uuid) + '" title="Editar" aria-label="Editar colaborador"><i class="bi bi-pencil"></i></button>' +
            btnRetiro + btnBorrar +
            (esAdmin() ? '<button type="button" class="btn btn-danger btn-eliminar-definitivo solo-admin" data-uuid="' + escapeHtmlEmpleado(row.uuid) + '" data-nombre="' + escapeHtmlEmpleado(nombre) + '" title="Eliminar definitivamente con todo su historial" aria-label="Eliminar definitivamente"><i class="bi bi-trash-fill"></i></button>' : '') +
            '</div>';
    }

    // La columna 0 (foto) se conserva vacia y oculta para no mover los indices de filtro del servidor.
    var EMPLEADOS_COLUMNS = [
        { data: null, title: '', orderable: false, searchable: false, visible: false, render: function () { return ''; } },
        { data: null, title: 'Colaborador', render: renderNombreEmpleado },
        { data: 'estado', title: 'Estado', render: renderEstadoEmpleado },
        { data: 'fecha_ingreso', title: 'Ingreso', render: renderIngresoEmpleado },
        { data: 'cargo', title: 'Cargo', orderable: false, render: renderCargoEmpleado },
        { data: null, title: 'Contacto', orderable: false, searchable: false, render: renderContactoEmpleado },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAccionesEmpleado },
    ];

    function initEmpleadosTabla() {
        if (_empleadosTablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_EMPLEADOS_SELECTOR, TABLA_EMPLEADOS_URL, EMPLEADOS_COLUMNS, {
            pageLength: 20,
            order: [[1, 'asc']],
            createdRow: function (row, data) { row.dataset.uuid = data.uuid || ''; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-people"></i>' +
                '<strong>Aún no tienes colaboradores</strong>' +
                'Registra el primero con «Nuevo colaborador» o impórtalos desde un archivo.</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos colaboradores con esa búsqueda</strong>' +
                'Prueba con otro nombre o documento.</div>',
        });
        _empleadosTablaInicializada = true;
    }

    /**
     * empleados.module.js invoca init() al activarse el sub-tab "Empleados"
     * -- initEmpleadosTabla() es idempotente (guard _empleadosTablaInicializada),
     * asi que es seguro llamarla aqui tambien (cubre el caso de que el tab
     * estuviera oculto -- display:none -- cuando setup() corrio la primera vez).
     */
    function init() {
        initEmpleadosTabla();
        loadSummary('#panel-resumen-empleados');
    }

    function reload() {
        if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_EMPLEADOS_SELECTOR);
        }
        d.body.dispatchEvent(new CustomEvent('empleado-updated'));
    }

    /**
     * Cargar resumen de empleados usando window.http
     */
    async function loadSummary(selector) {
        const element = document.querySelector(selector);
        if (!element) return;

        const url = window.Sintel.Empleados.API.empleados.summary;

        try {
            const res = await window.Sintel.Core.Http.request('GET', url);
            if (res.ok) {
                const data = res.data;

                const totalEmpEl = document.getElementById('total-empleados');
                const activosEl = document.getElementById('total-contratos-activos');
                const nominasEl = document.getElementById('total-nominas');
                const costoEl = document.getElementById('costo-nomina-mes');

                if (totalEmpEl) totalEmpEl.textContent = data.total_empleados || 0;
                if (activosEl) activosEl.textContent = data.empleados_activos || 0;
                if (nominasEl) nominasEl.textContent = data.empleados_pagados || 0;
                // G5-02: mes de referencia (ultimo pagado si el actual no tiene) y aviso de atraso.
                const subNom = document.getElementById('total-nominas-sub');
                const subCosto = document.getElementById('costo-nomina-sub');
                const mesTxt = data.mes_referencia ? ' · ' + data.mes_referencia : '';
                if (subNom) subNom.textContent = 'Ya recibieron su pago' + (data.mes_referencia_es_ultimo_pagado ? mesTxt + ' (último mes pagado)' : '');
                if (subCosto) {
                    subCosto.textContent = data.nomina_atrasada
                        ? data.nomina_atrasada_detalle
                        : 'Lo que cuesta este mes' + (data.mes_referencia_es_ultimo_pagado ? mesTxt + ' (último mes pagado)' : '');
                    subCosto.classList.toggle('text-danger', !!data.nomina_atrasada);
                }
                if (costoEl) {
                    const val = parseFloat(data.total_nomina_mes) || 0;
                    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
                    costoEl.textContent = (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
                        ? w.DOMUtils.formatCurrency(val, { minimumFractionDigits: 0 })
                        : new Intl.NumberFormat('es-CO', {
                            style: 'currency', currency: 'COP', minimumFractionDigits: 0
                        }).format(val);
                }
            } else {
                throw new Error(res.data?.detail || 'Error cargando resumen');
            }
        } catch (err) {
            console.error('[EmpleadoList] Error cargando summary:', err);
        }
    }

    /**
     * Ver detalle de empleado cargando el offcanvas en modo lectura
     */
    async function verDetalle(uuid) {
        if (!uuid) return;
        const apiUrl = window.Sintel?.Empleados?.API?.empleados?.gestorOffcanvas || '/api/v1/empleados/gestor-offcanvas/';
        const url = `${apiUrl}?tipo=empleado&mode=ver&uuid=${uuid}`;
        const containerId = 'offcanvas-container-empleados';

        try {
            await htmx.ajax('GET', url, {
                target: `#${containerId}`,
                swap: 'innerHTML'
            });
        } catch (error) {
            console.error('[EmpleadoList] Error al cargar detalle:', error);
            if (window.UIManager) {
                window.UIManager.notifyError('Error al cargar el detalle del empleado');
            }
        }
    }

    /**
     * Mostrar modal de confirmacion para eliminar.
     */
    function confirmarEliminar(uuid, nombre, doc) {
        empleadoIdEliminar = uuid;

        const modalBody = document.querySelector('#confirmarEliminarModal .modal-body');
        if (modalBody) {
            modalBody.innerHTML = `
                <p class="mb-2">Esta a punto de eliminar permanentemente al empleado:</p>
                <div class="alert alert-warning py-2 mb-3">
                    <strong>${escapeHtmlEmpleado(nombre || 'Colaborador')}</strong>
                    ${doc ? `<span class="text-muted ms-2">Doc: ${escapeHtmlEmpleado(doc)}</span>` : ''}
                </div>
                <p class="text-danger mb-1"><strong>Esta accion eliminara en cascada:</strong></p>
                <ul class="text-danger small mb-3">
                    <li>Todos sus contratos</li>
                    <li>Todos sus registros de nomina</li>
                </ul>
                <p class="text-danger fw-bold mb-0">Esta accion no se puede deshacer.</p>
            `;
        }

        const modalElement = document.getElementById('confirmarEliminarModal');
        if (modalElement) {
            const modal = new bootstrap.Modal(modalElement);
            modal.show();
        }
    }

    /**
     * Ejecutar eliminacion del empleado usando window.http
     */
    async function ejecutarEliminar() {
        if (!empleadoIdEliminar) return;

        const url = window.Sintel.Empleados.API.empleados.detail(empleadoIdEliminar);

        try {
            const res = await window.Sintel.Core.Http.request('DELETE', url);
            if (res.ok) {
                const modalEl = document.getElementById('confirmarEliminarModal');
                if (modalEl) {
                    const modal = bootstrap.Modal.getInstance(modalEl);
                    if (modal) modal.hide();
                }

                if (window.UIManager) {
                    window.UIManager.notifySuccess('Empleado eliminado correctamente');
                }

                reload();
                loadSummary('#panel-resumen-empleados');
            } else {
                let errorMsg = 'Error al eliminar empleado';
                if (res.data) {
                    const detail = res.data.error || res.data.detail;
                    if (detail) {
                        errorMsg = Array.isArray(detail) ? detail.join(', ') : (typeof detail === 'object' ? JSON.stringify(detail) : String(detail));
                    } else if (typeof res.data === 'object') {
                        errorMsg = JSON.stringify(res.data);
                    } else if (typeof res.data === 'string') {
                        errorMsg = res.data;
                    }
                }
                throw new Error(errorMsg);
            }
        } catch (err) {
            console.error('[EmpleadoList] Error eliminando:', err);
            if (window.UIManager) {
                window.UIManager.notifyError(err.message || 'Error al eliminar empleado');
            }
        } finally {
            empleadoIdEliminar = null;
        }
    }

    function editar(id) {
        if (window.Sintel.Empleados.EmpleadoEditor) {
            window.Sintel.Empleados.EmpleadoEditor.open(id);
        } else {
            console.error('[EmpleadoList] EmpleadoEditor no cargado');
        }
    }

    function retirar(id) {
        if (window.Sintel.Empleados.EmpleadoEditor) {
            window.Sintel.Empleados.EmpleadoEditor.open(id, { retiro: true });
        } else {
            console.error('[EmpleadoList] EmpleadoEditor no cargado');
        }
    }

    function crear() {
        if (window.Sintel.Empleados.EmpleadoEditor) {
            window.Sintel.Empleados.EmpleadoEditor.open();
        } else {
            console.error('[EmpleadoList] EmpleadoEditor no cargado');
        }
    }

    // Eliminacion definitiva (solo ADMIN): borra empleado, contratos, nominas y liquidaciones.
    async function eliminarDefinitivo(uuid, nombre) {
        const confirmacion = window.prompt('Se borrará a ' + nombre + ' con TODOS sus contratos, nóminas y liquidaciones. Queda una copia de respaldo y sus asientos se reversan con fecha de hoy. Escriba su número de documento para confirmar:');
        if (confirmacion === null) return;
        const motivo = window.prompt('Motivo (mínimo 15 caracteres):');
        if (motivo === null) return;
        try {
            const res = await window.Sintel.Core.Http.request('POST', window.Sintel.Empleados.API.empleados.eliminarDefinitivo(uuid), { confirmacion: confirmacion.trim(), motivo: motivo.trim() });
            if (res.ok) {
                window.UIManager?.notifySuccess('Empleado eliminado. Apruebe los reversos en Contabilidad.');
                reload();
                loadSummary('#panel-resumen-empleados');
            } else {
                window.UIManager?.handleError(res);
            }
        } catch (err) {
            console.error('[EmpleadoList] Error en eliminacion definitiva:', err);
            window.UIManager?.notifyError('Error al eliminar el empleado');
        }
    }

    // ── Acciones de fila (delegado sobre el panel persistente) ──────────────

    function attachTableListeners() {
        d.body.addEventListener('click', (ev) => {
            if (!ev.target.closest(TABLA_EMPLEADOS_SELECTOR)) return;

            const btnVer = ev.target.closest('.btn-ver-empleado');
            const btnEditar = ev.target.closest('.btn-editar-empleado');
            const btnRetirar = ev.target.closest('.btn-retirar-empleado');
            const btnEliminar = ev.target.closest('.btn-eliminar-empleado');
            const btnDefinitivo = ev.target.closest('.btn-eliminar-definitivo');

            if (btnDefinitivo) {
                ev.preventDefault();
                eliminarDefinitivo(btnDefinitivo.dataset.uuid, btnDefinitivo.dataset.nombre);
                return;
            }

            if (btnVer) {
                ev.preventDefault();
                const uuid = btnVer.dataset.uuid;
                if (uuid) verDetalle(uuid);
                return;
            }

            if (btnEditar) {
                ev.preventDefault();
                const uuid = btnEditar.dataset.uuid;
                if (uuid) editar(uuid);
                return;
            }

            if (btnRetirar) {
                ev.preventDefault();
                const uuid = btnRetirar.dataset.uuid;
                if (uuid) retirar(uuid);
                return;
            }

            if (btnEliminar) {
                ev.preventDefault();
                const uuid = btnEliminar.dataset.uuid;
                if (!uuid) return;
                confirmarEliminar(uuid, btnEliminar.dataset.nombre || '', btnEliminar.dataset.doc || '');
            }
        });
    }

    function setup() {
        initEmpleadosTabla();
        attachTableListeners();

        const filtroEstado = d.getElementById('empleados-filtro-estado-colaborador');
        if (filtroEstado && !filtroEstado.dataset.bound) {
            filtroEstado.dataset.bound = '1';
            filtroEstado.addEventListener('change', function () {
                if (w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
                    // indice 2 = Estado (ColumnFilter EXACT en EmpleadoViewSet.dt())
                    w.Sintel.Core.DataTablesFactory.columnSearch(TABLA_EMPLEADOS_SELECTOR, 2, filtroEstado.value);
                }
            });
        }

        const btnConfirmar = document.getElementById('btn-confirmar-eliminar');
        if (btnConfirmar && !btnConfirmar.dataset.bound) {
            btnConfirmar.dataset.bound = '1';
            btnConfirmar.addEventListener('click', ejecutarEliminar);
        }
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', setup);
    } else {
        setup();
    }

    // Exportar modulo
    window.Sintel.Empleados.EmpleadoList = {
        init,
        reload,
        loadSummary,
        editar,
        verDetalle,
        crear,
        confirmarEliminar,
        ejecutarEliminar
    };

})(window, document);
