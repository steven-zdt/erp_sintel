/**
 * Feature: Listado de Facturas v5.1.0
 * - Tablas DataTables 3.x (mismo patron ya validado en Ventas/Bancos -- ver
 *   docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md), pobladas via ajax
 *   contra POST /api/v1/facturas/dt/?naturaleza=venta|compra. Reemplaza
 *   FacturaTable/FacturaTableView (django-tables2, retirados).
 * - v5.1.0: init genérico por escaneo de DOM (`table[data-naturaleza]`) en vez
 *   de una lista fija de 2 selectores -- permite incrustar la MISMA tabla de
 *   Facturas de Compra en otro módulo (Compras) sin lógica nueva. Cada
 *   `<table>` declara su naturaleza (`data-naturaleza`) y opcionalmente
 *   `data-readonly="true"` (oculta Editar/Eliminar por completo -- sin uso
 *   actual, se deja disponible para una tabla que de verdad deba ser de solo
 *   lectura). La inmutabilidad fiscal real (NIT/totales/items) la impone el
 *   backend (`FacturaDetailSerializer.read_only_fields`), no esta tabla.
 * - 2026-11-05 (decision del usuario): dentro del root
 *   `data-facturas-list-root="compras-facturas"` (la vista incrustada en
 *   Compras) el botón Editar NO abre el editor fiscal -- delega a
 *   `Sintel.Compras.gestionarPagoFactura()` (Abonar/Pagar completamente,
 *   mismo SSoT `FacturaBusinessService.registrar_abono()` que usa Ventas).
 *   Eliminar no cambia. La delegación de eventos de fila y la
 *   resolución del Offcanvas de detalle también son genéricas: cualquier
 *   contenedor con `[data-facturas-list-root]` se auto-registra, emparejado
 *   con su propio `[data-offcanvas-container-for]` (mismo valor de atributo)
 *   -- necesario porque cada módulo (`#tab-facturas`/`#tab-compras`) es una
 *   `section.workspace-tab` que workspace.js oculta con `display:none`
 *   cuando no está activa, y un Offcanvas anidado en una sección oculta no
 *   se renderiza aunque sea `position:fixed` (display:none colapsa todo el
 *   subárbol) -- cada módulo necesita su PROPIO contenedor Offcanvas, vivo
 *   dentro de su propia sección.
 * - Este archivo maneja: init de todas las tablas encontradas, acciones de
 *   fila (editar/ver/eliminar), los botones rapidos de "Pago" (columna 5,
 *   estado_pago), el resumen de KPIs (Ventas Netas / Compras Netas,
 *   independiente de la tabla), y el evento 'facturaGuardada' que ahora
 *   recarga todas las tablas via ajax.reload() en vez de HTMX.
 * - No se replico la fila de filtro por columna completa (Cliente/
 *   Vencimiento/Total/DIAN/Cot.) que si tiene Ventas -- alcance acotado
 *   para cubrir primero todas las apps a nivel de UI (busqueda global +
 *   filtro rapido de Pago, que ya cubre el caso de uso mas pedido);
 *   ampliar despues si se prioriza, mismo patron ya probado
 *   (insertarFilaFiltros() post-init) si hace falta.
 * - Simplificación consciente respecto a la versión Tabulator: se retiró el
 *   click-en-fila para abrir el detalle (el botón "Ver" ya cubre ese caso) —
 *   ver REPORTE_FASE_5_PILOTO_TABLAS.md para el detalle de esta decisión.
 */
