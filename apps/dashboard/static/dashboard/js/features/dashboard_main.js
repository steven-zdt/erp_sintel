// @ts-nocheck
/**
 * Dashboard Main Module v3.9.5
 * Renderiza 5 widgets de métricas consolidadas (Pull Model).
 * Inicializa al activar tab-activated:dashboard desde workspace.js
 *
 * Namespace: window.Sintel.Dashboard.Main
 */
(function(w, d) {
    'use strict';

    const MOD = '[DashboardMain]';
    const CACHE_TTL = 15 * 60 * 1000;

    let _metricas = null;
    let _ultimaActualizacion = 0;
    let _inicializado = false;
    let _sedeTable = null;
    let _sedeFiltros = {
        fecha_inicio: '',
        fecha_fin: ''
    };

    // ── Formatters ──────────────────────────────────────────────────────────

    // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
    const COP = (val) => (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function')
        ? w.DOMUtils.formatCurrency(parseFloat(val) || 0, { minimumFractionDigits: 0 })
        : new Intl.NumberFormat('es-CO', {
            style: 'currency', currency: 'COP', minimumFractionDigits: 0
        }).format(parseFloat(val) || 0);

    // es-CO agrupa con punto de miles; sin estilo de moneda aqui, es un conteo, no un monto.
    const num = (val) => new Intl.NumberFormat('es-CO').format(parseInt(val) || 0);

    // ── Carga de datos ──────────────────────────────────────────────────────

    async function cargarMetricas(forzar = false) {
        const ahora = Date.now();
        if (!forzar && _metricas && (ahora - _ultimaActualizacion) < CACHE_TTL) {
            return _metricas;
        }
        const data = await w.Sintel.Dashboard.obtenerMetricas();
        _ultimaActualizacion = ahora;
        return data;
    }

    // ── Inicializar ─────────────────────────────────────────────────────────

    async function inicializar(forzar = false) {
        if (_inicializado && !forzar) return;
        console.log(`${MOD} Inicializando...`);
        try {
            _metricas = await cargarMetricas(forzar);
            renderizarAtencion();
            renderizarMes();
            renderizarWidgetFacturas();
            renderizarWidgetInventario();
            renderizarWidgetEmpleados();
            renderizarWidgetGastos();
            renderizarWidgetProveedores();
            renderizarWidgetProyectos();
            renderizarWidgetClientes();
            actualizarHeader();
            inicializarTablaSedes();
            cargarAprobaciones();
            _inicializado = true;
        } catch (error) {
            console.error(`${MOD} Error:`, error);
            mostrarError('No se pudieron cargar las métricas del dashboard.');
        }
    }

    // ── Helpers de renderizado ──────────────────────────────────────────────

    const esc = (txt) => {
        const div = d.createElement('div');
        div.textContent = txt == null ? '' : String(txt);
        return div.innerHTML;
    };
    // Solo la etiqueta: el numero ya va grande en la tarjeta.
    const plural = (n, uno, varios) => (parseInt(n) === 1 ? uno : varios);

    /** Lleva al modulo pedido (mismo efecto que pulsarlo en el menu lateral). */
    function irAModulo(tab) {
        const enlace = d.querySelector(`#nav a[data-tab="${tab}"]`);
        if (enlace) enlace.click();
    }

    // Una tarjeta de area: cifra principal y tres de apoyo, con enlace al modulo.
    // filas: [[etiqueta, valor, nivel('alert'|'warn'|'')], ...]
    function areaCard(modulo, icono, variante, titulo, etiquetaPrincipal, valorPrincipal, filas) {
        const rows = filas.map(([et, val, nivel]) =>
            `<div><dt>${esc(et)}</dt><dd class="${nivel ? 'is-' + nivel : ''}">${val}</dd></div>`
        ).join('');
        return `<div class="erp-area ${variante}">
                    <div class="erp-area__head">
                        <span class="erp-area__icon"><i class="bi ${icono}"></i></span>
                        <h6 class="erp-area__title">${esc(titulo)}</h6>
                        <a href="#${modulo}" class="erp-area__link" data-ir="${modulo}">Ver <i class="bi bi-arrow-right-short"></i></a>
                    </div>
                    <div class="erp-area__main erp-num">${valorPrincipal}</div>
                    <div class="erp-area__main-label">${esc(etiquetaPrincipal)}</div>
                    <dl class="erp-area__rows">${rows}</dl>
                </div>`;
    }

    function sinDatos(modulo, icono, variante, titulo) {
        return `<div class="erp-area ${variante}">
                    <div class="erp-area__head">
                        <span class="erp-area__icon"><i class="bi ${icono}"></i></span>
                        <h6 class="erp-area__title">${esc(titulo)}</h6>
                    </div>
                    <p class="erp-area__empty">Aún no hay datos de esta área.</p>
                </div>`;
    }

    const nivelSi = (n, nivel) => (parseInt(n) > 0 ? nivel : '');

    // ── 1. Lo que necesita atencion ─────────────────────────────────────────
    // Se arma con las mismas metricas: lo vencido primero, luego lo pendiente.

    function renderizarAtencion(aprobaciones) {
        const el = d.getElementById('dashboard-atencion');
        if (!el || !_metricas) return;
        const items = [];
        const f = _metricas.facturas, inv = _metricas.inventario, emp = _metricas.empleados;
        const g = _metricas.gastos, p = _metricas.proyectos, prov = _metricas.proveedores;

        const historico = !!_metricas.periodo_historico;
        if (historico) items.push({ nivel: 1, clase: 'erp-kpi--info', icono: 'bi-clock-history', valor: 'Histórico', texto: 'Periodo histórico', sub: 'El pago de sus facturas no se gestiona', ir: 'facturas' });
        if (!historico && f && f.facturas_vencidas > 0) items.push({ nivel: 3, clase: 'erp-kpi--danger', icono: 'bi-exclamation-octagon', valor: num(f.facturas_vencidas), texto: plural(f.facturas_vencidas, 'factura vencida', 'facturas vencidas'), sub: 'Pasó su fecha de pago', ir: 'facturas' });
        if (p && p.tareas_vencidas > 0) items.push({ nivel: 3, clase: 'erp-kpi--danger', icono: 'bi-alarm', valor: num(p.tareas_vencidas), texto: plural(p.tareas_vencidas, 'tarea vencida', 'tareas vencidas'), sub: 'En tus proyectos', ir: 'proyectos' });
        if (aprobaciones && aprobaciones.pendientes > 0) items.push({ nivel: 2, clase: 'erp-kpi--pending', icono: 'bi-check2-square', valor: num(aprobaciones.pendientes), texto: plural(aprobaciones.pendientes, 'solicitud por aprobar', 'solicitudes por aprobar'), sub: 'Esperan tu visto bueno', ancla: 'centro-aprobaciones-section' });
        if (inv && inv.productos_bajo_stock > 0) items.push({ nivel: 2, clase: 'erp-kpi--pending', icono: 'bi-box-seam', valor: num(inv.productos_bajo_stock), texto: plural(inv.productos_bajo_stock, 'producto con stock bajo', 'productos con stock bajo'), sub: 'Conviene reponerlos', ir: 'inventario' });
        if (!historico && emp && emp.nominas_pendientes > 0) items.push({ nivel: 2, clase: 'erp-kpi--pending', icono: 'bi-people', valor: num(emp.nominas_pendientes), texto: plural(emp.nominas_pendientes, 'nómina pendiente', 'nóminas pendientes'), sub: 'Falta procesarlas', ir: 'empleados' });
        // Auditoria UX 2026-12-20: aqui salia "166 gastos pendientes · Sin cerrar", pero ese numero
        // son los gastos vigentes (el modulo Gastos los llama asi y ya suman en los totales): no
        // piden ninguna accion, por eso no van en "Necesita tu atención".
        if (!historico && f && f.facturas_pendientes > 0) items.push({ nivel: 1, clase: 'erp-kpi--info', icono: 'bi-file-earmark-text', valor: num(f.facturas_pendientes), texto: plural(f.facturas_pendientes, 'factura pendiente', 'facturas pendientes'), sub: 'Aún sin cobrar', ir: 'facturas' });
        if (!historico && prov && parseFloat(prov.cartera_pendiente) > 0) items.push({ nivel: 1, clase: 'erp-kpi--info', icono: 'bi-truck', valor: COP(prov.cartera_pendiente), texto: 'por pagar a proveedores', sub: 'Cartera pendiente', ir: 'proveedores' });

        if (!items.length) {
            el.innerHTML = '<div class="erp-callout"><i class="bi bi-check-circle-fill"></i><div>Todo en orden<small>No hay nada vencido ni pendiente que requiera tu atención.</small></div></div>';
            return;
        }
        items.sort((a, b) => b.nivel - a.nivel);
        el.innerHTML = '<div class="erp-kpi-grid">' + items.map((it) => {
            const destino = it.ir ? `data-ir="${it.ir}"` : `data-ancla="${it.ancla}"`;
            return `<button type="button" class="erp-kpi ${it.clase}" ${destino} title="Ir a verlo">
                        <span class="erp-kpi__icon"><i class="bi ${it.icono}"></i></span>
                        <span class="erp-kpi__body">
                            <span class="erp-kpi__value d-block erp-num">${it.valor}</span>
                            <span class="erp-kpi__label d-block">${esc(it.texto)}</span>
                            <span class="erp-kpi__sub d-block">${esc(it.sub)}</span>
                        </span>
                    </button>`;
        }).join('') + '</div>';
    }

    // ── 2. Como va el mes ───────────────────────────────────────────────────

    function renderizarMes() {
        const el = d.getElementById('dashboard-mes');
        if (!el || !_metricas) return;
        const emp = _metricas.empleados || {};
        // VISOR no recibe el total de nómina (salarios): sin él el resultado del mes sería falso.
        if ((emp.total_nomina_mes ?? emp["total_nómina_mes"]) == null) { el.hidden = true; return; }
        const ingresos = parseFloat(_metricas.facturas?.ingresos_mes) || 0;
        const gastos = parseFloat(_metricas.gastos?.total_gastos_mes) || 0;
        const nomina = parseFloat(emp.total_nomina_mes ?? emp['total_nómina_mes']) || 0;
        const egresos = gastos + nomina;
        const resultado = ingresos - egresos;
        const total = ingresos + egresos;
        const pIn = total ? Math.round((ingresos / total) * 100) : 0;
        const claseResultado = resultado < 0 ? 'erp-kpi--danger' : 'erp-kpi--ok';
        const iconoResultado = resultado < 0 ? 'bi-arrow-down-right-circle' : 'bi-arrow-up-right-circle';

        const tile = (clase, icono, etiqueta, valor, sub) =>
            `<div class="erp-kpi ${clase}">
                <span class="erp-kpi__icon"><i class="bi ${icono}"></i></span>
                <div class="erp-kpi__body">
                    <div class="erp-kpi__label">${esc(etiqueta)}</div>
                    <div class="erp-kpi__value erp-num">${valor}</div>
                    <div class="erp-kpi__sub">${esc(sub)}</div>
                </div>
            </div>`;

        el.innerHTML = '<div class="erp-kpi-grid">' +
            tile('erp-kpi--ok', 'bi-cash-stack', 'Ingresos', COP(ingresos), 'Facturado este mes') +
            tile('erp-kpi--pending', 'bi-receipt', 'Gastos', COP(gastos), 'Documentos soporte vigentes') +
            tile('erp-kpi--info', 'bi-people', 'Nómina', COP(nomina), 'Pagos al equipo') +
            tile(claseResultado, iconoResultado, 'Resultado estimado', COP(resultado),
                resultado < 0 ? 'Gastas más de lo que facturas'
                    // Con ingresos y sin ningun gasto del mes el resultado sale inflado: se avisa.
                    : (ingresos > 0 && gastos === 0 ? 'Aún no hay gastos del mes registrados' : 'Lo que queda del mes')) +
            '</div>' +
            (total
                ? `<div class="erp-bar" role="img" aria-label="Ingresos ${pIn}% frente a egresos ${100 - pIn}%">
                       <div class="erp-bar__seg erp-bar__seg--in" style="width:${pIn}%"></div>
                       <div class="erp-bar__seg erp-bar__seg--out" style="width:${100 - pIn}%"></div>
                   </div>
                   <div class="erp-bar-legend">
                       <span><i class="bi bi-circle-fill text-success"></i>Ingresos ${pIn}%</span>
                       <span><i class="bi bi-circle-fill" style="color:var(--erp-pending)"></i>Gastos y nómina ${100 - pIn}%</span>
                       <span class="ms-auto">Estimado: ingresos facturados menos gastos y nómina del mes.</span>
                   </div>`
                : '<p class="small text-muted mb-0">Aún no hay movimientos este mes.</p>');
    }

    // ── 3. Areas ────────────────────────────────────────────────────────────

    function renderizarWidgetFacturas() {
        const el = d.getElementById('widget-facturas');
        if (!el) return;
        const f = _metricas?.facturas;
        if (!f) { el.outerHTML = sinDatos('facturas', 'bi-receipt', 'erp-area--ok', 'Facturación'); return; }
        el.outerHTML = areaCard('facturas', 'bi-receipt', 'erp-area--ok', 'Facturación', 'Ingresos del mes', COP(f.ingresos_mes), [
            ['Facturas de venta', num(f.total_facturas), ''],
            ['Pendientes', _metricas.periodo_historico ? 'No gestionado' : num(f.facturas_pendientes), _metricas.periodo_historico ? '' : nivelSi(f.facturas_pendientes, 'warn')],
            ['Vencidas', _metricas.periodo_historico ? 'No gestionado' : num(f.facturas_vencidas), _metricas.periodo_historico ? '' : nivelSi(f.facturas_vencidas, 'alert')],
        ]);
    }

    function renderizarWidgetClientes() {
        const el = d.getElementById('widget-clientes');
        if (!el) return;
        const c = _metricas?.clientes;
        if (!c) { el.outerHTML = sinDatos('clientes', 'bi-person-badge', '', 'Clientes'); return; }
        el.outerHTML = areaCard('clientes', 'bi-person-badge', '', 'Clientes', 'Clientes registrados', num(c.total_clientes), [
            ['Activos', num(c.clientes_activos), ''],
            ['Nuevos este mes', num(c.nuevos_mes), ''],
            ['Agentes retenedores', num(c.retenedores), ''],
        ]);
    }

    function renderizarWidgetProveedores() {
        const el = d.getElementById('widget-proveedores');
        if (!el) return;
        const prov = _metricas?.proveedores;
        if (!prov) { el.outerHTML = sinDatos('proveedores', 'bi-truck', 'erp-area--pending', 'Proveedores'); return; }
        const historico = !!_metricas.periodo_historico;
        el.outerHTML = areaCard('proveedores', 'bi-truck', 'erp-area--pending', 'Proveedores', 'Por pagar', historico ? 'No gestionado' : COP(prov.cartera_pendiente), [
            [historico ? 'Proveedores activos hoy' : 'Proveedores', num(prov.total_provedores), ''],
            [historico ? 'Facturado por ellos' : 'Gastos con ellos', COP(prov.total_gastos), ''],
        ]);
    }

    function renderizarWidgetGastos() {
        const el = d.getElementById('widget-gastos');
        if (!el) return;
        const g = _metricas?.gastos;
        if (!g) { el.outerHTML = sinDatos('gastos', 'bi-cash-stack', 'erp-area--pending', 'Gastos'); return; }
        // En un ejercicio historico (solo consulta) no hay accion posible sobre los gastos vigentes:
        // se omite el aviso "warn" de Pendientes, igual que los widgets de facturas/empleados.
        const historico = !!_metricas.periodo_historico;
        el.outerHTML = areaCard('gastos', 'bi-cash-stack', 'erp-area--pending', 'Gastos', 'Gastado este mes', COP(g.total_gastos_mes), [
            ['Promedio por gasto', COP(g.gasto_promedio), ''],
            // Mismo termino que el modulo Gastos: son los vigentes, no algo pendiente de hacer.
            ['Vigentes', num(g.gastos_pendientes), ''],
            ['Anulados', num(g.gastos_anulados), ''],
        ]);
    }

    function renderizarWidgetInventario() {
        const el = d.getElementById('widget-inventario');
        if (!el) return;
        const inv = _metricas?.inventario;
        if (!inv) { el.outerHTML = sinDatos('inventario', 'bi-box-seam', 'erp-area--ok', 'Inventario'); return; }
        el.outerHTML = areaCard('inventario', 'bi-box-seam', 'erp-area--ok', 'Inventario', 'Valor del inventario', COP(inv.valor_inventario), [
            // El total incluye productos, servicios y activos fijos: se dice para que no choque
            // con la pestaña Productos del inventario.
            ['Productos, servicios y activos', num(inv.total_productos), ''],
            ['Con stock bajo', num(inv.productos_bajo_stock), nivelSi(inv.productos_bajo_stock, 'warn')],
            ['Movimientos registrados', num(inv.movimientos_mes), ''],
        ]);
    }

    function renderizarWidgetEmpleados() {
        const el = d.getElementById('widget-empleados');
        if (!el) return;
        const emp = _metricas?.empleados;
        if (!emp) { el.outerHTML = sinDatos('empleados', 'bi-people-fill', '', 'Equipo'); return; }
        const nominaRaw = emp.total_nomina_mes ?? emp["total_nómina_mes"];
        const historico = !!_metricas.periodo_historico;
        el.outerHTML = areaCard('empleados', 'bi-people-fill', '', 'Equipo', historico ? 'Colaboradores activos hoy' : 'Colaboradores activos', num(emp.empleados_activos), [
            ['En total', num(emp.total_empleados), ''],
            ["Nómina del mes", historico ? 'No gestionado' : (nominaRaw == null ? "—" : COP(nominaRaw)), ""],
            ['Nóminas pendientes', historico ? 'No gestionado' : num(emp.nominas_pendientes), historico ? '' : nivelSi(emp.nominas_pendientes, 'warn')],
        ]);
    }

    function renderizarWidgetProyectos() {
        const el = d.getElementById('widget-proyectos');
        if (!el) return;
        const p = _metricas?.proyectos;
        if (!p) { el.outerHTML = sinDatos('proyectos', 'bi-kanban', '', 'Proyectos'); return; }
        el.outerHTML = areaCard('proyectos', 'bi-kanban', '', 'Proyectos', 'Proyectos activos', num(p.proyectos_activos), [
            ['En total', num(p.total_proyectos), ''],
            ['Tareas pendientes', num(p.tareas_pendientes), ''],
            ['Tareas vencidas', num(p.tareas_vencidas), nivelSi(p.tareas_vencidas, 'alert')],
        ]);
    }

    // Acceso directo: las tarjetas y avisos llevan al modulo (o a una seccion de esta misma pagina).
    d.addEventListener('click', (ev) => {
        const destino = ev.target.closest('#tab-dashboard [data-ir], #tab-dashboard [data-ancla]');
        if (!destino) return;
        ev.preventDefault();
        if (destino.dataset.ir) {
            irAModulo(destino.dataset.ir);
        } else {
            const seccion = d.getElementById(destino.dataset.ancla);
            if (seccion) seccion.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
    });

    // Las solicitudes por aprobar viven en otro endpoint (solo ADMIN): si responde, se suman a la lista de atencion.
    async function cargarAprobaciones() {
        // G1-02: solo ADMIN; al resto no se le pide (evita un 403 inutil).
        if ((d.body.dataset.rol || 'ADMIN') !== 'ADMIN') return;
        try {
            const api = w.Sintel?.Approvals?.API;
            if (!api || typeof api.resumen !== 'function') return;
            const r = await api.resumen();
            if (r && typeof r.pendientes !== 'undefined') renderizarAtencion(r);
        } catch (_e) {
            // 403 para quien no es ADMIN: simplemente no hay aviso de aprobaciones.
        }
    }

    // ── Header / timestamp ──────────────────────────────────────────────────

    function actualizarHeader() {
        const saludoEl = d.getElementById('dashboard-saludo');
        if (saludoEl) {
            const hora = new Date().getHours();
            const momento = hora < 12 ? 'Buenos días' : hora < 19 ? 'Buenas tardes' : 'Buenas noches';
            const nombre = (saludoEl.dataset.nombre || '').trim();
            saludoEl.textContent = nombre ? `${momento}, ${nombre}` : momento;
        }
        const empresaEl = d.getElementById('dashboard-empresa-info');
        if (empresaEl && _metricas?.empresa_nombre) {
            const nit = _metricas.empresa_nit ? ` — NIT: ${_metricas.empresa_nit}` : '';
            empresaEl.innerHTML = `<i class="bi bi-building me-1"></i>${esc(_metricas.empresa_nombre)}${esc(nit)}`;
        }
        const tsEl = d.getElementById('dashboard-timestamp');
        if (tsEl && _metricas?.fecha_actualizacion) {
            const fecha = new Date(_metricas.fecha_actualizacion);
            tsEl.innerHTML = `<i class="bi bi-clock-history me-1"></i>Actualizado: ${fecha.toLocaleString('es-CO')}`;
        }
    }

    function mostrarError(msg) {
        const el = d.getElementById('dashboard-error');
        if (el) el.innerHTML = `<div class="alert alert-warning d-flex align-items-center gap-2 mb-3">
            <i class="bi bi-exclamation-triangle-fill"></i>${msg}
            <button class="btn btn-sm btn-outline-warning ms-auto" onclick="window.Sintel.Dashboard.Main.inicializar(true)">
                <i class="bi bi-arrow-clockwise me-1"></i>Reintentar
            </button></div>`;
        // Mostrar placeholders de error en widgets vacíos
        ['dashboard-atencion','dashboard-mes'].forEach(id => { const c = d.getElementById(id); if (c) c.innerHTML = ''; });
        ['widget-facturas','widget-inventario','widget-empleados','widget-gastos','widget-proyectos','widget-clientes','widget-proveedores'].forEach(id => {
            const el = d.getElementById(id);
            if (el && el.classList.contains('dashboard-widget-placeholder')) {
                el.innerHTML = '<div class="d-flex align-items-center justify-content-center h-100 text-muted small py-4"><i class="bi bi-dash-circle me-2"></i>Sin datos</div>';
                el.style.minHeight = '80px';
            }
        });
    }

    // ── Refresh button ──────────────────────────────────────────────────────

    function setupRefreshBtn() {
        const btn = d.getElementById('btn-refresh-dashboard');
        if (!btn || btn.dataset.dashboardBound) return;
        btn.dataset.dashboardBound = 'true';
        btn.addEventListener('click', async () => {
            btn.classList.add('spinning');
            btn.disabled = true;
            // D8: antes solo volvia a pedir las metricas -- con la cache de backend en pie
            // (15 min), "Actualizar" mostraba las mismas cifras viejas. Invalidarla primero
            // fuerza el recalculo real. Solo ADMIN puede invalidar (403 para los demas roles,
            // IsAdminRole): se ignora ese error puntual y se sigue igual a antes para ellos.
            try {
                // G1-02: invalidar la cache es solo ADMIN; al resto no se le pide (evita un 403 inutil).
                if ((d.body.dataset.rol || 'ADMIN') === 'ADMIN') await w.Sintel.Dashboard.invalidarCache();
            } catch (error) {
                if (error.status !== 403) console.error(`${MOD} invalidarCache:`, error);
            }
            _inicializado = false;
            await inicializar(true);
            btn.classList.remove('spinning');
            btn.disabled = false;
        });
    }

    // ── Tab listener (Workspace v3.0) ───────────────────────────────────────

    d.addEventListener('tab-activated', (e) => {
        if (e.detail?.tabName !== 'dashboard') return;
        setupRefreshBtn();
        inicializar();
    });

    function inicializarTablaSedes() {
        const container = d.getElementById('table-kpis-sede');
        if (!container) return;

        if (_sedeTable) {
            _sedeTable.replaceData();
            return;
        }

        const columns = [
            { title: "Sede", field: "sede_nombre", width: 220, responsive: 0, formatter: function(cell) {
                const value = esc(cell.getValue());
                const uuid = cell.getRow().getData().sede_uuid;
                if (!uuid) {
                    return `<span class="text-muted fst-italic">${value}</span>`;
                }
                return `<strong>${value}</strong>`;
            }},
            { title: "Ingresos", field: "ingresos_total", formatter: function(cell) {
                return COP(cell.getValue());
            }, hozAlign: "right" },
            { title: "Gastos", field: "gastos_total", formatter: function(cell) {
                return COP(cell.getValue());
            }, hozAlign: "right" },
            { title: "Margen", field: "margen", formatter: function(cell) {
                const val = parseFloat(cell.getValue()) || 0;
                const formatted = COP(val);
                if (val > 0) return `<span class="text-success fw-bold">${formatted}</span>`;
                if (val < 0) return `<span class="text-danger fw-bold">${formatted}</span>`;
                return `<span>${formatted}</span>`;
            }, hozAlign: "right" },
            { title: "Proyectos Activos", field: "proyectos_activos", hozAlign: "center", formatter: function(cell) {
                const val = parseInt(cell.getValue()) || 0;
                return val > 0 ? `<span class="badge bg-primary">${val}</span>` : `<span class="text-muted">-</span>`;
            }},
            { title: "Valor Proyectos", field: "valor_proyectos", formatter: function(cell) {
                return COP(cell.getValue());
            }, hozAlign: "right" },
            { title: "Movimientos de inventario", field: "movimientos_inventario", hozAlign: "center", formatter: function(cell) {
                const val = parseInt(cell.getValue()) || 0;
                return val > 0 ? `<span class="badge bg-info text-dark">${val}</span>` : `<span class="text-muted">-</span>`;
            }}
        ];

        _sedeTable = w.TabulatorFactory.create('#table-kpis-sede', '/api/v1/dashboard/kpis-por-sede/', columns, {
            pagination: false,
            ajaxParams: function() {
                return _sedeFiltros;
            }
        });

        // Configurar botón de filtro
        const btnFiltrar = d.getElementById('btn-filtrar-sede');
        const inputInicio = d.getElementById('sede-filtro-inicio');
        const inputFin = d.getElementById('sede-filtro-fin');

        if (btnFiltrar && inputInicio && inputFin && !btnFiltrar.dataset.bound) {
            btnFiltrar.dataset.bound = 'true';
            btnFiltrar.addEventListener('click', () => {
                _sedeFiltros.fecha_inicio = inputInicio.value;
                _sedeFiltros.fecha_fin = inputFin.value;
                _sedeTable.replaceData(); // Recarga la tabla con los nuevos parámetros
            });
        }
    }

    // ── Export ───────────────────────────────────────────────────────────────

    w.Sintel = w.Sintel || {};
    w.Sintel.Dashboard = w.Sintel.Dashboard || {};
    w.Sintel.Dashboard.Main = { inicializar, cargarMetricas };

})(window, document);
