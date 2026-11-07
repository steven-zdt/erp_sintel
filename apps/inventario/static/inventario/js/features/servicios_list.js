/**
 * servicios_list.js - Controlador de Lista de Servicios
 * Namespace: window.ServiciosList (legacy, consumido por servicios_editor.js)
 *
 * Tabla "Servicios" es DataTables 3.x (#tabla-servicios, mismo patron ya
 * validado en Ventas/Bancos/Facturas/Clientes/Proveedores/Compras/Gastos/
 * Empleados/Proyectos/Inventario -- ver
 * docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), poblada via ajax
 * contra POST /api/v1/inventario/servicios/dt/. ServicioTable/
 * ServicioTableView (django-tables2) retirados.
 *
 * Las acciones de fila (editar/eliminar) se delegan sobre document.body
 * (persistente -- la tabla se recrea via ajax.reload(), nunca via
 * innerHTML swap de un contenedor).
 */
(function (w, d) {
    'use strict';

    const MOD = '[servicios.list]';
    const CORE_API_BASE = '/api/v1/inventario/servicios';
    const TABLA_SELECTOR = '#tabla-servicios';
    const TABLA_URL = '/api/v1/inventario/servicios/dt/';
    let _delegated = false;
    let _tablaInicializada = false;

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    // Columnas 0 y 1 conservan los datos planos (codigo y nombre) para que el buscador y el orden sigan
    // funcionando; el aspecto lo da el render.
    function renderCodigo(value) {
        return value
            ? '<span class="font-monospace text-muted" style="font-size:.8rem">' + escapeHtml(value) + '</span>'
            : '<span class="text-muted">---</span>';
    }

    function renderNombre(value, type, row) {
        if (type !== 'display') return value;
        return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:#0e7490;border-radius:10px" aria-hidden="true"><i class="bi bi-tools"></i></span>' +
            '<div class="erp-party__name text-truncate" style="max-width:300px" title="' + escapeHtml(value || '') + '">' + escapeHtml(value || '—') + '</div></div>';
    }

    function renderCategoria(data, type, row) {
        if (!row.categoria) return '<span class="text-muted small">Sin categoría</span>';
        return '<span class="erp-badge"><i class="bi bi-tag"></i>' + escapeHtml(row.categoria_nombre || '') + '</span>';
    }

    function renderPrecioVenta(value) {
        var n = parseFloat(value) || 0;
        return '<div class="text-end erp-money erp-num">$' + n.toLocaleString('es-CO', { maximumFractionDigits: 0 }) + '</div>';
    }

    function renderActivo(value) {
        return value
            ? '<span class="erp-badge erp-badge--ok"><i class="bi bi-check-circle-fill"></i>Activo</span>'
            : '<span class="erp-badge"><i class="bi bi-pause-circle"></i>Inactivo</span>';
    }

    function renderAcciones(data, type, row) {
        return '<div class="btn-group btn-group-sm" role="group">' +
            '<button type="button" class="btn btn-outline-secondary btn-edit-servicio solo-admin" data-uuid="' + escapeHtml(row.id) + '" title="Editar" aria-label="Editar servicio">' +
            '<i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn btn-outline-danger btn-delete-servicio solo-admin" data-uuid="' + escapeHtml(row.id) + '" title="Eliminar" aria-label="Eliminar servicio">' +
            '<i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    // Nota: en ServicioListSerializer el campo JSON "id" es en realidad el
    // UUID (source='uuid') -- "pk" es el id entero. Los botones de accion
    // usan row.id (mismo patron ya documentado en productos_list.js).
    var COLUMNS = [
        { data: 'codigo', title: 'Código', render: function (v) { return renderCodigo(v); } },
        { data: 'nombre', title: 'Servicio', render: renderNombre },
        { data: null, title: 'Categoría', render: renderCategoria },
        { data: 'precio_venta', title: 'Precio de venta', className: 'text-end', render: function (v) { return renderPrecioVenta(v); } },
        { data: 'activo', title: 'Estado', render: function (v) { return renderActivo(v); } },
        { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: renderAcciones },
    ];

    function initTabla() {
        if (_tablaInicializada) return;
        if (typeof DataTable === 'undefined' || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        w.Sintel.Core.DataTablesFactory.create(TABLA_SELECTOR, TABLA_URL, COLUMNS, {
            pageLength: 20,
            order: [[1, 'asc']],
            createdRow: function (row, data) { row.dataset.uuid = data.id; },
            emptyTable: '<div class="erp-empty"><i class="bi bi-tools"></i>' +
                '<strong>Aún no tienes servicios</strong>' +
                'Crea el primero con el botón «Nuevo servicio».</div>',
            zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                '<strong>No encontramos servicios con esa búsqueda</strong>' +
                'Prueba con otro nombre o código.</div>',
        });
        _tablaInicializada = true;
    }

    function refresh() {
        if (w.Sintel && w.Sintel.Core && w.Sintel.Core.DataTablesFactory) {
            w.Sintel.Core.DataTablesFactory.reload(TABLA_SELECTOR);
        }
    }

    function init() {
        initTabla();
    }

    function initDelegation() {
        if (_delegated) return;
        _delegated = true;

        d.body.addEventListener('click', async (e) => {
            // Toda la fila abre el servicio (los botones siguen ahi para teclado y lectores).
            const fila = e.target.closest('#tabla-servicios tbody tr');
            if (fila && fila.dataset.uuid && !e.target.closest('button, a')) {
                fila.querySelector('.btn-edit-servicio')?.click();
                return;
            }

            // Botón Editar
            const btnEdit = e.target.closest('.btn-edit-servicio');
            if (btnEdit) {
                e.preventDefault();
                const uuid = btnEdit.dataset.uuid;
                if (!uuid) return;

                const originalHTML = btnEdit.innerHTML;
                btnEdit.disabled = true;
                btnEdit.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    await htmx.ajax('GET', `${CORE_API_BASE}/gestor-offcanvas/?id=${uuid}`, {
                        target: '#offcanvas-container-servicios',
                        swap: 'innerHTML'
                    });
                    const offcanvasEl = d.getElementById('offcanvas-inventario-servicio');
                    if (offcanvasEl) w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
                } catch (error) {
                    console.error(`${MOD} Error al cargar Offcanvas:`, error);
                    if (w.SintelFeedback?.error) w.SintelFeedback.error('Error al cargar el formulario de servicio');
                } finally {
                    btnEdit.disabled = false;
                    btnEdit.innerHTML = originalHTML;
                }
                return;
            }

            // Botón Eliminar
            const btnDelete = e.target.closest('.btn-delete-servicio');
            if (btnDelete) {
                e.preventDefault();
                const uuid = btnDelete.dataset.uuid;
                if (!uuid) return;
                if (!(await w.UIManager?.confirm('¿Está seguro de eliminar este servicio? Esta acción no se puede deshacer.'))) return;

                const originalHTML = btnDelete.innerHTML;
                btnDelete.disabled = true;
                btnDelete.innerHTML = '<i class="bi bi-hourglass-split"></i>';
                try {
                    // T-9: delega a la SSoT de endpoints (inventario.api.js).
                    const deleteRes = await w.Sintel.Inventario.API.servicios.delete(uuid);
                    if (!deleteRes.ok) {
                        if (w.UIManager?.handleError) {
                            w.UIManager.handleError(deleteRes, MOD, {
                                modalSelector: '#offcanvas-inventario-servicio',
                                errorContainerSelector: '#form-inventario-servicio-feedback'
                            });
                        }
                        return;
                    }

                    const offcanvasServicio = d.getElementById('offcanvas-inventario-servicio');
                    if (offcanvasServicio && typeof bootstrap !== 'undefined' && bootstrap.Offcanvas) {
                        const instance = bootstrap.Offcanvas.getInstance(offcanvasServicio);
                        if (instance) instance.hide();
                    }

                    if (w.SintelFeedback?.success) w.SintelFeedback.success('Servicio eliminado correctamente');
                    refresh();
                } catch (error) {
                    console.error(`${MOD} Error al eliminar servicio:`, error);
                    if (w.SintelFeedback?.error) w.SintelFeedback.error('Error al eliminar el servicio');
                } finally {
                    btnDelete.disabled = false;
                    btnDelete.innerHTML = originalHTML;
                }
                return;
            }
        });
    }

    initDelegation();

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', initTabla);
    } else {
        initTabla();
    }

    // Namespace legacy plano — servicios_editor.js lo consume directamente,
    // no via window.Sintel.Inventario.Servicios.List.
    if (!w.ServiciosList) {
        w.ServiciosList = {
            init: init,
            recargar: refresh
        };
    }

    // Alias anidado: list_servicios.html referencia
    // window.Sintel.Inventario.Servicios.List.recargar() (boton "Recargar",
    // mismo patron que Productos/Categorias). Sin esto el boton era un no-op.
    w.Sintel = w.Sintel || {};
    w.Sintel.Inventario = w.Sintel.Inventario || {};
    w.Sintel.Inventario.Servicios = w.Sintel.Inventario.Servicios || {};
    w.Sintel.Inventario.Servicios.List = w.ServiciosList;

})(window, document);
