/**
 * cotizacion_editor.js - Editor Profesional Maestro-Detalle v2.62.0
 * Soporta: Agregar filas, Pegar desde Excel, Cálculos en tiempo real, Utilidad Global y AIU (IVA solo sobre la utilidad).
 * Namespace: window.Sintel.Cotizaciones.Editor
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Cotizaciones = w.Sintel.Cotizaciones || {};

  var MOD = '[Cotizaciones:Editor]';
  // Tarifa del IVA con AIU, la misma de apps/core/aiu.py: va solo sobre la utilidad.
  var IVA_AIU_PCT = 19;
  
  var CotizacionEditor = {
    _initialized: false,
    _uuid: null,
    _api: null,

    format: function (val) {
      // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
      if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
        return w.DOMUtils.formatCurrency(val || 0, { minimumFractionDigits: 0 });
      }
      return new Intl.NumberFormat('es-CO', {
        style: 'currency',
        currency: 'COP',
        minimumFractionDigits: 0
      }).format(val || 0);
    },

    init: function (uuid) {
      console.log(MOD + ' Iniciando editor...', uuid || 'DRAFT');
      this._uuid = uuid;
      this._api = w.Sintel.Cotizaciones.api;

      if (!this._api) {
        console.error(MOD + ' API no encontrada. Asegurese que cotizaciones.api.js carga primero.');
        return;
      }

      this.fijarIvaAiu();
      this.bindEvents();
      this.calculateTotals();
      this._initialized = true;
      // Guardar antes de que carguen los items los borraria: el servidor quita los que no llegan.
      this._itemsListos = !uuid;

      var self = this;
      var btnPdf = d.getElementById('btn-pdf-cot');
      this._guardado = null;
      if (btnPdf) {
        // El PDF sale de lo guardado: con cambios pendientes no se descarga una version vieja.
        btnPdf.onclick = function (ev) {
          if (self._guardado === null || self._guardado === self.retrato()) return;
          ev.preventDefault();
          if (w.UIManager) w.UIManager.notifyError('Hay cambios sin guardar: guarda la cotización y descarga el PDF desde la lista');
        };
      }

      if (uuid) {
        this.loadItems(uuid);
      }
    },

    /** Valores actuales del formulario, para saber si hay cambios sin guardar. */
    retrato: function () {
      var campos = d.querySelectorAll('#cot-editor-body input, #cot-editor-body select, #cot-editor-body textarea');
      return JSON.stringify(Array.prototype.map.call(campos, function (el) {
        return el.type === 'checkbox' ? el.checked : el.value;
      }));
    },

    /**
     * Muestra bajo "Que vendes" las reglas de la plantilla de gobernanza del tipo.
     */
    mostrarReglasDelTipo: async function (tipo) {
      var caja = d.getElementById('cot-reglas-tipo');
      if (!caja) return;
      caja.textContent = '';
      caja.classList.add('d-none');
      var http = w.Sintel && w.Sintel.Core && w.Sintel.Core.Http;
      if (!tipo || !http) return;
      var aiu = this.aiuActivo();
      var res = await http.request('GET', '/api/v1/cotizaciones/plantillas/aplicable/?tipo=' + encodeURIComponent(tipo) + (aiu ? '&aiu=true' : ''));
      if (!res.ok || !res.data) return;
      var p = res.data.parametros || {};
      var reglas = [];
      if (aiu && res.data.plantilla) reglas.push('plantilla «' + res.data.plantilla.nombre + '»');
      if (aiu) reglas.push('IVA ' + IVA_AIU_PCT + ' % solo sobre la utilidad', 'utilidad mayor que 0');
      if (p.requisitos && p.requisitos.cliente_registrado) reglas.push('exige cliente registrado');
      if (p.requisitos && p.requisitos.sede) reglas.push('exige sede');
      if (!aiu && p.impuestos && p.impuestos.iva_editable === false) reglas.push('IVA fijo ' + p.impuestos.iva_defecto_pct + ' %');
      if (p.impuestos && p.impuestos.aiu_maximo_pct > 0) reglas.push('AIU total máx. ' + p.impuestos.aiu_maximo_pct + ' %');
      if (p.items && p.items.utilidad_minima_pct > 0) reglas.push('utilidad por ítem ≥ ' + p.items.utilidad_minima_pct + ' %');
      if (p.items && p.items.utilidad_maxima_pct > 0) reglas.push('utilidad por ítem ≤ ' + p.items.utilidad_maxima_pct + ' %');
      if (p.envio && p.envio.exige_items) reglas.push('enviar exige ítems');
      if (p.envio && p.envio.valor_minimo > 0) reglas.push('enviar desde $' + Number(p.envio.valor_minimo).toLocaleString('es-CO'));
      if (!reglas.length) return;
      caja.textContent = 'Reglas: ' + reglas.join(' · ') + '.';
      caja.classList.remove('d-none');
    },

    aiuActivo: function () {
      var sw = d.getElementById('cot-aplicar-aiu');
      return sw ? sw.checked : false;
    },

    ivaPct: function () {
      if (this.aiuActivo()) return IVA_AIU_PCT;
      var ivaRaw = d.getElementById('cot-iva').value;
      return (ivaRaw === "") ? 19 : (parseFloat(ivaRaw) || 0);
    },

    /**
     * Con AIU el IVA queda en 19 % y no se edita (misma regla que el servidor). Al quitar el AIU
     * vuelve el valor que habia.
     */
    fijarIvaAiu: function () {
      var campo = d.getElementById('cot-iva');
      if (!campo) return;
      var aiu = this.aiuActivo();
      if (aiu) {
        if (!campo.readOnly) campo.dataset.ivaNormal = campo.value;
        campo.value = IVA_AIU_PCT.toFixed(2);
      } else if (campo.readOnly) {
        campo.value = campo.dataset.ivaNormal || IVA_AIU_PCT.toFixed(2);
      }
      campo.readOnly = aiu;
      campo.classList.toggle('cot-readonly', aiu);
    },

    /**
     * Modalidad AIU: oculta el IVA automatico por seccion y cambia el resumen al desglose A/I/U
     * con el IVA solo sobre la utilidad.
     */
    aplicarModalidad: function (aiu) {
      d.querySelectorAll('#cot-editor-body .cot-col-aiu').forEach(function (el) {
        el.classList.toggle('d-none', !aiu);
      });
      d.querySelectorAll('#cot-editor-body .cot-solo-normal').forEach(function (el) {
        el.classList.toggle('d-none', aiu);
      });
      d.querySelectorAll('#cot-editor-body .cot-solo-aiu').forEach(function (el) {
        el.classList.toggle('d-none', !aiu);
      });
    },

    clearAllItems: function () {
      d.querySelectorAll('.item-row').forEach(function (row) {
        row.remove();
      });
      console.log(MOD + ' Items limpios del DOM');
    },

    loadItems: function (uuid) {
      var self = this;
      var headers = this._api.getHeaders();

      this.clearAllItems();

      fetch(this._api.itemsUrl + '?cotizacion_id=' + uuid + '&page_size=200', { headers: headers })
        .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
        .then(function (data) {
          if (data.next) return Promise.reject(new Error('hay mas items de los que caben en una carga'));
          var items = data.results || data;
          items.forEach(function (item) {
            self.addRow(item.tipo_item, {
              id: item.id,
              descripcion: item.descripcion || '',
              marca: item.marca || '',
              referencia: item.referencia || '',
              cantidad: item.cantidad || 1,
              unidad: item.unidad || 'UND',
              costo: parseFloat(item.costo_unitario) || 0,
              utilidad: parseFloat(item.porcentaje_utilidad) || 0,
            });
          });
          self._itemsListos = true;
          self.mostrarUtilidadComun();
          self.calculateTotals();
          self._guardado = self.retrato();
        })
        .catch(function (err) {
          console.warn(MOD + ' No se pudieron cargar los items:', err);
          if (w.UIManager) w.UIManager.notifyError('No se pudieron cargar los ítems. Cierra y vuelve a abrir la cotización antes de guardar.');
        });
    },

    bindEvents: function () {
      var self = this;
      var container = d.getElementById('cot-tabla-items');
      if (!container) return;

      // Guard: `this._initialized` no sirve como guard real (este objeto se
      // redeclara entero cada vez que el script vuelve a cargar, asi que el
      // flag siempre nace en false) — se ancla al contenedor, que sí persiste
      // dentro de la misma inserción del fragmento (FE-A1).
      if (container.dataset.editorInitialized) return;
      container.dataset.editorInitialized = 'true';

      // Delegación de eventos para la tabla
      container.addEventListener('input', function (e) {
        if (e.target.classList.contains('item-calc')) {
          var row = e.target.closest('tr');
          self.calculateRow(row);
          if (e.target.classList.contains('item-utilidad')) self.mostrarUtilidadComun();
        }
      });

      // Botones de agregar item
      d.querySelectorAll('.btn-add-item').forEach(function (btn) {
        btn.addEventListener('click', function () {
          self.addRow(this.dataset.tipo);
        });
      });

      // Botón Guardar
      var btnGuardar = d.getElementById('btn-guardar-cot');
      if (btnGuardar) {
        btnGuardar.addEventListener('click', function () {
          self.save();
        });
      }

      // Switch Aplicar AIU
      var swAiu = d.getElementById('cot-aplicar-aiu');
      if (swAiu) {
        swAiu.addEventListener('change', function () {
          var fields = d.getElementById('cot-aiu-fields');
          fields.classList.toggle('d-none', !this.checked);
          self.fijarIvaAiu();
          // La modalidad AIU tiene su propia plantilla: se muestran sus reglas.
          var selTipoAiu = d.getElementById('cot-tipo');
          self.mostrarReglasDelTipo(selTipoAiu ? selTipoAiu.value : 'MIXTO');
          self.recalculateAllRows();
        });
      }

      // Manejo de pegado (Paste) en descripciones
      container.addEventListener('paste', function (e) {
        if (e.target.classList.contains('item-descripcion')) {
          self.handlePaste(e);
        }
      });

      // Cambio de configuración o cliente (DOM Shield)
      var selCliente = d.getElementById('cot-cliente-select');
      if (selCliente) {
        selCliente.addEventListener('change', function () {
          d.getElementById('cot-cliente-id').value = this.value;
        });
      }
      // Reglas de la plantilla de gobernanza del tipo (el servidor las valida al guardar)
      var selTipo = d.getElementById('cot-tipo');
      if (selTipo) {
        selTipo.addEventListener('change', function () { self.mostrarReglasDelTipo(this.value); });
        self.mostrarReglasDelTipo(selTipo.value);
      }
      var selConfig = d.getElementById('cot-config-select');
      if (selConfig) {
        selConfig.addEventListener('change', function () {
          d.getElementById('cot-config-id').value = this.value;
        });
      }

      // Otros campos de cabecera que disparan recalculo global
      ['cot-iva', 'cot-utilidad-global', 'cot-aiu-admin', 'cot-aiu-imprevistos', 'cot-aiu-utilidad'].forEach(function(id){
          var el = d.getElementById(id);
          if(el) {
              el.addEventListener('input', function() { 
                  // La utilidad global solo se copia a los items cuando la persona la escribe aqui
                  if (id === 'cot-utilidad-global') {
                      self.aplicarUtilidadGlobal();
                  } else if (id === 'cot-iva') {
                      self.recalculateAllRows();
                  } else {
                      self.calculateTotals(); 
                  }
              });

              // Validar que si queda vacío, asuma el valor base garantizado
              if (id === 'cot-iva') {
                el.addEventListener('blur', function() {
                  if (this.value === "") {
                    this.value = "19.00";
                    self.recalculateAllRows();
                  }
                });
              }
              // Dejarla vacia no cambia ningun item: solo vuelve a mostrar lo que tienen
              if (id === 'cot-utilidad-global') {
                el.addEventListener('blur', function() {
                  if (this.value === "") self.mostrarUtilidadComun();
                });
              }
          }
      });

      // Evento Tiempos del Proyecto
      var inputDias = d.getElementById('cot-dias-totales');
      if (inputDias) {
        inputDias.addEventListener('input', function () {
          self.calculateSchedule();
        });
      }

      this.recalculateAllRows();
      this.calculateSchedule();
    },

    recalculateAllRows: function() {
        var self = this;
        d.querySelectorAll('.item-row').forEach(function(row) {
            self.calculateRow(row);
        });
        this.calculateTotals();
    },

    /** Accion manual: la utilidad escrita arriba pasa a todos los items. */
    aplicarUtilidadGlobal: function () {
      var valor = d.getElementById('cot-utilidad-global').value;
      if (valor === '' || !(parseFloat(valor) >= 0)) return;
      d.querySelectorAll('.item-row .item-utilidad').forEach(function (el) {
        el.value = valor;
      });
      this.recalculateAllRows();
    },

    /** El campo de arriba muestra la utilidad comun de los items, o «Por ítem» si difieren. */
    mostrarUtilidadComun: function () {
      var campo = d.getElementById('cot-utilidad-global');
      var valores = Array.prototype.map.call(d.querySelectorAll('.item-row .item-utilidad'), function (el) {
        return el.value;
      });
      if (!campo || !valores.length) return;
      var iguales = valores.every(function (v) { return v !== '' && parseFloat(v) === parseFloat(valores[0]); });
      campo.value = iguales ? valores[0] : '';
    },

    addRow: function (tipo, data) {
      data = data || {};
      var tbody = d.getElementById('seccion-' + tipo);
      var subtotalRow = d.getElementById('subtotal-row-' + tipo);
      if (!tbody || !subtotalRow) return;

      var row = d.createElement('tr');
      row.className = 'item-row';
      row.dataset.tipo = tipo;
      if (data.id) row.dataset.id = data.id;
      
      var index = tbody.querySelectorAll('.item-row').length + 1;
      var secNum = tbody.querySelector('.seccion-header').dataset.secnum;

      // Solo marcado fijo: lo que escribio una persona entra despues por `.value`, nunca como HTML.
      row.innerHTML = `
        <td class="text-center fw-semibold text-muted">${secNum}.${index}</td>
        <td><textarea class="form-control form-control-sm border-0 bg-transparent item-descripcion" rows="1"></textarea></td>
        <td><input type="text" class="form-control form-control-sm border-0 bg-transparent item-marca"></td>
        <td><input type="text" class="form-control form-control-sm border-0 bg-transparent item-referencia"></td>
        <td><input type="number" class="form-control form-control-sm border-0 bg-transparent text-center item-calc item-cantidad" min="0"></td>
        <td><input type="text" class="form-control form-control-sm border-0 bg-transparent text-center item-unidad"></td>
        <td><input type="number" class="form-control form-control-sm border-0 bg-transparent text-end item-calc item-costo"></td>
        <td><input type="number" class="form-control form-control-sm border-0 bg-transparent text-end item-calc item-utilidad" min="0" step="0.01" aria-label="Utilidad % del ítem"></td>
        <td class="text-end fw-semibold px-2 item-v-unitario" style="font-size:0.75rem; color:#666;">$ 0</td>
        <td class="text-end fw-bold px-2 item-valor-total">$ 0</td>
        <td class="text-center">
          <button type="button" class="btn btn-link btn-sm p-0 text-danger btn-remove-row"><i class="bi bi-x-circle"></i></button>
        </td>
      `;

      var valores = {
        descripcion: data.descripcion || '',
        marca: data.marca || '',
        referencia: data.referencia || '',
        cantidad: data.cantidad || 1,
        unidad: data.unidad || 'UND',
        costo: data.costo || 0,
        // La guardada del item; una fila nueva toma la escrita arriba (vacia si los items difieren)
        utilidad: data.utilidad !== undefined ? data.utilidad : d.getElementById('cot-utilidad-global').value
      };
      Object.keys(valores).forEach(function (campo) {
        row.querySelector('.item-' + campo).value = valores[campo];
      });

      tbody.insertBefore(row, subtotalRow);
      
      row.querySelector('.btn-remove-row').addEventListener('click', function () {
        row.remove();
        CotizacionEditor.mostrarUtilidadComun();
        CotizacionEditor.calculateTotals();
      });

      this.calculateRow(row);
    },

    calculateRow: function (row) {
      var self = this;
      var utils = w.Sintel.Cotizaciones.utils;
      var cantInput = row.querySelector('.item-cantidad');
      var cant = utils ? utils.parseFloatSafe(cantInput.value) : (parseFloat(cantInput.value) || 0);
      
      // No permitir negativos
      if (cant < 0) {
        cant = 0;
        cantInput.value = 0;
      }
      var costoBase = utils ? utils.parseFloatSafe(row.querySelector('.item-costo').value) : (parseFloat(row.querySelector('.item-costo').value) || 0);
      
      var utilidadItem = parseFloat(row.querySelector('.item-utilidad').value) || 0;
      var ivaGlobal = this.ivaPct();

      // NUEVA FÓRMULA SOLICITADA (Transparente para el cliente):
      // 1. Aplicar utilidad: Valor Unitario (Costo Ajustado) = Costo Base * (1 + %Utilidad)
      var precioVenta = costoBase * (1 + (utilidadItem / 100));
      
      // 2. Subtotal por línea = Valor Unitario * Cantidad
      var subtotalLinea = precioVenta * cant;

      // Actualizar UI de la fila
      // Los valores de la fila van sin IVA, con o sin AIU.
      row.querySelector('.item-v-unitario').innerText = self.format(precioVenta);
      row.querySelector('.item-valor-total').innerText = self.format(subtotalLinea);

      row.dataset.vUnitario = precioVenta;
      row.dataset.valorTotal = subtotalLinea;
      row.dataset.iva = ivaGlobal;

      this.calculateTotals();
    },

    calculateTotals: function () {
      var self = this;
      var subtotales = { PRODUCTO: 0, MATERIAL: 0, SERVICIO: 0 };
      
      d.querySelectorAll('.item-row').forEach(function (row) {
        var tipo = row.dataset.tipo;
        subtotales[tipo] += parseFloat(row.dataset.valorTotal || 0);
      });

      var subtotalGlobal = 0;
      Object.keys(subtotales).forEach(function (tipo) {
        var elSub = d.getElementById('subtotal-' + tipo);
        if (elSub) elSub.innerText = self.format(subtotales[tipo]);
        subtotalGlobal += subtotales[tipo];
      });

      // Misma regla que el servidor (services/totales.py::calcular_resumen) y el PDF:
      // - normal: IVA = neto x IVA %; total = neto + IVA.
      // - AIU: los items sin IVA; base = neto; A/I/U = base x %; IVA solo sobre la utilidad;
      //   total = base + A + I + U + IVA.
      var ivaPct = this.ivaPct();
      var aiuActivo = this.aiuActivo();
      var tasa = ivaPct / 100;
      var totalNetoGeneral = 0;
      var valorRubro = {};

      ['PRODUCTO', 'MATERIAL', 'SERVICIO'].forEach(function (tipo) {
        var netoSeccion = subtotales[tipo];
        var conIva = netoSeccion * (1 + tasa);
        var elSub = d.getElementById('subtotal-' + tipo);
        var elIva = d.getElementById('iva-' + tipo);
        var elTot = d.getElementById('total-' + tipo);
        if (elSub) elSub.innerText = self.format(netoSeccion);
        if (elIva) elIva.innerText = self.format(netoSeccion * tasa);
        if (elTot) elTot.innerText = self.format(conIva);
        totalNetoGeneral += netoSeccion;
        valorRubro[tipo] = netoSeccion;
      });

      var admin = 0, imprevistos = 0, utilidad = 0, iva, totalFinal;
      if (aiuActivo) {
        admin = totalNetoGeneral * ((parseFloat(d.getElementById('cot-aiu-admin').value) || 0) / 100);
        imprevistos = totalNetoGeneral * ((parseFloat(d.getElementById('cot-aiu-imprevistos').value) || 0) / 100);
        utilidad = totalNetoGeneral * ((parseFloat(d.getElementById('cot-aiu-utilidad').value) || 0) / 100);
        iva = utilidad * tasa;
        totalFinal = totalNetoGeneral + admin + imprevistos + utilidad + iva;
      } else {
        iva = totalNetoGeneral * tasa;
        totalFinal = totalNetoGeneral + iva;
      }

      // Participación por rubro, sobre el neto
      ['PRODUCTO', 'MATERIAL', 'SERVICIO'].forEach(function (tipo) {
        var val = valorRubro[tipo] || 0;
        var pct = totalNetoGeneral > 0 ? (val / totalNetoGeneral) * 100 : 0;
        var elVal = d.getElementById('indicador-valor-' + tipo);
        var elPct = d.getElementById('indicador-pct-' + tipo);
        if (elVal) elVal.innerText = self.format(val);
        if (elPct) elPct.innerText = pct.toFixed(1) + '%';
      });

      var poner = function (id, valor) {
        var el = d.getElementById(id);
        if (el) el.innerText = self.format(valor);
      };
      poner('summary-subtotal-neto', totalNetoGeneral);
      poner('summary-base-aiu', totalNetoGeneral);
      poner('summary-aiu-admin', admin);
      poner('summary-aiu-imprevistos', imprevistos);
      poner('summary-aiu-utilidad', utilidad);
      poner('summary-iva-consolidado', iva);
      poner('summary-total-general', totalFinal);
      var etqIva = d.getElementById('summary-iva-etiqueta');
      if (etqIva) etqIva.textContent = aiuActivo ? 'IVA ' + ivaPct + ' % sobre la utilidad' : 'IVA';

      this.aplicarModalidad(aiuActivo);
    },

    calculateSchedule: function () {
      var input = d.getElementById('cot-dias-totales');
      if (!input) return;

      var total = parseInt(input.value) || 1;
      if (total < 1) total = 1;

      // Distribución heurística: 40% Infra, 30% Instal, 20% Config, 10% Pruebas
      var infra = Math.max(1, Math.round(total * 0.4));
      var instal = Math.max(1, Math.round(total * 0.3));
      var config = Math.max(1, Math.round(total * 0.2));
      var pruebas = Math.max(1, total - (infra + instal + config));

      if (pruebas < 1) pruebas = 1; // Garantizar al menos 1 día

      var elInfra = d.getElementById('tiempo-infra');
      var elInstal = d.getElementById('tiempo-instal');
      var elConfig = d.getElementById('tiempo-config');
      var elPruebas = d.getElementById('tiempo-pruebas');

      if (elInfra) { elInfra.innerText = infra + (infra === 1 ? ' Día' : ' Días'); elInfra.dataset.valor = infra; }
      if (elInstal) { elInstal.innerText = instal + (instal === 1 ? ' Día' : ' Días'); elInstal.dataset.valor = instal; }
      if (elConfig) { elConfig.innerText = config + (config === 1 ? ' Día' : ' Días'); elConfig.dataset.valor = config; }
      if (elPruebas) { elPruebas.innerText = pruebas + (pruebas === 1 ? ' Día' : ' Días'); elPruebas.dataset.valor = pruebas; }
    },

    format: function (val) {
      return w.Sintel.Cotizaciones.utils ? w.Sintel.Cotizaciones.utils.fmtMoney(val) : '$ ' + val.toLocaleString();
    },

    handlePaste: function (e) {
      var self = this;
      var clipboardData = e.clipboardData || w.clipboardData;
      var pastedData = clipboardData.getData('Text');
      
      if (pastedData.includes('\n') || pastedData.includes('\t')) {
        e.preventDefault();
        var rows = pastedData.split(/\r\n|\r|\n/);
        var firstRow = true;
        var tbody = e.target.closest('tbody');
        if (!tbody) return;
        var tipo = tbody.id.replace('seccion-', '');

        rows.forEach(function (line) {
          if (!line.trim()) return;
          var cols = line.split('\t');
          var utils = w.Sintel.Cotizaciones.utils;
          var data = {
            descripcion: cols[0] || '',
            marca: cols[1] || '',
            referencia: cols[2] || '',
            cantidad: utils ? utils.parseFloatSafe(cols[3]) : (parseFloat(cols[3]) || 1),
            unidad: cols[4] || 'UND',
            costo: utils ? utils.parseFloatSafe(cols[5]) : (parseFloat(cols[5]) || 0)
          };

          if (firstRow) {
            var currentRow = e.target.closest('tr');
            if (currentRow && !currentRow.querySelector('.item-descripcion').value.trim()) {
                currentRow.querySelector('.item-descripcion').value = data.descripcion;
                currentRow.querySelector('.item-marca').value = data.marca;
                currentRow.querySelector('.item-referencia').value = data.referencia;
                currentRow.querySelector('.item-cantidad').value = data.cantidad;
                currentRow.querySelector('.item-unidad').value = data.unidad;
                currentRow.querySelector('.item-costo').value = data.costo;
                self.calculateRow(currentRow);
                firstRow = false;
                return;
            }
            firstRow = false;
          }
          self.addRow(tipo, data);
        });
      }
    },

    save: function () {
      var self = this;
      var spinner = d.getElementById('cot-editor-spinner');
      if (spinner) spinner.classList.remove('d-none');

      var utils = w.Sintel.Cotizaciones.utils;
      var payload = {
        cliente: d.getElementById('cot-cliente-id')?.value || null,
        tercero_nombre: (d.getElementById('cot-tercero-nombre')?.value || '').trim(),
        tercero_documento: (d.getElementById('cot-tercero-documento')?.value || '').trim(),
        tercero_email: (d.getElementById('cot-tercero-email')?.value || '').trim(),
        tercero_telefono: (d.getElementById('cot-tercero-telefono')?.value || '').trim(),
        configuracion: d.getElementById('cot-config-id')?.value || '',
        fecha_emision: d.getElementById('cot-fecha-emision')?.value || undefined,
        iva_porcentaje: self.ivaPct(),
        // Modalidad explicita: sin AIU los % se envian en 0 (no quedan cobrandose ocultos).
        aplica_aiu: self.aiuActivo(),
        porcentaje_aiu_admin: self.aiuActivo() ? parseFloat(d.getElementById('cot-aiu-admin')?.value || 0) : 0,
        porcentaje_aiu_imprevistos: self.aiuActivo() ? parseFloat(d.getElementById('cot-aiu-imprevistos')?.value || 0) : 0,
        porcentaje_aiu_utilidad: self.aiuActivo() ? parseFloat(d.getElementById('cot-aiu-utilidad')?.value || 0) : 0,
        tipo_cotizacion: d.getElementById('cot-tipo')?.value || 'MIXTO',
        dias_totales: parseInt(d.getElementById('cot-dias-totales')?.value || 1),
        dias_infraestructura: parseInt(d.getElementById('tiempo-infra')?.dataset.valor || 0),
        dias_instalacion: parseInt(d.getElementById('tiempo-instal')?.dataset.valor || 0),
        dias_configuracion: parseInt(d.getElementById('tiempo-config')?.dataset.valor || 0),
        dias_pruebas: parseInt(d.getElementById('tiempo-pruebas')?.dataset.valor || 0),
        items: []
      };

      if (payload.aplica_aiu && !(payload.porcentaje_aiu_utilidad > 0)) {
          if (w.UIManager) w.UIManager.notifyError('Con AIU escribe la utilidad (U %): el IVA se liquida solo sobre ella');
          if (spinner) spinner.classList.add('d-none');
          d.getElementById('cot-aiu-utilidad')?.focus();
          return;
      }

      if ((!payload.cliente && !payload.tercero_nombre) || !payload.configuracion) {
          if (w.UIManager) w.UIManager.notifyError('Elige un cliente (o escribe el tercero) y la plantilla');
          if (spinner) spinner.classList.add('d-none');
          return;
      }

      // «Valida hasta» solo se envia si la persona lo cambio; si no, el servidor lo calcula.
      var vence = d.getElementById('cot-fecha-vencimiento');
      if (vence && vence.value && vence.value !== vence.defaultValue) payload.fecha_vencimiento = vence.value;

      var sinUtilidad = Array.prototype.find.call(d.querySelectorAll('.item-row .item-utilidad'), function (el) {
        return !(parseFloat(el.value) >= 0);
      });
      if (!this._itemsListos || sinUtilidad) {
          if (w.UIManager) w.UIManager.notifyError(sinUtilidad
            ? 'Escribe la utilidad % de cada ítem (puede ser 0)'
            : 'Los ítems de la cotización no han cargado: no se guardó');
          if (spinner) spinner.classList.add('d-none');
          sinUtilidad?.focus();
          return;
      }

      // Filas sin descripcion: las totalmente vacias (sin costo) se descartan; si tienen costo, se pide la descripcion.
      var filaSinDescripcion = null;
      var filasValidas = Array.prototype.filter.call(d.querySelectorAll('.item-row'), function (row) {
        if (row.querySelector('.item-descripcion').value.trim()) return true;
        var costo = utils ? utils.parseFloatSafe(row.querySelector('.item-costo').value) : parseFloat(row.querySelector('.item-costo').value);
        if (costo > 0 && !filaSinDescripcion) filaSinDescripcion = row;
        return false;
      });
      if (filaSinDescripcion) {
          if (w.UIManager) w.UIManager.notifyError('Escribe la descripción del ítem que tiene costo');
          if (spinner) spinner.classList.add('d-none');
          filaSinDescripcion.querySelector('.item-descripcion').focus();
          return;
      }
      if (!filasValidas.length) {
          if (w.UIManager) w.UIManager.notifyError('Agrega al menos un ítem con descripción');
          if (spinner) spinner.classList.add('d-none');
          return;
      }

      filasValidas.forEach(function (row, idx) {
        var itemData = {
          tipo_item: row.dataset.tipo,
          descripcion: row.querySelector('.item-descripcion').value,
          marca: row.querySelector('.item-marca').value,
          referencia: row.querySelector('.item-referencia').value,
          cantidad: utils ? utils.parseFloatSafe(row.querySelector('.item-cantidad').value) : parseFloat(row.querySelector('.item-cantidad').value),
          unidad: row.querySelector('.item-unidad').value,
          costo_unitario: utils ? utils.parseFloatSafe(row.querySelector('.item-costo').value) : parseFloat(row.querySelector('.item-costo').value),
          porcentaje_utilidad: parseFloat(row.querySelector('.item-utilidad').value),
          orden: idx + 1
        };
        if (row.dataset.id) {
          itemData.id = parseInt(row.dataset.id);
        }
        payload.items.push(itemData);
      });

      var url = this._uuid ? this._api.updateUrl(this._uuid) : this._api.createUrl;
      var method = this._uuid ? 'PATCH' : 'POST';

      var btnGuardar = d.getElementById('btn-guardar-cot');
      if (btnGuardar) btnGuardar.disabled = true;

      fetch(url, {
        method: method,
        headers: this._api.getHeaders(),
        body: JSON.stringify(payload)
      })
      .then(function (r) {
        // Bug real (auditoria de modernizacion, 2026-08-27): antes se
        // lanzaba el body JSON crudo del error (ej. {"cliente": ["..."]})
        // en vez de la forma {ok,status,data} que UIManager.handleError
        // espera (documentada en cotizaciones.api.js) -- el usuario siempre
        // veia "Error desconocido" sin importar el error real de validacion.
        if (!r.ok) return r.json().catch(function () { return {}; }).then(function (e) {
          throw { ok: false, status: r.status, data: e };
        });
        return r.json();
      })
      .then(function (data) {
        // Las filas vacias descartadas salen de la pantalla; el resto se sincroniza 1:1 con la respuesta.
        d.querySelectorAll('.item-row').forEach(function (row) {
          if (!row.querySelector('.item-descripcion').value.trim()) row.remove();
        });
        if (data.items) self.syncIds(data.items);

        var msg = 'Cotización guardada exitosamente';
        if (method === 'POST') msg += ' • PDF generado';
        else msg += ' • PDF actualizado';

        if (w.UIManager) w.UIManager.showSuccess(msg);

        if (w.Sintel.Cotizaciones.table) w.Sintel.Cotizaciones.table.refresh();

        if (data.uuid) {
           self._uuid = data.uuid;
           // Activar botón PDF dinámicamente
           var btnPdf = d.getElementById('btn-pdf-cot');
           if (btnPdf) {
             btnPdf.href = `/api/v1/cotizaciones/${data.uuid}/exportar-pdf/`;
             btnPdf.classList.remove('d-none');
           }
           var enOffcanvas = btnGuardar && btnGuardar.closest('#offcanvas-container, .offcanvas');
           setTimeout(function () {
             if (enOffcanvas && w.UIManager && typeof w.UIManager.handleOffcanvas === 'function') {
               // Cierra el editor: asi "Nueva cotización" nunca reutiliza uno ya guardado.
               w.UIManager.handleOffcanvas('#offcanvas-container', 'hide');
             } else {
               // Redirigir al workspace en lugar de exponer la URL del editor interno
               window.location.href = '/workspace/#cotizaciones';
             }
           }, 800);
        }
      })
      .catch(function (err) {
        if (w.UIManager) w.UIManager.handleError(err);
        else console.error(err);
      })
      .finally(function () {
        if (spinner) spinner.classList.add('d-none');
        if (btnGuardar) btnGuardar.disabled = false;
      });
    },

    /**
     * Sincroniza los IDs de la base de datos con las filas del DOM
     * Evita duplicados al guardar múltiples veces
     */
    syncIds: function (items) {
      var rows = d.querySelectorAll('.item-row');
      // Sincronizar por orden de aparición (match 1:1 con payload)
      rows.forEach(function (row, idx) {
        if (items[idx] && items[idx].id) {
          row.dataset.id = items[idx].id;
        }
      });
      console.log(MOD + ' IDs sincronizados con el backend');
    }
  };

  w.Sintel.Cotizaciones.Editor = CotizacionEditor;

})(window, document);
