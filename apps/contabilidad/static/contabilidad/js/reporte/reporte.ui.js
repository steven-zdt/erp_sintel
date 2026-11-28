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

        init: function() {
            if (!document.getElementById('ui-contabilidad-reporte')) return;

            this.initDefaultDates();
            document.getElementById('btn-generar-reportes')?.addEventListener('click', () => this.cargarReportes());
            document.getElementById('btn-exportar-balance')?.addEventListener('click', () => {
                this.gridBalance?.download('csv', 'balance_de_prueba.csv', { delimiter: ';', bom: true });
            });
            // Se consulta al abrir la pestana, no en cada carga del escritorio.
            const abrir = () => {
                if (!this.cargado) this.cargarReportes();
                else if (this.tablaLista) this.gridBalance.redraw(true); // antes de construirse no se puede
            };
            document.getElementById('contabilidad-reportes-tab')?.addEventListener('shown.bs.tab', abrir);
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
                const [balance, resultados] = await Promise.all([
                    window.Sintel.Contabilidad.ReporteAPI.getBalancePrueba(inicio, fin),
                    window.Sintel.Contabilidad.ReporteAPI.getEstadoResultados(inicio, fin),
                ]);
                await this.gridBalance.setData(balance);
                this.renderVerificacion(balance);
                this.renderEstadoResultados(resultados);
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
