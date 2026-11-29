/**
 * reporte.ui.js - Orquestador de la UI de reportes financieros v1.0
 * ⚠️ v3.5: Manejo de Tabulator y componentes visuales.
 */
(function() {
    window.Sintel = window.Sintel || {};
    window.Sintel.Contabilidad = window.Sintel.Contabilidad || {};

    // Datos del servidor: se escapan antes de insertarlos como HTML (contenido y atributos).
    function escapeHtml(valor) {
      return String(valor == null ? '' : valor)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    // UIManager fallback con métodos seguros
    const _defaultUI = {
        showLoading: () => {
            const existing = document.getElementById('_loading_overlay');
            if (!existing) {
                const overlay = document.createElement('div');
                overlay.id = '_loading_overlay';
                overlay.className = 'position-fixed top-0 start-0 w-100 h-100 bg-dark bg-opacity-50 d-flex align-items-center justify-content-center';
                overlay.style.zIndex = '9999';
                overlay.innerHTML = '<div class="spinner-border text-light" role="status"><span class="visually-hidden">Cargando...</span></div>';
                document.body.appendChild(overlay);
            }
        },
        hideLoading: () => {
            const overlay = document.getElementById('_loading_overlay');
            if (overlay) overlay.remove();
        },
        notifySuccess: (message) => {
            const toastId = '_toast_' + Date.now();
            const toast = document.createElement('div');
            toast.id = toastId;
            toast.className = 'position-fixed bottom-0 end-0 m-3 alert alert-success alert-dismissible fade show';
            toast.style.zIndex = '9998';
            toast.appendChild(document.createTextNode(message == null ? '' : String(message)));
            toast.insertAdjacentHTML('beforeend', '<button type="button" class="btn-close" data-bs-dismiss="alert"></button>');
            document.body.appendChild(toast);
            setTimeout(() => { const el = document.getElementById(toastId); if (el) el.remove(); }, 4000);
        },
        notifyError: (message) => {
            const toastId = '_toast_' + Date.now();
            const toast = document.createElement('div');
            toast.id = toastId;
            toast.className = 'position-fixed bottom-0 end-0 m-3 alert alert-danger alert-dismissible fade show';
            toast.style.zIndex = '9998';
            toast.appendChild(document.createTextNode(message == null ? '' : String(message)));
            toast.insertAdjacentHTML('beforeend', '<button type="button" class="btn-close" data-bs-dismiss="alert"></button>');
            document.body.appendChild(toast);
            setTimeout(() => { const el = document.getElementById(toastId); if (el) el.remove(); }, 4000);
        }
    };

    // Crear UIManager con métodos seguros
    if (!window.UIManager) {
        window.UIManager = _defaultUI;
    } else {
        // Si ya existe, sobrescribir métodos que falten o estén rotos
        Object.keys(_defaultUI).forEach(method => {
            try {
                if (typeof window.UIManager[method] !== 'function') {
                    window.UIManager[method] = _defaultUI[method];
                }
            } catch (e) {
                window.UIManager[method] = _defaultUI[method];
            }
        });
    }
    
    // Importes exactos: se suman en centavos para que la verificacion no dependa del redondeo de los flotantes.
    const centavos = (v) => Math.round(Number(v || 0) * 100);
    const importe = (v) => new Intl.NumberFormat('es-CO', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
        .format(Number(v || 0));
    const DEUDORAS = ['1', '5', '6', '7']; // clases cuyo saldo es debito

    window.Sintel.Contabilidad.ReporteUI = {
        gridBalance: null,
        tablaLista: false,
        cargado: false,
        conciliaciones: null,

        init: function() {
            if (!document.getElementById('ui-contabilidad-reporte')) return;

            this.initDefaultDates();
            document.getElementById('btn-generar-reportes')?.addEventListener('click', () => this.cargarReportes());
            document.getElementById('btn-exportar-balance')?.addEventListener('click', () => {
                this.gridBalance?.download('csv', 'balance_de_prueba.csv', { delimiter: ';', bom: true });
            });
            document.getElementById('btn-exportar-conciliaciones')?.addEventListener('click', () => {
                this.exportarConciliaciones();
            });
            // Se consulta al abrir la pestana, no en cada carga del escritorio.
            const abrir = () => {
                if (!this.cargado) this.cargarReportes();
                else if (this.tablaLista) this.gridBalance.redraw(true); // antes de construirse no se puede
            };
            document.getElementById('contabilidad-reportes-tab')?.addEventListener('shown.bs.tab', abrir);
            document.getElementById('container-conciliaciones')?.addEventListener('click', (ev) => {
                const boton = ev.target.closest('[data-ver-asiento]');
                if (boton) this.verAsiento(boton.dataset.verAsiento);
            });
        },

        // El detalle del asiento se carga en un contenedor propio (el de la pestana Asientos esta oculto aqui) y
        // solo puede haber uno en la pagina: se vacia el otro antes, y este al cerrarlo.
        verAsiento: async function(uuid) {
            const contenedor = document.getElementById('offcanvas-container-reporte-asiento');
            if (!contenedor || !window.htmx) return;
            const otro = document.getElementById('offcanvas-container-asiento');
            if (otro) otro.innerHTML = '';
            await window.htmx.ajax('GET',
                `/api/v1/contabilidad/asientos-contables/${encodeURIComponent(uuid)}/render-offcanvas/detalle/`,
                { target: '#offcanvas-container-reporte-asiento', swap: 'innerHTML' });
            const panel = contenedor.querySelector('#offcanvas-asiento-detalle');
            if (!panel) {
                window.UIManager.notifyError('No se pudo abrir el asiento.');
                return;
            }
            panel.addEventListener('hidden.bs.offcanvas', () => { contenedor.innerHTML = ''; }, { once: true });
            window.Sintel.Core.mostrarOffcanvasSeguro(panel);
        },

        initDefaultDates: function() {
            const hoy = new Date();
            const iso = (f) => [f.getFullYear(), String(f.getMonth() + 1).padStart(2, '0'),
                String(f.getDate()).padStart(2, '0')].join('-');
            document.getElementById('reporte-fecha-inicio').value = iso(new Date(hoy.getFullYear(), 0, 1));
            document.getElementById('reporte-fecha-fin').value = iso(hoy);
        },

        initGridBalance: function() {
            if (this.gridBalance || !document.getElementById('grid-balance-prueba')) return Promise.resolve();
            const dinero = (titulo, campo, conTotal) => ({
                title: titulo, field: campo, hozAlign: 'right', headerHozAlign: 'right', minWidth: 140,
                sorter: 'number', formatter: (celda) => importe(celda.getValue()),
                ...(conTotal ? {
                    bottomCalc: (valores) => valores.reduce((s, v) => s + centavos(v), 0) / 100,
                    bottomCalcFormatter: (celda) => importe(celda.getValue()),
                } : {}),
            });
            this.gridBalance = new Tabulator('#grid-balance-prueba', {
                data: [],
                layout: 'fitDataStretch',
                maxHeight: '60vh',
                placeholder: 'No hay movimientos ni saldos hasta esa fecha',
                columns: [
                    { title: 'Cuenta', field: 'codigo', minWidth: 100, headerFilter: 'input' },
                    { title: 'Nombre de la cuenta', field: 'nombre', minWidth: 220, headerFilter: 'input',
                      formatter: 'plaintext' },
                    dinero('Saldo anterior', 'saldo_anterior', false),
                    dinero('Débitos', 'debito', true),
                    dinero('Créditos', 'credito', true),
                    dinero('Nuevo saldo', 'nuevo_saldo', false),
                ],
            });
            return new Promise((listo) => this.gridBalance.on('tableBuilt', () => {
                this.tablaLista = true;
                listo();
            }));
        },

        cargarReportes: async function() {
            const inicio = document.getElementById('reporte-fecha-inicio').value;
            const fin = document.getElementById('reporte-fecha-fin').value;
            if (!inicio || !fin || inicio > fin) {
                window.UIManager.notifyError('Elige un rango de fechas válido.');
                return;
            }
            const boton = document.getElementById('btn-generar-reportes');
            boton.disabled = true;
            this.cargado = true;
            try {
                await this.initGridBalance();
                const [balance, resultados, conciliaciones] = await Promise.all([
                    window.Sintel.Contabilidad.ReporteAPI.getBalancePrueba(inicio, fin),
                    window.Sintel.Contabilidad.ReporteAPI.getEstadoResultados(inicio, fin),
                    window.Sintel.Contabilidad.ReporteAPI.getConciliaciones(fin),
                ]);
                await this.gridBalance.setData(balance);
                this.renderVerificacion(balance);
                this.renderEstadoResultados(resultados);
                this.renderConciliaciones(conciliaciones);
            } catch (error) {
                this.cargado = false;
                console.error('Error en ReporteUI:', error);
                window.UIManager.notifyError('No se pudieron generar los reportes. Intenta de nuevo.');
            } finally {
                boton.disabled = false;
            }
        },

        renderVerificacion: function(filas) {
            const caja = document.getElementById('reporte-verificacion');
            if (!caja) return;
            const suma = (f) => filas.reduce((s, fila) => s + f(fila), 0);
            const signo = (fila) => (DEUDORAS.includes(fila.codigo.charAt(0)) ? 1 : -1);
            const movimientos = suma((f) => centavos(f.debito) - centavos(f.credito));
            const anterior = suma((f) => signo(f) * centavos(f.saldo_anterior));
            const nuevo = suma((f) => signo(f) * centavos(f.nuevo_saldo));
            const cuadra = movimientos === 0 && anterior === 0 && nuevo === 0;
            caja.className = 'badge ' + (cuadra ? 'text-bg-success' : 'text-bg-danger');
            caja.textContent = cuadra
                ? `Cuadra · ${filas.length} cuentas`
                : `No cuadra: movimientos ${importe(movimientos / 100)}, saldo anterior ${importe(anterior / 100)}, `
                    + `nuevo saldo ${importe(nuevo / 100)}`;
        },

        renderConciliaciones: function(data) {
            const contenedor = document.getElementById('container-conciliaciones');
            if (!contenedor || !data?.partidas) return;
            this.conciliaciones = data;
            const celda = (v) => `<td class="text-end text-nowrap">${v === null ? '—' : escapeHtml(importe(v))}</td>`;
            const sello = (p) => {
                if (p.cuadra === null) return '<span class="badge text-bg-secondary">Sin comparar</span>';
                return p.cuadra ? '<span class="badge text-bg-success">Cuadra</span>'
                    : '<span class="badge text-bg-warning">Revisar</span>';
            };
            const tabla = (cabecera, cuerpo) => '<div class="table-responsive">'
                + '<table class="table table-sm table-hover align-middle mb-0"><thead><tr>' + cabecera
                + '</tr></thead><tbody>' + cuerpo + '</tbody></table></div>';
            const columnas = '<th class="text-end">Libro</th><th class="text-end">Módulo</th>'
                + '<th class="text-end">Diferencia</th>';
            const resumen = tabla('<th>Concepto</th>' + columnas + '<th>Estado</th>', data.partidas.map((p) =>
                `<tr><td>${escapeHtml(p.nombre)}<div class="small text-muted">Cuentas ${escapeHtml(p.cuentas)}</div></td>`
                + celda(p.libro) + celda(p.modulo) + celda(p.diferencia) + `<td>${sello(p)}</td></tr>`).join(''));
            const verAsiento = (uuid) => (uuid ? '<button type="button" class="btn btn-link btn-sm p-0" '
                + `data-ver-asiento="${escapeHtml(uuid)}">Ver asiento</button>` : '');
            const lado = (fecha, texto, uuid) => `<td><div class="text-nowrap">${escapeHtml(fecha)}</div>`
                + `<div class="small text-muted">${escapeHtml(texto)}</div>${verAsiento(uuid)}</td>`;
            const sugeridas = (p) => {
                if (!p.sugerencias?.length) return '';
                const filas = p.sugerencias.map((s) => '<tr>'
                    + lado(`${s.fecha_libro} ${s.asiento}`, s.descripcion_libro, s.asiento_uuid)
                    + lado(s.fecha_extracto, s.descripcion_extracto) + celda(s.libro) + celda(s.extracto)
                    + `<td class="text-end">${Number(s.dias)}</td>`
                    + `<td class="text-end">${s.alternativas ? Number(s.alternativas) : 'Ninguna'}</td></tr>`).join('');
                return '<details class="border-top px-3 py-2" data-sugerencias><summary class="fw-semibold small">'
                    + `${escapeHtml(p.nombre)} · ${p.sugerencias.length} pareja(s) sugerida(s) para revisar</summary>`
                    + '<p class="small text-muted my-2">No están conciliadas y siguen contadas en las partidas. Tienen el '
                    + 'mismo valor (hasta $1) y fechas cercanas; confirma cada una contra su soporte.</p>'
                    + tabla('<th>En el libro</th><th>En el extracto</th><th class="text-end">Libro</th>'
                        + '<th class="text-end">Extracto</th><th class="text-end">Días</th>'
                        + '<th class="text-end">Otras opciones</th>', filas)
                    + '</details>';
            };
            const detalle = data.partidas.filter((p) => p.nota || p.detalle.length).map((p) => {
                const filas = p.detalle.map((d) => `<tr><td class="text-nowrap">${escapeHtml(d.referencia || '—')}`
                    + `${d.asiento_uuid ? `<div>${verAsiento(d.asiento_uuid)}</div>` : ''}</td>`
                    + `<td>${escapeHtml(d.nombre)}</td>` + celda(d.libro) + celda(d.modulo) + celda(d.diferencia)
                    + '</tr>').join('');
                const bancos = p.clave === 'bancos';
                const unidad = p.cuadra === null ? 'cuenta(s)' : (bancos ? 'partida(s)' : 'diferencia(s)');
                const titulo = escapeHtml(p.nombre)
                    + (p.detalle.length ? ` · ${p.detalle.length} ${unidad}` : '');
                const encabezado = bancos
                    ? '<th>Fecha y asiento</th><th>Partida</th>' + columnas.replace('Módulo', 'Extracto')
                    : '<th>Documento o cuenta</th><th>Nombre</th>' + columnas;
                return `<details class="border-top px-3 py-2"><summary class="fw-semibold small">${titulo}</summary>`
                    + (p.nota ? `<p class="small text-muted my-2">${escapeHtml(p.nota)}</p>` : '')
                    + (filas ? tabla(encabezado, filas) : '')
                    + '</details>' + sugeridas(p);
            }).join('');
            contenedor.innerHTML = resumen + detalle;
        },

        exportarConciliaciones: function() {
            const data = this.conciliaciones;
            if (!data) {
                window.UIManager.notifyError('Genera los reportes antes de exportar.');
                return;
            }
            // Un texto que empieza por =, +, - o @ se abriria como formula en la hoja de calculo.
            const texto = (v) => {
                const s = String(v ?? '');
                return `"${(/^[=+\-@]/.test(s) ? "'" + s : s).replace(/"/g, '""')}"`;
            };
            const numero = (v) => (v === null ? '' : String(v));
            const lineas = [['Concepto', 'Documento o cuenta', 'Nombre', 'Libro', 'Módulo', 'Diferencia'].join(';')];
            data.partidas.forEach((p) => {
                lineas.push([texto(p.nombre), texto(p.cuentas), texto('Total'), numero(p.libro), numero(p.modulo),
                    numero(p.diferencia)].join(';'));
                p.detalle.forEach((d) => lineas.push([texto(p.nombre), texto(d.referencia), texto(d.nombre),
                    numero(d.libro), numero(d.modulo), numero(d.diferencia)].join(';')));
            });
            const parejas = data.partidas.flatMap((p) => p.sugerencias || []);
            if (parejas.length) {
                lineas.push('', ['Parejas sugeridas (no conciliadas)', 'Asiento', 'Fecha libro', 'Descripción libro',
                    'Libro', 'Fecha extracto', 'Descripción extracto', 'Extracto', 'Días', 'Otras opciones'].join(';'));
                parejas.forEach((s) => lineas.push(['', texto(s.asiento), texto(s.fecha_libro),
                    texto(s.descripcion_libro), numero(s.libro), texto(s.fecha_extracto),
                    texto(s.descripcion_extracto), numero(s.extracto), s.dias, s.alternativas].join(';')));
            }
            const enlace = document.createElement('a');
            enlace.href = URL.createObjectURL(new Blob(['\ufeff' + lineas.join('\r\n')], { type: 'text/csv' }));
            enlace.download = `conciliaciones_${data.corte}.csv`;
            enlace.click();
            setTimeout(() => URL.revokeObjectURL(enlace.href), 1000);
        },

        renderEstadoResultados: function(data) {
            const contenedor = document.getElementById('container-estado-resultados');
            if (!contenedor || !data?.totales) return;
            const celda = (v) => `<td class="text-end text-nowrap">${escapeHtml(importe(v))}</td>`;
            const renglon = (etiqueta, valor, clase) =>
                `<tr class="${clase}"><td colspan="2">${escapeHtml(etiqueta)}</td>${celda(valor)}</tr>`;
            const grupo = (titulo, filas, total) =>
                `<tr class="table-light fw-bold"><td colspan="3">${escapeHtml(titulo)}</td></tr>`
                + (filas || []).map((f) => `<tr><td class="text-nowrap">${escapeHtml(f.codigo)}</td>`
                    + `<td>${escapeHtml(f.nombre)}</td>${celda(f.valor)}</tr>`).join('')
                + renglon(`Total ${titulo.toLowerCase()}`, total, 'fw-semibold');
            const t = data.totales;
            contenedor.innerHTML = '<div class="card border-0 shadow-sm"><div class="card-body p-0">'
                + '<div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0">'
                + '<thead><tr><th>Cuenta</th><th>Descripción</th><th class="text-end">Valor</th></tr></thead><tbody>'
                + grupo('Ingresos', data.ingresos, t.ingresos)
                + grupo('Costos', data.costos, t.costos)
                + renglon('Utilidad bruta', t.utilidad_bruta, 'table-secondary fw-bold')
                + grupo('Gastos', data.gastos, t.gastos)
                + renglon('Utilidad (pérdida) neta', t.utilidad_neta, 'table-primary fw-bold')
                + '</tbody></table></div></div></div>';
        }
    };

    // Auto-init
    document.addEventListener('DOMContentLoaded', () => {
        window.Sintel.Contabilidad.ReporteUI.init();
    });
})();