(function(w, d) {
    'use strict';

    const MOD = '[facturas.list]';

    var BADGE_DIAN = {
        ACEPTADA: ['erp-badge--ok', 'bi-check-circle-fill', 'Aceptada por la DIAN'],
        ENVIADA: ['erp-badge--info', 'bi-send-fill', 'Enviada a la DIAN'],
        BORRADOR: ['', 'bi-pencil', 'Borrador'],
        RECHAZADA: ['erp-badge--danger', 'bi-x-octagon-fill', 'Rechazada'],
        ANULADA: ['erp-badge--danger', 'bi-slash-circle', 'Anulada'],
    };

    function escapeHtml(str) {
        var div = d.createElement('div');
        div.textContent = str == null ? '' : String(str);
        return div.innerHTML;
    }

    function formatFecha(iso) {
        if (!iso) return null;
        iso = String(iso).slice(0, 10);
        var parsed = new Date(iso + 'T00:00:00');
        if (isNaN(parsed.getTime())) return escapeHtml(iso);
        return parsed.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
    }

    function relativo(iso) {
        var hoy = new Date(); hoy.setHours(0, 0, 0, 0);
        var dias = Math.round((new Date(iso + 'T00:00:00') - hoy) / 86400000);
        if (dias === 0) return 'hoy';
        if (dias === 1) return 'mañana';
        if (dias === -1) return 'ayer';
        return dias > 0 ? 'en ' + dias + ' días' : 'hace ' + (-dias) + ' días';
    }

    function iniciales(nombre) {
        var partes = String(nombre || '?').trim().split(/\s+/);
        return ((partes[0] || '?')[0] + (partes.length > 1 ? partes[1][0] : '')).toUpperCase();
    }

    function renderNumero(data, type, row) {
        var ncBadge = row.has_nc
            ? ' <span class="erp-badge erp-badge--pending" title="Tiene nota crédito"><i class="bi bi-arrow-return-left"></i>NC ' +
              escapeHtml(row.nota_credito_numero || '') + '</span>' : '';
        var fecha = formatFecha(row.fecha_emision);
        var fechaHtml = fecha ? '<div class="erp-party__meta mt-1">Emitida ' + fecha + '</div>' : '';
        // IVA AIU: el IVA va solo sobre la utilidad; REVISAR = posible AIU sin certeza
        var ivaBadge = row.modalidad_iva === 'AIU'
            ? ' <span class="erp-badge erp-badge--info" title="IVA AIU: el IVA va solo sobre la utilidad">AIU</span>'
            : (row.modalidad_iva === 'REVISAR'
                ? ' <span class="erp-badge erp-badge--pending" title="Posible AIU sin certeza: revisar y confirmar"><i class="bi bi-question-circle"></i>Revisar AIU</span>'
                : '');
        return '<div class="lh-sm"><div class="fw-semibold">' + escapeHtml(row.numero || '---') + ncBadge + ivaBadge + '</div>' + fechaHtml + '</div>';
    }

    function renderContraparte(data, type, row) {
        var isVenta = row.naturaleza === 'VENTA';
        var nombre = isVenta ? row.receptor_razon_social : row.emisor_razon_social;
        var nit = isVenta ? row.receptor_nit : row.emisor_nit;
        var vinculado = isVenta ? !!row.cliente_uuid : !!row.proveedor_uuid;
        var pin = vinculado
            ? ' <i class="bi bi-link-45deg text-success" title="Ya está vinculado en ' + (isVenta ? 'Clientes' : 'Proveedores') + '"></i>' : '';
        var color = isVenta ? '#16a34a' : '#2563eb';
        return '<div class="erp-party"><span class="erp-avatar" style="--avatar-bg:' + color + '" aria-hidden="true">' + escapeHtml(iniciales(nombre)) + '</span>' +
            '<div class="min-w-0" style="max-width:260px"><div class="erp-party__name text-truncate" title="' + escapeHtml(nombre || '') + '">' + escapeHtml(nombre || '---') + pin + '</div>' +
            '<div class="erp-party__meta">NIT ' + escapeHtml(nit || '—') + '</div></div></div>';
    }

    function renderVencimiento(data, type, row) {
        var val = row.payment_due_date;
        if (!val) return '<span class="text-muted">Sin fecha</span>';
        var hoy = new Date(); hoy.setHours(0, 0, 0, 0);
        var vencimiento = new Date(val + 'T00:00:00');
        var pendiente = row.estado_pago !== 'PAGADA';
        if (pendiente && vencimiento < hoy) {
            return '<div class="erp-date lh-sm"><div class="erp-date__main text-danger fw-semibold"><i class="bi bi-exclamation-triangle-fill me-1"></i>' + escapeHtml(formatFecha(val)) + '</div>' +
                '<div class="erp-date__rel text-danger">Vencida ' + relativo(val) + '</div></div>';
        }
        return '<div class="erp-date lh-sm"><div class="erp-date__main">' + escapeHtml(formatFecha(val)) + '</div>' +
            (pendiente ? '<div class="erp-date__rel">' + relativo(val) + '</div>' : '') + '</div>';
    }

    function renderTotal(value) {
        var formatted = (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(value) : value;
        return '<span class="erp-money erp-num">' + formatted + '</span>';
    }

    function renderEstado(value) {
        var cfg = BADGE_DIAN[value] || ['', 'bi-question-circle', value || '---'];
        return '<span class="erp-badge ' + cfg[0] + '"><i class="bi ' + cfg[1] + '"></i>' + escapeHtml(cfg[2]) + '</span>';
    }

    function renderEstadoPago(value, type, row) {
        if (row && row.pago_no_gestionado) {
            return '<span class="erp-badge" title="Periodo histórico: el ERP no gestiona el pago de este documento (el XML no dice si se pagó)"><i class="bi bi-archive"></i>No gestionado</span>';
        }
        if (value === 'PAGADA') return '<span class="erp-badge erp-badge--ok"><i class="bi bi-check2-all"></i>Pagada</span>';
        if (value === 'PAGO_PARCIAL') return '<span class="erp-badge erp-badge--pending"><i class="bi bi-clock-history"></i>Pago parcial</span>';
        return '<span class="erp-badge erp-badge--danger"><i class="bi bi-exclamation-circle"></i>Pendiente</span>';
    }

    function renderCotizacion(value) {
        if (!value) return '<span class="text-muted">—</span>';
        return '<span class="erp-badge text-truncate" title="' + escapeHtml(value) +
            '" style="max-width:110px;"><i class="bi bi-file-earmark-text"></i>' + escapeHtml(value) + '</span>';
    }

    function renderAccionesCompleto(data, type, row) {
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-edit-factura solo-admin" data-id="' + escapeHtml(row.uuid) + '" title="Editar" aria-label="Editar factura"><i class="bi bi-pencil"></i></button>' +
            '<button type="button" class="btn btn-outline-secondary btn-view-factura" data-id="' + escapeHtml(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
            '<button type="button" class="btn btn-outline-danger btn-delete-factura solo-admin" data-id="' + escapeHtml(row.uuid) + '" title="Eliminar" aria-label="Eliminar factura"><i class="bi bi-trash"></i></button>' +
            '</div>';
    }

    // Documentos electronicos importados (p.ej. Facturas de Compra incrustadas
    // en el modulo Compras): sin Editar/Eliminar -- politica de inmutabilidad
    // de datos fiscales, nunca se reutilizan las acciones de edicion de Ventas.
    function renderAccionesSoloVer(data, type, row) {
        return '<div class="btn-group btn-group-sm">' +
            '<button type="button" class="btn btn-outline-secondary btn-view-factura" data-id="' + escapeHtml(row.uuid) + '" title="Ver detalle" aria-label="Ver detalle"><i class="bi bi-eye"></i></button>' +
            '</div>';
    }

    function buildColumns(readonly) {
        return [
            { data: 'numero', title: 'Factura', render: renderNumero },
            { data: null, title: 'Cliente / Proveedor', orderable: false, render: renderContraparte },
            { data: 'payment_due_date', title: 'Vence', render: renderVencimiento },
            { data: 'total', title: 'Total', className: 'text-end', render: function (v) { return renderTotal(v); } },
            { data: 'estado', title: 'Estado DIAN', render: renderEstado },
            { data: 'estado_pago', title: 'Pago', render: renderEstadoPago },
            { data: 'cotizacion_numero', title: 'Cotización', orderable: false, render: renderCotizacion },
            { data: null, title: '', orderable: false, searchable: false, className: 'text-nowrap', render: readonly ? renderAccionesSoloVer : renderAccionesCompleto },
        ];
    }

    function bindFiltroPago(tabla) {
        var contenedor = d.querySelector('[data-filtros-pago="' + tabla.selector.replace('#', '') + '"]');
        if (!contenedor) return;
        contenedor.addEventListener('click', function (ev) {
            var anuladas = ev.target.closest('[data-filtro-anuladas]');
            if (anuladas) {
                var activo = anuladas.classList.toggle('active');
                anuladas.classList.toggle('btn-secondary', activo);
                anuladas.classList.toggle('btn-outline-secondary', !activo);
                w.Sintel.Core.DataTablesFactory.columnSearch(tabla.selector, 4, activo ? 'ANULADA' : '');
                return;
            }
            // IVA AIU: chips excluyentes; la columna 7 (acciones) la filtra el servidor por modalidad_iva
            var modalidad = ev.target.closest('[data-filtro-modalidad-iva]');
            if (modalidad) {
                var activa = !modalidad.classList.contains('active');
                contenedor.querySelectorAll('[data-filtro-modalidad-iva]').forEach(function (b) { b.classList.remove('active'); });
                modalidad.classList.toggle('active', activa);
                w.Sintel.Core.DataTablesFactory.columnSearch(tabla.selector, 7, activa ? modalidad.getAttribute('data-filtro-modalidad-iva') : '');
                return;
            }
            var btn = ev.target.closest('[data-estado-pago]');
            if (!btn) return;
            contenedor.querySelectorAll('[data-estado-pago]').forEach(function (b) { b.classList.remove('active'); });
            btn.classList.add('active');
            w.Sintel.Core.DataTablesFactory.columnSearch(tabla.selector, 5, btn.getAttribute('data-estado-pago'));
        });
    }

    function initTablas() {
        if (typeof DataTable === 'undefined' || !w.Sintel.Core || !w.Sintel.Core.DataTablesFactory) return;
        d.querySelectorAll('table[data-naturaleza]').forEach(function (table) {
            if (!table.id) {
                console.warn(`${MOD} table[data-naturaleza] sin id, se omite`, table);
                return;
            }
            var selector = '#' + table.id;
            var naturaleza = (table.getAttribute('data-naturaleza') || '').toLowerCase();
            var readonly = table.getAttribute('data-readonly') === 'true';
            w.Sintel.Core.DataTablesFactory.create(
                selector,
                '/api/v1/facturas/dt/?naturaleza=' + naturaleza,
                buildColumns(readonly),
                {
                    pageLength: 20,
                    order: [],
                    emptyTable: '<div class="erp-empty"><i class="bi bi-receipt"></i>' +
                        '<strong>Aún no hay facturas</strong>' +
                        'Impórtalas con el botón «Importar XML».</div>',
                    zeroRecords: '<div class="erp-empty"><i class="bi bi-search"></i>' +
                        '<strong>No encontramos facturas con ese filtro</strong>' +
                        'Prueba otra búsqueda o vuelve a «Todas».</div>',
                }
            );
            bindFiltroPago({ selector: selector });
        });
    }

    function recargarTablas() {
        d.querySelectorAll('table[data-naturaleza]').forEach(function (table) {
            if (table.id) w.Sintel.Core.DataTablesFactory.reload('#' + table.id);
        });
    }

    // ─── Gestion de pago (Abonar / Pagar completamente) de una Factura ─────
    // Decision del usuario (2026-11-05): la inmutabilidad fiscal de una
    // factura (NIT/totales/items) no bloquea gestionar su pago ni eliminarla
    // -- usado por el boton Editar en Compras (Facturas de Compra) y en la
    // pestaña Ventas de este modulo (ver bindListEvents). Mismo SSoT que ya
    // usan Ventas/Compras (FacturaBusinessService.registrar_abono(), via
    // FacturaViewSet.abonar()/pagar-completamente()), llamado directo por
    // uuid de Factura, sin pasar por Venta/OrdenCompra.
    function formatoCop(valor) {
        return (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
            ? w.DOMUtils.formatCurrency(valor) : valor;
    }

    async function gestionarPagoFactura(uuid, onDone) {
        if (typeof Swal === 'undefined' || !w.facturasAPI) {
            console.error(`${MOD} SweetAlert2 o facturasAPI no disponibles para gestionar el pago`);
            return;
        }
        const resp = await w.facturasAPI.getFactura(uuid);
        if (!resp.ok) {
            w.showError && w.showError('No fue posible cargar la factura.');
            return;
        }
        const f = resp.data;
        const saldo = Number(f.saldo || 0);
        const esVenta = f.naturaleza === 'VENTA';  // en ventas el servidor ajusta el abono al saldo por cobrar
        const estadoTxt = f.estado_pago === 'PAGADA' ? 'Pagada'
            : f.estado_pago === 'PAGO_PARCIAL' ? 'Pago parcial' : 'Sin pago';

        const result = await Swal.fire({
            title: 'Gestionar pago',
            html:
                '<p class="text-start small mb-3"><strong>' + (f.numero || '') + '</strong><br>' +
                estadoTxt + ' · Pagado ' + formatoCop(f.valor_pagado) + ' · Saldo ' + formatoCop(saldo) + '</p>' +
                (saldo > 0
                    ? '<input id="swal-monto-abono" type="number" step="0.01" min="0.01" ' +
                      (esVenta ? '' : 'max="' + saldo + '" ') + 'class="swal2-input" placeholder="Monto a abonar">' +
                      (esVenta ? '<p class="text-muted small mb-0">Si supera el saldo por cobrar (neto de ' +
                          'retenciones), se abona solo ese saldo.</p>' : '')
                    : '<p class="text-muted small mb-0">Esta factura no tiene saldo pendiente.</p>'),
            showDenyButton: saldo > 0,
            showCancelButton: true,
            confirmButtonText: 'Abonar',
            denyButtonText: 'Pagar completamente',
            cancelButtonText: 'Cerrar',
            focusConfirm: false,
            showConfirmButton: saldo > 0,
            preConfirm: function () {
                var input = d.getElementById('swal-monto-abono');
                var monto = input ? Number(input.value) : 0;
                if (!monto || monto <= 0) {
                    Swal.showValidationMessage('Ingresa un monto valido.');
                    return false;
                }
                if (!esVenta && monto > saldo) {
                    Swal.showValidationMessage('El monto supera el saldo (' + formatoCop(saldo) + ').');
                    return false;
                }
                return monto;
            },
        });

        if (result.isConfirmed) {
            var abono = await w.facturasAPI.abonarFactura(uuid, result.value);
            if (abono.ok) {
                w.showSuccess && w.showSuccess('Abono registrado.');
                if (typeof onDone === 'function') onDone();
            } else {
                w.showError && w.showError(abono.data?.detail || 'No fue posible registrar el abono.');
            }
        } else if (result.isDenied) {
            var completo = await w.facturasAPI.pagarCompletamenteFactura(uuid);
            if (completo.ok) {
                w.showSuccess && w.showSuccess('Factura pagada completamente.');
                if (typeof onDone === 'function') onDone();
            } else {
                w.showError && w.showError(completo.data?.detail || 'No fue posible registrar el pago.');
            }
        }
    }

    // ── Event Delegation (Editar / Ver / Eliminar) ─────────────────────────────
    // Los botones son server-rendered por tables.py (render_acciones) y
    // conservan las mismas clases/data-id que antes, por eso esta delegacion
    // no cambia. Se ancla a cada [data-facturas-list-root] encontrado
    // (contenedor persistente, no reemplazado por los swaps hx-swap="innerHTML"
    // de cada panel) -- puede haber mas de uno (p.ej. Facturas y la vista
    // incrustada de Facturas de Compra en Compras), cada uno con su propio
    // Offcanvas de detalle ([data-offcanvas-container-for] con el mismo valor
    // de atributo que el root).
    function resolveOffcanvasContainer(gridElement) {
        const key = gridElement.getAttribute('data-facturas-list-root');
        const scoped = key && d.querySelector('[data-offcanvas-container-for="' + key + '"]');
        return scoped || d.getElementById('offcanvas-container-facturas');
    }

    function initListEvents() {
        const roots = d.querySelectorAll('[data-facturas-list-root]');
        if (!roots.length) {
            console.warn(`${MOD} Ningun [data-facturas-list-root] encontrado para eventos`);
            return;
        }
        roots.forEach(bindListEvents);
    }

    function bindListEvents(gridElement) {
        gridElement.addEventListener('click', async (e) => {
            // Toda la fila abre el detalle (los botones siguen ahi para teclado y lectores).
            const fila = e.target.closest('table[data-naturaleza] tbody tr');
            if (fila && !e.target.closest('button, a')) {
                fila.querySelector('.btn-view-factura')?.click();
                return;
            }

            // Botón Editar — delega al offcanvas completo (offcanvas_editar_factura.html, simple=false).
            // Excepcion (decision del usuario, 2026-11-05: "la inmutabilidad fiscal es del documento
            // -- NIT/totales/items -- no del estado de pago ni de eliminar"): en la vista incrustada
            // de Facturas de Compra (root="compras-facturas") y en la pestaña Ventas de este mismo
            // módulo (root="facturas", naturaleza=venta) Editar NO abre el editor fiscal -- abre
            // gestión de pago (Abonar/Pagar completamente). La pestaña Compras de este módulo NO
            // cambia (sigue abriendo el editor fiscal completo -- ahi se editan fecha de vencimiento/
            // forma de pago/medio de pago/cotización/sede de una factura de compra).
            const btnEdit = e.target.closest('.btn-edit-factura');
            if (btnEdit) {
                e.preventDefault();
                e.stopPropagation();

                const id = btnEdit.getAttribute('data-id');
                if (!id) {
                    console.warn(`${MOD} Botón editar sin data-id`);
                    return;
                }

                const root = gridElement.getAttribute('data-facturas-list-root');
                const tabla = btnEdit.closest('table[data-naturaleza]');
                const naturaleza = tabla ? (tabla.getAttribute('data-naturaleza') || '').toLowerCase() : '';
                // El pago de una venta lo registra Cartera (fecha, medio, referencia, historial y
                // reverso); desde aqui solo se lleva a esa pestaña.
                if (root === 'facturas' && naturaleza === 'venta') {
                    w.UIManager?.info?.('El pago de una factura de venta se registra en Cartera.');
                    w.location.hash = '#cartera';
                    return;
                }
                const esGestionPago = root === 'compras-facturas';
                if (esGestionPago) {
                    gestionarPagoFactura(id, recargarTablas);
                    return;
                }

                if (w.AppFacturas && typeof w.AppFacturas.cargarOffcanvas === 'function') {
                    w.AppFacturas.cargarOffcanvas(id, false);
                } else {
                    console.error(`${MOD} AppFacturas.cargarOffcanvas no disponible`);
                }
                return;
            }

            // Botón Ver (abre Offcanvas de solo lectura)
            const btnView = e.target.closest('.btn-view-factura');
            if (btnView) {
                e.preventDefault();
                e.stopPropagation();

                const id = btnView.getAttribute('data-id');
                if (!id) {
                    console.warn(`${MOD} Botón sin data-id`);
                    return;
                }

                const originalHTML = btnView.innerHTML;
                btnView.disabled = true;
                btnView.innerHTML = '<i class="bi bi-hourglass-split"></i>';

                try {
                    const offcanvasContainer = resolveOffcanvasContainer(gridElement);
                    if (!offcanvasContainer) {
                        console.warn(`${MOD} Ningun contenedor de Offcanvas resuelto para este root`);
                        return;
                    }
                    if (!offcanvasContainer.id) {
                        console.warn(`${MOD} Contenedor de Offcanvas sin id, htmx.ajax no puede apuntarle`);
                        return;
                    }

                    // Solo un documento puede estar "abierto" a la vez -- limpiar
                    // cualquier otro contenedor de Offcanvas de Facturas para que
                    // ver_detalle_factura.js (que busca por id global, ej.
                    // #offcanvas-ver-factura) nunca encuentre una copia obsoleta
                    // de otro modulo.
                    d.querySelectorAll('[data-offcanvas-container-for], #offcanvas-container-facturas').forEach(function (c) {
                        if (c !== offcanvasContainer) c.innerHTML = '';
                    });

                    await htmx.ajax('GET', `/api/v1/facturas/gestor-offcanvas/?uuid=${id}&simple=true&readonly=true`, {
                        target: '#' + offcanvasContainer.id,
                        swap: 'innerHTML'
                    });

                    await new Promise(resolve => setTimeout(resolve, 100));

                    let offcanvasEl = offcanvasContainer.querySelector('#offcanvas-ver-factura');
                    if (!offcanvasEl) {
                        offcanvasEl = offcanvasContainer.querySelector('#offcanvas-factura');
                        if (offcanvasEl) {
                            offcanvasEl.id = 'offcanvas-ver-factura';
                            offcanvasEl.setAttribute('aria-labelledby', 'offcanvas-ver-factura-label');
                        }
                    }

                    if (offcanvasEl && typeof bootstrap !== 'undefined' && bootstrap.Offcanvas) {
                        if (w.VerDetalleFactura && typeof w.VerDetalleFactura.ver === 'function') {
                            await w.VerDetalleFactura.ver(id);
                        } else if (typeof window.VerDetalleFactura !== 'undefined' && typeof window.VerDetalleFactura.ver === 'function') {
                            await window.VerDetalleFactura.ver(id);
                        } else if (typeof window.verDetalleFactura === 'function') {
                            await window.verDetalleFactura(id);
                        } else {
                            console.warn(`${MOD} Función verDetalleFactura no disponible.`);
                        }

                        if (w.UIManager?.handleOffcanvas) {
                            w.UIManager.handleOffcanvas(offcanvasEl, 'show');
                        } else {
                            // SSoT: window.Sintel.Core.mostrarOffcanvasSeguro (AGENTS.md §26 — nunca getOrCreateInstance)
                            w.Sintel?.Core?.mostrarOffcanvasSeguro(offcanvasEl);
                        }
                    } else {
                        console.warn(`${MOD} No se pudo abrir el Offcanvas: elemento no encontrado o Bootstrap no disponible`);
                    }
                } catch (error) {
                    console.error(`${MOD} Error al cargar Offcanvas:`, error);
                    if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                        w.SintelFeedback.error('Error al cargar el detalle de la factura');
                    }
                } finally {
                    btnView.disabled = false;
                    btnView.innerHTML = originalHTML;
                }
                return;
            }

            // Botón Eliminar
            const btnDelete = e.target.closest('.btn-delete-factura');
            if (btnDelete) {
                e.preventDefault();
                e.stopPropagation();

                const id = btnDelete.getAttribute('data-id');
                if (!id) {
                    console.warn(`${MOD} Botón eliminar sin data-id`);
                    return;
                }

                if (!(await w.UIManager?.confirm('¿Está seguro de eliminar esta factura? Esta acción no se puede deshacer.'))) {
                    return;
                }

                const originalHTML = btnDelete.innerHTML;
                btnDelete.disabled = true;
                btnDelete.innerHTML = '<i class="bi bi-hourglass-split"></i>';

                try {
                    // T-9: delega a la SSoT de endpoints (facturas.api.js).
                    const res = await w.facturasAPI.deleteFactura(id);

                    if (res.ok) {
                        const offcanvasVerFactura = d.getElementById('offcanvas-ver-factura');
                        const offcanvasFactura = d.getElementById('offcanvas-factura');

                        if (offcanvasVerFactura && typeof bootstrap !== 'undefined' && bootstrap.Offcanvas) {
                            const instance = bootstrap.Offcanvas.getInstance(offcanvasVerFactura);
                            if (instance) instance.hide();
                        }
                        if (offcanvasFactura && typeof bootstrap !== 'undefined' && bootstrap.Offcanvas) {
                            const instance = bootstrap.Offcanvas.getInstance(offcanvasFactura);
                            if (instance) instance.hide();
                        }

                        if (w.SintelFeedback && typeof w.SintelFeedback.success === 'function') {
                            w.SintelFeedback.success('Factura eliminada correctamente');
                        }

                        // Recarga ambos paneles HTMX (mismo evento que dispara facturas_editor.js
                        // al guardar — ver hx-trigger="... facturaGuardada from:document" en list_factura.html)
                        d.dispatchEvent(new Event('facturaGuardada'));

                        if (w.location && w.location.hash !== '#facturas') {
                            w.location.hash = '#facturas';
                        }
                    } else {
                        if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                            w.UIManager.handleError(res, MOD);
                        } else {
                            alert('Error al eliminar la factura');
                        }
                    }
                } catch (error) {
                    console.error(`${MOD} Error al eliminar factura:`, error);
                    if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
                        w.SintelFeedback.error('Error al eliminar la factura');
                    }
                } finally {
                    btnDelete.disabled = false;
                    btnDelete.innerHTML = originalHTML;
                }
                return;
            }
        });

        console.log(`${MOD} Event delegation configurado`);
    }

    // ── Resumen de KPIs (Ventas Netas / Compras Netas) ─────────────────────────
    // Independiente de la tabla — sigue golpeando /api/v1/facturas/summary/.
    let _summaryDebounce = null;
    function loadSummary() {
        clearTimeout(_summaryDebounce);
        _summaryDebounce = setTimeout(_doLoadSummary, 150);
    }

    async function _doLoadSummary() {
        try {
            let summaryRes;
            if (w.facturasAPI && typeof w.facturasAPI.getSummary === 'function') {
                summaryRes = await w.facturasAPI.getSummary();
            } else if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
                summaryRes = await w.Sintel.Core.Http.request('GET', '/api/v1/facturas/summary/');
            } else {
                console.warn(`${MOD} No hay API disponible para cargar summary`);
                return;
            }

            if (!summaryRes.ok) {
                console.error(`${MOD} Error al cargar summary:`, summaryRes);
                return;
            }

            const summary = summaryRes.data || {};
            const ventas = summary.ventas || {};
            const compras = summary.compras || {};

            function formatMoney(value) {
                if (!value || value === '0.00' || value === '0') return '$ 0,00';
                const num = parseFloat(value);
                if (isNaN(num)) return '$ 0,00';
                // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
                if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
                    return w.DOMUtils.formatCurrency(num, { minimumFractionDigits: 0, maximumFractionDigits: 2 });
                }
                return new Intl.NumberFormat('es-CO', {
                    style: 'currency',
                    currency: 'COP',
                    minimumFractionDigits: 0,
                    maximumFractionDigits: 2
                }).format(num);
            }

            const ventasTotalEl = d.getElementById('ventas-total-neto');
            const ventasSubtotalEl = d.getElementById('ventas-subtotal-neto');
            const ventasImpuestosEl = d.getElementById('ventas-impuestos-neto');
            if (ventasTotalEl) ventasTotalEl.textContent = formatMoney(ventas.total_neto || '0.00');
            if (ventasSubtotalEl) ventasSubtotalEl.textContent = formatMoney(ventas.subtotal_neto || '0.00');
            if (ventasImpuestosEl) ventasImpuestosEl.textContent = formatMoney(ventas.impuestos_neto || '0.00');

            // Conteos: solo facturas vigentes; las anuladas (p. ej. por nota credito total) van aparte.
            [['ventas', ventas, 'venta'], ['compras', compras, 'compra']].forEach(function (par) {
                var cant = d.getElementById('facturas-' + par[0] + '-cantidad');
                var anul = d.getElementById('facturas-' + par[0] + '-anuladas');
                if (cant) cant.textContent = par[1].cantidad || 0;
                if (anul) anul.textContent = par[1].anuladas || 0;
                d.querySelectorAll('[data-anuladas-count="' + par[2] + '"]').forEach(function (el) {
                    el.textContent = par[1].anuladas || 0;
                });
                var badge = d.getElementById('badge-count-' + par[0]);
                if (badge) {
                    badge.textContent = par[1].cantidad || 0;
                    badge.style.display = '';
                }
            });

            const comprasTotalEl = d.getElementById('compras-total-neto');
            const comprasSubtotalEl = d.getElementById('compras-subtotal-neto');
            const comprasImpuestosEl = d.getElementById('compras-impuestos-neto');
            if (comprasTotalEl) comprasTotalEl.textContent = formatMoney(compras.total_neto || '0.00');
            if (comprasSubtotalEl) comprasSubtotalEl.textContent = formatMoney(compras.subtotal_neto || '0.00');
            if (comprasImpuestosEl) comprasImpuestosEl.textContent = formatMoney(compras.impuestos_neto || '0.00');

            // Saldo pendiente (Fase 0 de PLAN_SSOT_PAGOS_FACTURACION.md): suma del total de las
            // facturas NO_PAGADA + PAGO_PARCIAL -- aproximado por el total de la factura, no el
            // saldo exacto tras abonos (ese detalle vive hoy en CxP/Cartera).
            const ventasSaldoEl = d.getElementById('ventas-saldo-pendiente');
            const noGest = !!summary.pagos_no_gestionados;
            if (ventasSaldoEl) ventasSaldoEl.textContent = noGest ? 'No gestionado (periodo histórico)' : formatMoney(ventas.saldo_pendiente || '0.00');
            const comprasSaldoEl = d.getElementById('compras-saldo-pendiente');
            if (comprasSaldoEl) comprasSaldoEl.textContent = noGest ? 'No gestionado (periodo histórico)' : formatMoney(compras.saldo_pendiente || '0.00');

            // En un ejercicio historico el estado de pago no se gestiona (badge "No gestionado"):
            // filtrar "Ver por pago" no tiene sentido -> se ocultan esas chips (se conserva
            // "Anuladas", que no depende del pago). Misma fuente de verdad que el badge/saldo.
            d.querySelectorAll('[data-filtros-pago] [data-chips-pago]').forEach(function (grupo) {
                grupo.style.display = noGest ? 'none' : '';
                if (noGest) {
                    // Si quedo un filtro de pago activo, volver a "Todas" para no dejar la tabla
                    // filtrada por un estado que ya no se puede alternar.
                    var activo = grupo.querySelector('[data-estado-pago].active');
                    var todas = grupo.querySelector('[data-estado-pago=""]');
                    if (activo && todas && activo !== todas) todas.click();
                }
            });

            // Desglose por estado de pago: una tarjeta por naturaleza x estado (data-kpi-pago="venta:NO_PAGADA" ...).
            [['venta', ventas], ['compra', compras]].forEach(function (par) {
                var naturaleza = par[0];
                var porEstado = (par[1] && par[1].por_estado_pago) || {};
                ['NO_PAGADA', 'PAGO_PARCIAL', 'PAGADA'].forEach(function (estado) {
                    var card = d.querySelector('[data-kpi-pago="' + naturaleza + ':' + estado + '"]');
                    if (!card) return;
                    var fila = porEstado[estado] || { cantidad: 0, valor: '0.00' };
                    var elCantidad = card.querySelector('[data-campo="cantidad"]');
                    var elValor = card.querySelector('[data-campo="valor"]');
                    if (elCantidad) elCantidad.textContent = fila.cantidad || 0;
                    if (elValor) elValor.textContent = formatMoney(fila.valor || '0.00');
                });
            });
        } catch (error) {
            console.error(`${MOD} Error al cargar summary:`, error);
        }
    }

    // Clic en una tarjeta de #panel-estado-pago: activa la pestana de esa naturaleza y dispara
    // el mismo filtro "Ver por pago" que ya tiene cada tabla (bindFiltroPago).
    function initFiltroEstadoPagoDesdeKpi() {
        var panel = d.getElementById('panel-estado-pago');
        if (!panel || panel.dataset.listo) return;
        panel.dataset.listo = '1';
        panel.addEventListener('click', function (ev) {
            var card = ev.target.closest('[data-kpi-pago]');
            if (!card) return;
            var partes = card.getAttribute('data-kpi-pago').split(':');
            var naturaleza = partes[0];
            var estado = partes[1];
            var tabId = naturaleza === 'venta' ? 'tab-ventas-btn' : 'tab-compras-btn';
            var tabBtn = d.getElementById(tabId);
            if (tabBtn && !tabBtn.classList.contains('active') && typeof bootstrap !== 'undefined') {
                new bootstrap.Tab(tabBtn).show();
            }
            var tablaId = naturaleza === 'venta' ? 'tabla-facturas-venta' : 'tabla-facturas-compra';
            var contenedor = d.querySelector('[data-filtros-pago="' + tablaId + '"]');
            var boton = contenedor && contenedor.querySelector('[data-estado-pago="' + estado + '"]');
            if (boton) boton.click();
        });
    }

    // Fase 5 de PLAN_SSOT_PAGOS_FACTURACION.md: el sidebar tenia 2 entradas ("Facturas de
    // Compra"/"Facturas de Venta", data-naturaleza="compra"/"venta") que abrian este MISMO modulo
    // (data-tab="facturas") -- Facturas sigue siendo un solo modulo, no se duplico. Al hacer clic
    // en cualquiera de las 2, ademas de que workspace.js mostrara la seccion, se activaba la
    // sub-pestana interna correspondiente (mismo mecanismo que initFiltroEstadoPagoDesdeKpi).
    // Auditoria 2026-11-01 (AUDITORIA_DOMINIOS_FACTURACION.md): esas 2 entradas se fusionaron en
    // 1 solo link "Facturas" sin data-naturaleza (workspace.html) porque se veian como 2 modulos
    // separados -- el querySelectorAll de abajo ya no encuentra nada y la funcion queda sin
    // efecto (codigo muerto inalcanzable, mismo patron ya usado en Fase 3b de Cartera/CxP); se
    // deja sin borrar por si se reintroduce el atajo por naturaleza mas adelante.
    function initNavSidebarNaturaleza() {
        var links = d.querySelectorAll('#nav a[data-tab="facturas"][data-naturaleza]');
        if (!links.length) return;
        links.forEach(function (link) {
            link.addEventListener('click', function () {
                var naturaleza = link.getAttribute('data-naturaleza');
                var tabId = naturaleza === 'venta' ? 'tab-ventas-btn' : 'tab-compras-btn';
                requestAnimationFrame(function () {
                    var tabBtn = d.getElementById(tabId);
                    if (tabBtn && typeof bootstrap !== 'undefined') {
                        new bootstrap.Tab(tabBtn).show();
                    }
                });
            });
        });
    }

    // ── Recarga reactiva del resumen + tablas tras guardar factura ──────────
    function initEventListeners() {
        d.addEventListener('facturaGuardada', () => {
            loadSummary();
            recargarTablas();
            console.log(`${MOD} Summary y tablas refrescados tras guardar factura`);
        });
    }

    // ── Inicialización principal ────────────────────────────────────────────
    function init() {
        console.log(`${MOD} Inicializando módulo de listado...`);
        initTablas();
        initListEvents();
        initEventListeners();
        initFiltroEstadoPagoDesdeKpi();
        initNavSidebarNaturaleza();
        loadSummary();
    }

    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    // ── API Pública ─────────────────────────────────────────────────────────
    w.FacturasListModule = {
        init,
        refresh: () => {
            d.dispatchEvent(new Event('facturaGuardada'));
        },
        loadSummary
    };

    if (!w.FacturasModule) {
        w.FacturasModule = {
            refresh: () => d.dispatchEvent(new Event('facturaGuardada'))
        };
    }

})(window, document);
