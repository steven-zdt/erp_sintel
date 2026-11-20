/**
 * Feature: Ver Detalle Factura - Solo Lectura v2.61.3
 * ⚠️ v2.61.2: Refactorizado para eliminar capacidad de edición - Solo GET y asignación de datos
 * ⚠️ v2.61.2: Cierra offcanvas y muestra warning si la factura retorna 404 (eliminada)
 * ⚠️ v2.61.3: Alineado con backend persisted:True - verifica data.id para detectar persistencia
 * ⚠️ Vanilla JS: Sin dependencias de jQuery
 * ⚠️ API-First: Consume Core API facade (FACTURAS_API_BASE)
 * 
 * Localización: apps/core/static/core/js/facturas/features/ver_detalle_factura.js
 */
(function(w, d) {
    'use strict';

    const MOD = '[facturas.ver-detalle]';
    const FACTURAS_API_BASE = '/api/v1/facturas';

    /**
     * Formatear moneda usando Intl.NumberFormat
     * @param {number|string} value - Valor a formatear
     * @param {string} currency - Código de moneda (default: 'COP')
     * @returns {string} Valor formateado
     */
    function formatearMoneda(value, currency = 'COP') {
        if (value === null || value === undefined || value === '') return '$ 0,00';
        const num = parseFloat(value);
        if (isNaN(num)) return '$ 0,00';
        // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js) solo
        // para COP -- DOMUtils.formatCurrency no acepta moneda dinamica, y
        // aqui `currency` viene de `data.moneda`, en teoria no siempre COP.
        if (currency === 'COP' && w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
            return w.DOMUtils.formatCurrency(num, { minimumFractionDigits: 0, maximumFractionDigits: 2 });
        }
        // es-CO: punto de miles y coma decimal -- se conserva `currency` dinamico tal cual (puede ser
        // una moneda extranjera real de la factura, no siempre COP).
        return new Intl.NumberFormat('es-CO', {
            style: 'currency',
            currency: currency,
            minimumFractionDigits: 0,
            maximumFractionDigits: 2
        }).format(num);
    }

    /**
     * Formatear fecha
     * @param {string} value - Fecha en formato ISO
     * @returns {string} Fecha formateada
     */
    function formatearFecha(value) {
        if (!value) return '-';
        try {
            const date = new Date(value);
            return date.toLocaleDateString('es-CO', {
                year: 'numeric',
                month: '2-digit',
                day: '2-digit',
                hour: '2-digit',
                minute: '2-digit'
            });
        } catch (error) {
            return value;
        }
    }

    /**
     * Formatear solo fecha (sin hora) -- usado para fecha_vencimiento,
     * payment_due_date, autorizacion_vigencia_* (DateField, no DateTimeField).
     * @param {string} value - Fecha en formato ISO (YYYY-MM-DD)
     * @returns {string} Fecha formateada
     */
    function formatearSoloFecha(value) {
        if (!value) return '-';
        try {
            const date = new Date(value.length === 10 ? value + 'T00:00:00' : value);
            return date.toLocaleDateString('es-CO', { year: 'numeric', month: '2-digit', day: '2-digit' });
        } catch (error) {
            return value;
        }
    }

    /**
     * Obtener badge de estado
     * @param {string} estado - Estado de la factura
     * @returns {string} HTML del badge
     */
    function pintarEstado(estado) {
        const el = d.getElementById('view_estado');
        if (!el) return;
        const estados = {
            'BORRADOR': { clase: '', icono: 'bi-pencil-square', texto: 'Borrador' },
            'ENVIADA': { clase: 'erp-badge--info', icono: 'bi-send', texto: 'Enviada' },
            'ACEPTADA': { clase: 'erp-badge--ok', icono: 'bi-check-circle-fill', texto: 'Aceptada' },
            'RECHAZADA': { clase: 'erp-badge--danger', icono: 'bi-x-circle-fill', texto: 'Rechazada' },
            'ERROR_TRANSMISION': { clase: 'erp-badge--danger', icono: 'bi-exclamation-triangle-fill', texto: 'Error de transmisión' },
            'ANULADA': { clase: '', icono: 'bi-slash-circle', texto: 'Anulada' }
        };
        const info = estados[estado] || { clase: '', icono: 'bi-dash', texto: estado || 'N/A' };
        el.className = 'erp-badge ' + info.clase;
        const icono = d.createElement('i');
        icono.className = 'bi ' + info.icono;
        el.replaceChildren(icono, d.createTextNode(info.texto));
    }

    /**
     * Arma una fila con textContent: lo que viene del XML de un tercero no se interpreta como HTML.
     * @param {{texto: string, clase: string}[]} celdas
     */
    function armarFila(celdas) {
        const row = d.createElement('tr');
        celdas.forEach(c => {
            const td = d.createElement('td');
            td.className = c.clase || '';
            td.textContent = c.texto;
            row.appendChild(td);
        });
        return row;
    }

    function avisarError(mensaje) {
        if (w.SintelFeedback && typeof w.SintelFeedback.error === 'function') {
            w.SintelFeedback.error(mensaje);
        } else {
            console.error(MOD, mensaje);
        }
    }

    /**
     * Reestructuracion arquitectonica (Facturas = document store): la
     * cotizacion vinculada se muestra como referencia documental de solo
     * lectura -- ya no ofrece vincular/desvincular desde Facturas (accion
     * de negocio ajena, mision §13). cotizacion_uuid/cotizacion_numero
     * siguen siendo campos validos en el DTO, solo se retiro la UI/endpoint
     * de escritura.
     */
    function renderCotizacionVinculada(data) {
        const container = d.getElementById('view_cotizacion_vinculada_container');
        const emptyState = d.getElementById('view_cotizacion_vinculada_empty');
        const card = d.getElementById('view_cotizacion_vinculada_card');
        const label = d.getElementById('view_cotizacion_vinculada_label');

        if (!container || !emptyState || !card || !label) return;

        container.dataset.facturaUuid = data.uuid || '';
        const info = data.cotizacion_vinculada_info || null;

        if (info) {
            emptyState.classList.add('d-none');
            card.classList.remove('d-none');
            card.classList.add('d-flex');
            label.textContent = info.label || info.codigo_unico || info.numero_cotizacion || info.uuid;
            return;
        }

        card.classList.add('d-none');
        card.classList.remove('d-flex');
        emptyState.classList.remove('d-none');
        emptyState.classList.add('d-flex');
    }

    /**
     * Orden de Compra vinculada (reverse de OrdenCompra.factura_asociada) --
     * mismo patron de solo lectura que renderCotizacionVinculada. El vinculo
     * se crea/quita SIEMPRE desde Compras (offcanvas_detalle_compras.html);
     * esta vista solo lo muestra.
     */
    function renderOrdenCompraVinculada(data) {
        const container = d.getElementById('view_orden_compra_vinculada_container');
        const emptyState = d.getElementById('view_orden_compra_vinculada_empty');
        const card = d.getElementById('view_orden_compra_vinculada_card');
        const label = d.getElementById('view_orden_compra_vinculada_label');

        if (!container || !emptyState || !card || !label) return;

        container.dataset.facturaUuid = data.uuid || '';
        const info = data.orden_compra_vinculada_info || null;

        if (info) {
            emptyState.classList.add('d-none');
            card.classList.remove('d-none');
            card.classList.add('d-flex');
            label.textContent = `OC #${info.consecutivo}`;
            return;
        }

        card.classList.add('d-none');
        card.classList.remove('d-flex');
        emptyState.classList.remove('d-none');
        emptyState.classList.add('d-flex');
    }

    /**
     * Modalidad del IVA de la factura (NORMAL / AIU / REVISAR) con su evidencia; en REVISAR un ADMIN
     * la confirma con soporte (POST confirmar-modalidad-iva/). Todo texto del servidor va por textContent.
     */
    function pintarModalidadIva(data) {
        const caja = d.getElementById('view_iva_aiu');
        if (!caja) return;
        const info = data.modalidad_iva_info || {};
        const aiu = data.iva_aiu || {};
        const modalidad = info.modalidad || data.modalidad_iva || 'NORMAL';
        const historial = info.historial || [];
        caja.classList.toggle('d-none', modalidad === 'NORMAL' && !historial.length);
        const badge = d.getElementById('view_iva_aiu_badge');
        const texto = d.getElementById('view_iva_aiu_texto');
        const nota = d.getElementById('view_iva_aiu_nota');
        const moneda = data.moneda || 'COP';
        if (badge) {
            badge.className = 'badge me-1 ' + (modalidad === 'AIU' ? 'text-bg-info' : modalidad === 'REVISAR' ? 'text-bg-warning' : 'text-bg-secondary');
            badge.textContent = modalidad === 'AIU' ? 'IVA AIU' : modalidad === 'REVISAR' ? 'Revisar AIU' : 'IVA normal';
        }
        if (texto) {
            if (modalidad === 'AIU') {
                const base = info.base_gravable || aiu.base_gravable;
                texto.textContent = 'El IVA va solo sobre la utilidad: base gravable ' + formatearMoneda(base, moneda) +
                    (aiu.porcentaje_gravado ? ' (' + aiu.porcentaje_gravado + ' % del subtotal).' : '.');
            } else {
                texto.textContent = info.motivo || '';
            }
        }
        if (nota) {
            const xml = (info.evidencias || {}).xml || {};
            const ultima = historial.length ? historial[historial.length - 1] : null;
            let msg = '';
            if (ultima) msg = 'Confirmada a mano (' + (ultima.por || '') + '): ' + (ultima.motivo || '') + ' — ' + (ultima.fuente || '') + ', ' + (ultima.referencia || '') + '.';
            else if (xml.texto_nota) msg = 'Nota del XML: «' + xml.texto_nota + '»';
            nota.textContent = msg;
            nota.classList.toggle('d-none', !msg);
        }
        const form = d.getElementById('form-confirmar-modalidad-iva');
        if (!form) return;
        form.classList.toggle('d-none', modalidad !== 'REVISAR');
        form.dataset.facturaUuid = data.uuid || '';
        if (form.dataset.enlazado) return;
        form.dataset.enlazado = '1';
        form.addEventListener('submit', async function (ev) {
            ev.preventDefault();
            const msgEl = d.getElementById('confirmar-modalidad-iva-msg');
            const cuerpo = {};
            ['modalidad', 'fuente', 'referencia', 'motivo'].forEach(function (k) {
                cuerpo[k] = (form.querySelector('[name="' + k + '"]').value || '').trim();
            });
            if (!cuerpo.fuente || !cuerpo.referencia || !cuerpo.motivo) {
                msgEl.className = 'small text-danger';
                msgEl.textContent = 'Fuente, referencia y motivo son obligatorios.';
                return;
            }
            const url = `${FACTURAS_API_BASE}/${form.dataset.facturaUuid}/confirmar-modalidad-iva/`;
            const res = await w.Sintel.Core.Http.request('POST', url, cuerpo);
            if (!res.ok) {
                msgEl.className = 'small text-danger';
                const det = res.data || {};
                msgEl.textContent = det.detail || Object.values(det).flat().join(' ') || 'No se pudo confirmar.';
                return;
            }
            msgEl.className = 'small text-success';
            msgEl.textContent = 'Modalidad confirmada.';
            pintarModalidadIva(res.data);
        });
    }

    /**
     * Municipio de prestacion (2026-11-20): solo ventas. Define a que municipio va el ICA de la venta en la hoja 2
     * del F-2593. PATCH a la factura (campo `municipio_prestacion`, codigo DANE de 5 digitos; vacio = la empresa).
     */
    function pintarMunicipioPrestacion(data) {
        const form = d.getElementById('form-municipio-prestacion');
        if (!form) return;
        const esVenta = (data.naturaleza || '') === 'VENTA';
        form.classList.toggle('d-none', !esVenta);
        if (!esVenta) return;
        form.dataset.facturaUuid = data.uuid || '';
        const sel = d.getElementById('factura-municipio-prestacion');
        const otro = d.getElementById('factura-municipio-otro');
        const actual = data.municipio_prestacion || '';
        const conocido = [...sel.options].some((o) => o.value === actual);
        sel.value = conocido ? actual : 'otro';
        otro.value = conocido ? '' : actual;
        otro.classList.toggle('d-none', sel.value !== 'otro');
        d.getElementById('municipio-prestacion-msg').textContent = '';
        if (form.dataset.enlazado) return;
        form.dataset.enlazado = '1';
        sel.addEventListener('change', () => otro.classList.toggle('d-none', sel.value !== 'otro'));
        form.addEventListener('submit', async function (ev) {
            ev.preventDefault();
            const msgEl = d.getElementById('municipio-prestacion-msg');
            const valor = sel.value === 'otro' ? (otro.value || '').trim() : sel.value;
            if (sel.value === 'otro' && !/^\d{5}$/.test(valor)) {
                msgEl.className = 'small text-danger';
                msgEl.textContent = 'El código DANE tiene 5 dígitos.';
                return;
            }
            const url = `${FACTURAS_API_BASE}/${form.dataset.facturaUuid}/`;
            const res = await w.Sintel.Core.Http.request('PATCH', url, { municipio_prestacion: valor });
            if (!res.ok) {
                msgEl.className = 'small text-danger';
                const det = res.data || {};
                msgEl.textContent = det.detail || Object.values(det).flat().join(' ') || 'No se pudo guardar.';
                return;
            }
            msgEl.className = 'small text-success';
            msgEl.textContent = 'Municipio guardado.';
        });
    }

    /**
     * Ver detalle de factura - Solo lectura
     * ⚠️ v2.61.2: Solo hace GET y asigna datos, sin funciones de submit/update
     * @param {string} facturaId - ID de la factura
     */
    async function verDetalleFactura(facturaId) {
        if (!facturaId) {
            console.warn(`${MOD} ID de factura no proporcionado`);
            return;
        }

        try {
            // ⚠️ API-First: Usar Core API facade
            const url = `${FACTURAS_API_BASE}/${facturaId}/`;
            let response;

            // T-9: delega a la SSoT de endpoints (facturas.api.js) primero.
            if (w.facturasAPI && typeof w.facturasAPI.getFactura === 'function') {
                response = await w.facturasAPI.getFactura(facturaId);
            } else if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
                response = await w.Sintel.Core.Http.request('GET', url);
            } else {
                // Fallback a fetch nativo
                const fetchRes = await fetch(url, {
                    headers: {
                        'Accept': 'application/json',
                        'X-CSRFToken': d.querySelector('[name=csrfmiddlewaretoken]')?.value || ''
                    }
                });
                const data = await fetchRes.json();
                response = { ok: fetchRes.ok, status: fetchRes.status, data };
            }

            if (!response.ok) {
                console.error(`${MOD} Error al obtener los datos de la factura:`, response);
                
                // ⚠️ v2.61.2: Si es 404, la factura fue eliminada - cerrar offcanvas
                if (response.status === 404) {
                    const offcanvasEl = d.getElementById('offcanvas-ver-factura');
                    if (offcanvasEl && typeof bootstrap !== 'undefined' && bootstrap.Offcanvas) {
                        const instance = bootstrap.Offcanvas.getInstance(offcanvasEl);
                        if (instance) {
                            instance.hide();
                        }
                    }
                    
                    if (w.SintelFeedback && typeof w.SintelFeedback.warning === 'function') {
                        w.SintelFeedback.warning('La factura ya no existe (puede haber sido eliminada)');
                    } else {
                        avisarError('La factura ya no existe (puede haber sido eliminada)');
                    }
                    return;
                }
                
                if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                    w.UIManager.handleError(response, MOD);
                } else {
                    avisarError('Error al obtener los datos de la factura');
                }
                return;
            }

            const data = response.data || response;

            // ⚠️ Asignar datos a los elementos del DOM
            const setElement = (id, value, formatter = null) => {
                const el = d.getElementById(id);
                if (el) {
                    el.textContent = formatter ? formatter(value) : (value || '-');
                }
            };

            // Información General
            setElement('view_numero_factura', data.numero);
            pintarEstado(data.estado);
            setElement('view_titulo_numero', data.numero);
            setElement('view_fecha_emision', data.fecha_emision, formatearSoloFecha);
            setElement('view_fecha_vencimiento', data.fecha_vencimiento, formatearSoloFecha);
            setElement('view_moneda', data.moneda || 'COP');
            setElement('view_forma_pago', data.forma_pago);
            setElement('view_medio_pago', data.medio_pago_codigo);

            // Nota credito asociada: se muestra solo si existe; si cubre todo el valor, la factura queda anulada
            const nc = data.nota_credito_info;
            const seccionNc = d.getElementById('view_nc_seccion');
            if (seccionNc) seccionNc.style.display = nc ? '' : 'none';
            if (nc) {
                setElement('view_nc_numero', nc.numero);
                setElement('view_nc_fecha', nc.fecha_emision, formatearSoloFecha);
                setElement('view_nc_total', nc.total, (val) => formatearMoneda(val, data.moneda || 'COP'));
                setElement('view_nc_motivo', nc.motivo);
                const aviso = d.getElementById('view_nc_aviso');
                if (aviso) aviso.style.display = nc.anula_factura ? '' : 'none';
            }

            // Emisor
            setElement('view_emisor_razon_social', data.emisor_razon_social);
            setElement('view_emisor_nit', data.emisor_nit);

            // Receptor
            setElement('view_receptor_razon_social', data.receptor_razon_social);
            setElement('view_receptor_nit', data.receptor_nit);

            // Totales
            setElement('view_subtotal', data.subtotal, (val) => formatearMoneda(val, data.moneda || 'COP'));
            setElement('view_impuestos', data.impuestos, (val) => formatearMoneda(val, data.moneda || 'COP'));
            setElement('view_total', data.total, (val) => formatearMoneda(val, data.moneda || 'COP'));
            setElement('view_total_destacado', data.total, (val) => formatearMoneda(val, data.moneda || 'COP'));

            // Modalidad del IVA: AIU (el IVA va solo sobre la utilidad, FST355) o REVISAR (sin certeza)
            pintarModalidadIva(data);
            pintarMunicipioPrestacion(data);

            // Valor en Letras (FST-375 secc. 7/27) -- SIEMPRE generado por
            // backend (FacturaDetailSerializer.get_valor_en_letras), el
            // frontend solo lo muestra, nunca lo calcula.
            if (data.valor_en_letras) {
                const letrasContainer = d.getElementById('view_valor_en_letras_container');
                if (letrasContainer) letrasContainer.style.display = 'block';
                setElement('view_valor_en_letras', data.valor_en_letras);
            }

            // CUFE
            if (data.cufe) {
                setElement('view_cufe', data.cufe);
            }

            // Autorizacion DIAN (FST-375 secc. 11/31) -- solo lectura, oculto
            // si la factura no tiene ningun dato de autorizacion.
            const tieneAutorizacion = data.autorizacion_numero || data.autorizacion_prefijo
                || data.autorizacion_rango_desde || data.autorizacion_vigencia_inicio;
            const bloqueDian = d.getElementById('view_cufe_container');
            if (bloqueDian && (data.cufe || tieneAutorizacion || data.qr_code)) {
                bloqueDian.style.display = 'block';
            }
            if (tieneAutorizacion) {

                if (data.autorizacion_numero) {
                    const wrap = d.getElementById('view_autorizacion_numero_wrap');
                    if (wrap) wrap.style.display = 'block';
                    setElement('view_autorizacion_numero', data.autorizacion_numero);
                }
                if (data.autorizacion_prefijo || data.autorizacion_rango_desde || data.autorizacion_rango_hasta) {
                    const wrap = d.getElementById('view_autorizacion_rango_wrap');
                    if (wrap) wrap.style.display = 'block';
                    const prefijo = data.autorizacion_prefijo || '-';
                    const desde = data.autorizacion_rango_desde ?? '-';
                    const hasta = data.autorizacion_rango_hasta ?? '-';
                    setElement('view_autorizacion_rango', null, () => `${prefijo} (desde ${desde} hasta ${hasta})`);
                }
                if (data.autorizacion_vigencia_inicio || data.autorizacion_vigencia_fin) {
                    const wrap = d.getElementById('view_autorizacion_vigencia_wrap');
                    if (wrap) wrap.style.display = 'block';
                    const inicio = formatearSoloFecha(data.autorizacion_vigencia_inicio);
                    const fin = formatearSoloFecha(data.autorizacion_vigencia_fin);
                    setElement('view_autorizacion_vigencia', null, () => `${inicio} - ${fin}`);
                }
            }

            // QR (FST-375 secc. 13): solo se muestra el texto crudo ya
            // persistido en la factura -- nunca se genera un QR ficticio.
            if (data.qr_code) {
                const qrContainer = d.getElementById('view_qr_container');
                if (qrContainer) qrContainer.style.display = 'block';
                setElement('view_qr_code', data.qr_code);
            }

            renderCotizacionVinculada(Object.freeze(data));
            renderOrdenCompraVinculada(data);

            // Desglose de impuestos (Fase 4)
            const taxBody = d.getElementById('view_impuestos_desglosados_body');
            if (taxBody) {
                taxBody.innerHTML = '';
                const impuestos = data.impuestos_desglosados;
                if (impuestos && Array.isArray(impuestos) && impuestos.length > 0) {
                    impuestos.forEach(tax => {
                        taxBody.appendChild(armarFila([
                            { texto: tax.tipo_impuesto || 'OTRO', clase: 'fw-semibold' },
                            { texto: parseFloat(tax.porcentaje || 0).toFixed(2) + '%', clase: 'text-end erp-num' },
                            { texto: formatearMoneda(tax.base_imponible, data.moneda || 'COP'), clase: 'text-end erp-num' },
                            { texto: formatearMoneda(tax.valor_impuesto, data.moneda || 'COP'), clase: 'text-end erp-num fw-semibold' }
                        ]));
                    });
                } else {
                    const row = d.createElement('tr');
                    row.innerHTML = '<td colspan="4" class="text-center text-muted">No se reportaron impuestos desglosados</td>';
                    taxBody.appendChild(row);
                }
            }

            // Items de la factura
            // ⚠️ v2.61.2: Cargar items desde endpoint separado si no vienen en la respuesta
            const tableBody = d.getElementById('view_detalle_items_body');
            if (tableBody) {
                tableBody.innerHTML = ''; // Limpiar previo

                let items = data.items;
                
                // Si no hay items en la respuesta, cargarlos desde el endpoint de items
                if (!items || !Array.isArray(items) || items.length === 0) {
                    try {
                        // BUG preexistente corregido: .replace('/facturas', '/items-factura')
                        // producia '/api/v1/items-factura' (ruta inexistente,
                        // 404 silencioso capturado abajo) -- la ruta real,
                        // segun apps/facturas/api/urls.py, esta ANIDADA
                        // bajo /facturas/ (router.register(r'items-factura', ...)
                        // dentro del mismo router de FacturaViewSet).
                        const itemsUrl = `${FACTURAS_API_BASE}/items-factura/?factura=${facturaId}`;
                        let itemsResponse;
                        
                        if (w.Sintel && w.Sintel.Core && w.Sintel.Core.Http) {
                            itemsResponse = await w.Sintel.Core.Http.request('GET', itemsUrl);
                        } else {
                            const fetchRes = await fetch(itemsUrl, {
                                headers: {
                                    'Accept': 'application/json',
                                    'X-CSRFToken': d.querySelector('[name=csrfmiddlewaretoken]')?.value || ''
                                }
                            });
                            const itemsData = await fetchRes.json();
                            itemsResponse = { ok: fetchRes.ok, status: fetchRes.status, data: itemsData };
                        }
                        
                        if (itemsResponse.ok && itemsResponse.data) {
                            // Si la respuesta es un objeto con 'results', usar results
                            items = itemsResponse.data.results || itemsResponse.data;
                            if (!Array.isArray(items)) {
                                items = [];
                            }
                        }
                    } catch (error) {
                        console.warn(`${MOD} Error al cargar items:`, error);
                        items = [];
                    }
                }

                if (items && Array.isArray(items) && items.length > 0) {
                    items.forEach(item => {
                        // ⚠️ v2.61.2: Usar valor_unitario en lugar de precio_unitario
                        const valorUnitario = item.valor_unitario || item.precio_unitario || 0;
                        const cantidad = item.cantidad || 0;
                        const total = item.total || (cantidad * valorUnitario);

                        tableBody.appendChild(armarFila([
                            { texto: item.descripcion || '-', clase: 'text-wrap' },
                            { texto: String(parseFloat(cantidad) || 0), clase: 'text-end erp-num' },
                            { texto: formatearMoneda(valorUnitario, data.moneda || 'COP'), clase: 'text-end erp-num' },
                            { texto: formatearMoneda(total, data.moneda || 'COP'), clase: 'text-end erp-num fw-medium' }
                        ]));
                    });
                } else {
                    // Si no hay items, mostrar mensaje
                    const row = d.createElement('tr');
                    row.innerHTML = '<td colspan="4" class="text-center text-muted">No hay items disponibles</td>';
                    tableBody.appendChild(row);
                }
            }

            console.log(`${MOD} Detalle de factura cargado correctamente: ${data.numero || facturaId}`);

        } catch (error) {
            console.error(`${MOD} Error de conexión:`, error);
            if (w.UIManager && typeof w.UIManager.handleError === 'function') {
                w.UIManager.handleError({ ok: false, status: 500, data: { detail: 'Error de conexión' } }, MOD);
            } else {
                avisarError('Error de conexión al obtener los datos de la factura');
            }
        }
    }

    // ⚠️ API Pública: Exponer función para uso externo
    w.VerDetalleFactura = {
        ver: verDetalleFactura
    };

    // ⚠️ Compatibilidad: Alias global
    if (typeof window.verDetalleFactura === 'undefined') {
        window.verDetalleFactura = verDetalleFactura;
    }

})(window, document);
