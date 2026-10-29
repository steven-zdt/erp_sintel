// @ts-nocheck — Vanilla JS con namespace global window.Sintel (no TypeScript)
/**
 * Plantillas de reglas normativas (pestaña "Reglas y plantillas").
 *
 * Lista las plantillas de liquidacion/nomina y arma el formulario de edicion a partir del esquema
 * que publica la API (`GET plantillas-liquidacion/esquema/`): asi un parametro nuevo del backend
 * aparece en pantalla sin tocar este archivo. ADMIN edita; OPERADOR solo consulta.
 * Todo el DOM se construye con textContent (nunca innerHTML con datos del servidor).
 *
 * Namespace: window.Sintel.Empleados.Plantillas  { init, reload, poblarSelect }
 */
(function (w, d) {
    'use strict';

    w.Sintel = w.Sintel || {};
    w.Sintel.Empleados = w.Sintel.Empleados || {};

    const BASE = '/api/v1/empleados/plantillas-liquidacion/';
    const http = () => w.Sintel.Core.Http;
    const rol = () => d.querySelector('[data-rol]')?.dataset.rol || '';
    const esAdmin = () => rol() === 'ADMIN';

    let plantillas = [];
    let esquema = null;        // { esquema: [...], defecto: {...} }
    let editando = null;       // plantilla abierta en el offcanvas (null = nueva)
    let confirmando = null;    // boton de eliminar en espera de segundo clic

    function el(tag, clase, texto) {
        const e = d.createElement(tag);
        if (clase) e.className = clase;
        if (texto != null) e.textContent = texto;
        return e;
    }

    function mensajeError(res, porDefecto) {
        const data = res.data || {};
        if (data.detail) return String(data.detail);
        const partes = [];
        const recorrer = (obj, prefijo) => {
            Object.entries(obj).forEach(([k, v]) => {
                if (v && typeof v === 'object' && !Array.isArray(v)) recorrer(v, k);
                else partes.push((prefijo && !k.includes('.') ? prefijo + ' · ' : '') + k + ': ' + [].concat(v).join(' '));
            });
        };
        if (typeof data === 'object') recorrer(data, '');
        return partes.filter((p) => !p.startsWith('detail_code')).join(' | ') || porDefecto;
    }

    async function cargarEsquema() {
        if (esquema) return esquema;
        const res = await http().request('GET', BASE + 'esquema/');
        if (!res.ok) throw new Error(mensajeError(res, 'No se pudo cargar el esquema de reglas.'));
        esquema = res.data;
        return esquema;
    }

    async function cargarLista() {
        const res = await http().request('GET', BASE);
        if (!res.ok) throw new Error(mensajeError(res, 'No se pudieron cargar las plantillas.'));
        plantillas = Array.isArray(res.data) ? res.data : (res.data.results || []);
        return plantillas;
    }

    function fecha(iso) {
        if (!iso) return '—';
        const f = new Date(iso + 'T00:00:00');
        return isNaN(f.getTime()) ? iso : f.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
    }

    // ── Lista ────────────────────────────────────────────────────────────────
    function boton(icono, titulo, clase, accion, uuid) {
        const b = el('button', 'btn btn-sm ' + clase);
        b.type = 'button';
        b.title = titulo;
        b.setAttribute('aria-label', titulo);
        b.dataset.accion = accion;
        b.dataset.uuid = uuid;
        b.appendChild(el('i', 'bi ' + icono));
        return b;
    }

    function pintarLista() {
        const cont = d.getElementById('plantillas-lista');
        if (!cont) return;
        cont.textContent = '';
        if (!plantillas.length) {
            cont.appendChild(el('div', 'text-muted small py-4 text-center', 'Aún no hay plantillas.'));
            return;
        }
        const tabla = el('table', 'table table-sm table-hover align-middle');
        const cab = tabla.createTHead().insertRow();
        ['Plantilla', 'Aplica a', 'Estado', 'Vigente desde', 'Usos', ''].forEach((t) => cab.appendChild(el('th', t === 'Usos' ? 'text-end' : '', t)));
        const cuerpo = tabla.createTBody();
        plantillas.forEach((p) => {
            const tr = cuerpo.insertRow();
            const nombre = tr.insertCell();
            nombre.appendChild(el('div', 'fw-semibold', p.nombre + ' · v' + p.version));
            if (p.descripcion) nombre.appendChild(el('div', 'text-muted small', p.descripcion));
            tr.insertCell().textContent = p.ambito_display;
            const estado = tr.insertCell();
            estado.appendChild(el('span', 'badge ' + (p.activa ? 'text-bg-success' : 'text-bg-secondary'), p.activa ? 'Vigente' : 'Histórica / borrador'));
            tr.insertCell().textContent = p.activa ? fecha(p.vigente_desde) : '—';
            const usos = tr.insertCell();
            usos.className = 'text-end font-monospace';
            usos.textContent = p.liquidaciones_count || 0;
            const acc = tr.insertCell();
            acc.className = 'text-end text-nowrap';
            acc.appendChild(boton(esAdmin() ? 'bi-pencil' : 'bi-eye', esAdmin() ? 'Editar' : 'Ver reglas', 'btn-outline-primary', 'abrir', p.uuid));
            if (esAdmin()) {
                acc.append(' ');
                acc.appendChild(boton('bi-files', 'Duplicar como versión nueva', 'btn-outline-secondary', 'duplicar', p.uuid));
                if (!p.activa) {
                    acc.append(' ');
                    acc.appendChild(boton('bi-check2-circle', 'Dejar como vigente', 'btn-outline-success', 'activar', p.uuid));
                    acc.append(' ');
                    acc.appendChild(boton('bi-trash', 'Eliminar', 'btn-outline-danger', 'eliminar', p.uuid));
                }
            }
        });
        cont.appendChild(tabla);
    }

    async function reload() {
        try {
            await cargarLista();
            pintarLista();
        } catch (err) {
            const cont = d.getElementById('plantillas-lista');
            if (cont) { cont.textContent = ''; cont.appendChild(el('div', 'alert alert-danger small', err.message)); }
        }
    }

    // ── Formulario (offcanvas) ───────────────────────────────────────────────
    function campoInput(seccion, campo, valor, soloLectura) {
        const id = 'plantilla-' + seccion + '-' + campo.clave;
        const col = el('div', 'col-sm-6');
        if (campo.tipo === 'bool') {
            const sw = el('div', 'form-check form-switch pt-4');
            const inp = el('input', 'form-check-input');
            inp.type = 'checkbox'; inp.id = id; inp.checked = !!valor; inp.disabled = soloLectura;
            inp.dataset.seccion = seccion; inp.dataset.clave = campo.clave; inp.dataset.tipo = 'bool';
            const lab = el('label', 'form-check-label', campo.etiqueta);
            lab.htmlFor = id;
            sw.append(inp, lab);
            col.appendChild(sw);
        } else {
            const lab = el('label', 'form-label small mb-1', campo.etiqueta);
            lab.htmlFor = id;
            const grupo = el('div', 'input-group input-group-sm');
            const inp = el('input', 'form-control');
            inp.type = 'number'; inp.id = id; inp.inputMode = 'decimal'; inp.step = 'any';
            inp.value = valor == null ? '' : valor; inp.disabled = soloLectura;
            if (campo.min != null) inp.min = campo.min;
            if (campo.max != null) inp.max = campo.max;
            inp.dataset.seccion = seccion; inp.dataset.clave = campo.clave; inp.dataset.tipo = campo.tipo;
            const unidad = { pct: '%', pesos: '$', dias: 'días', factor: '×' }[campo.tipo];
            grupo.appendChild(inp);
            if (unidad) grupo.appendChild(el('span', 'input-group-text', unidad));
            col.append(lab, grupo);
        }
        if (campo.ayuda) col.appendChild(el('div', 'form-text', campo.ayuda));
        return col;
    }

    function armarFormulario(plantilla) {
        const form = d.getElementById('plantilla-form');
        const soloLectura = !esAdmin();
        const valores = plantilla ? plantilla.parametros : esquema.defecto;
        form.textContent = '';

        const datos = el('div', 'row g-3 mb-3');
        const colNombre = el('div', 'col-sm-7');
        const labNombre = el('label', 'form-label small mb-1', 'Nombre');
        labNombre.htmlFor = 'plantilla-nombre';
        const inpNombre = el('input', 'form-control form-control-sm');
        inpNombre.id = 'plantilla-nombre'; inpNombre.maxLength = 120; inpNombre.disabled = soloLectura;
        inpNombre.value = plantilla ? plantilla.nombre : '';
        colNombre.append(labNombre, inpNombre);

        const colAmbito = el('div', 'col-sm-5');
        const labAmbito = el('label', 'form-label small mb-1', 'Aplica a');
        labAmbito.htmlFor = 'plantilla-ambito';
        const selAmbito = el('select', 'form-select form-select-sm');
        selAmbito.id = 'plantilla-ambito';
        [['GENERAL', 'General (todos los contratos)'], ['INDEF', 'Término indefinido'], ['FIJO', 'Término fijo'], ['OBRA', 'Obra o labor'], ['PRESTACION', 'Prestación de servicios']].forEach(([v, t]) => {
            const o = el('option', '', t); o.value = v; selAmbito.appendChild(o);
        });
        selAmbito.value = plantilla ? plantilla.ambito : 'GENERAL';
        selAmbito.disabled = soloLectura || !!(plantilla && plantilla.activa);
        colAmbito.append(labAmbito, selAmbito);

        const colDesc = el('div', 'col-12');
        const labDesc = el('label', 'form-label small mb-1', 'Descripción / motivo del cambio');
        labDesc.htmlFor = 'plantilla-descripcion';
        const txtDesc = el('textarea', 'form-control form-control-sm');
        txtDesc.id = 'plantilla-descripcion'; txtDesc.rows = 2; txtDesc.disabled = soloLectura;
        txtDesc.value = plantilla ? (plantilla.descripcion || '') : '';
        colDesc.append(labDesc, txtDesc);
        datos.append(colNombre, colAmbito, colDesc);
        form.appendChild(datos);

        esquema.esquema.forEach((sec, i) => {
            const det = el('details', 'border rounded mb-2');
            if (i < 2) det.open = true;
            const sum = el('summary', 'px-3 py-2 fw-semibold small', sec.titulo);
            det.appendChild(sum);
            const fila = el('div', 'row g-3 px-3 pb-3 pt-1');
            sec.campos.forEach((campo) => {
                fila.appendChild(campoInput(sec.seccion, campo, (valores[sec.seccion] || {})[campo.clave], soloLectura));
            });
            det.appendChild(fila);
            form.appendChild(det);
        });
        d.getElementById('plantilla-guardar').classList.toggle('d-none', soloLectura);
    }

    function leerParametros() {
        const out = {};
        d.querySelectorAll('#plantilla-form [data-seccion]').forEach((inp) => {
            const sec = inp.dataset.seccion;
            out[sec] = out[sec] || {};
            if (inp.dataset.tipo === 'bool') out[sec][inp.dataset.clave] = inp.checked;
            else if (inp.value !== '') out[sec][inp.dataset.clave] = Number(inp.value);
        });
        return out;
    }

    function alerta(texto) {
        const a = d.getElementById('plantilla-alerta');
        a.textContent = texto || '';
        a.classList.toggle('d-none', !texto);
    }

    async function abrir(uuid) {
        try {
            await cargarEsquema();
        } catch (err) { w.UIManager?.notifyError(err.message); return; }
        editando = uuid ? plantillas.find((p) => p.uuid === uuid) : null;
        armarFormulario(editando);
        alerta('');
        const titulo = d.getElementById('plantilla-offcanvas-titulo');
        titulo.textContent = editando
            ? (esAdmin() ? 'Editar ' : 'Reglas de ') + editando.nombre + ' · v' + editando.version + (editando.activa ? ' (vigente)' : '')
            : 'Nueva plantilla';
        const oc = d.getElementById('plantilla-offcanvas');
        if (oc.parentNode !== d.body) d.body.appendChild(oc);  // fuera de la pestaña para que no quede oculto
        bootstrap.Offcanvas.getOrCreateInstance(oc).show();
    }

    async function guardar() {
        const btn = d.getElementById('plantilla-guardar');
        const cuerpo = {
            nombre: d.getElementById('plantilla-nombre').value.trim(),
            ambito: d.getElementById('plantilla-ambito').value,
            descripcion: d.getElementById('plantilla-descripcion').value,
            parametros: leerParametros(),
        };
        if (!cuerpo.nombre) { alerta('El nombre es obligatorio.'); return; }
        if (editando && editando.activa) delete cuerpo.ambito;
        btn.disabled = true;
        try {
            const res = editando
                ? await http().request('PATCH', BASE + editando.uuid + '/', cuerpo)
                : await http().request('POST', BASE, cuerpo);
            if (!res.ok) { alerta(mensajeError(res, 'No se pudo guardar la plantilla.')); return; }
            w.UIManager?.notifySuccess('Plantilla guardada');
            bootstrap.Offcanvas.getOrCreateInstance(d.getElementById('plantilla-offcanvas')).hide();
            await reload();
        } finally {
            btn.disabled = false;
        }
    }

    async function accion(tipo, uuid, boton) {
        if (tipo === 'abrir') return abrir(uuid);
        if (tipo === 'eliminar') {
            if (confirmando !== boton) {  // primer clic: pide confirmar
                confirmando = boton;
                boton.classList.replace('btn-outline-danger', 'btn-danger');
                boton.title = 'Clic otra vez para eliminar';
                setTimeout(() => {
                    if (confirmando === boton) {
                        confirmando = null;
                        boton.classList.replace('btn-danger', 'btn-outline-danger');
                        boton.title = 'Eliminar';
                    }
                }, 4000);
                return;
            }
            confirmando = null;
        }
        const llamada = {
            duplicar: () => http().request('POST', BASE + uuid + '/duplicar/', {}),
            activar: () => http().request('POST', BASE + uuid + '/activar/', {}),
            eliminar: () => http().request('DELETE', BASE + uuid + '/'),
        }[tipo];
        if (!llamada) return;
        const res = await llamada();
        if (!res.ok) { w.UIManager?.notifyError(mensajeError(res, 'No se pudo completar la acción.')); return; }
        w.UIManager?.notifySuccess({ duplicar: 'Versión nueva creada', activar: 'Plantilla vigente', eliminar: 'Plantilla eliminada' }[tipo]);
        await reload();
    }

    // ── Selector reutilizable (liquidaciones individuales y por lote) ────────
    async function poblarSelect(select, { soloVigentes = false } = {}) {
        if (!select) return;
        try {
            await cargarLista();
        } catch (err) { return; }
        const actual = select.value;
        while (select.options.length > 1) select.remove(1);  // la 1.ª es "Automática"
        plantillas.filter((p) => !soloVigentes || p.activa).forEach((p) => {
            const o = el('option', '', p.nombre + ' v' + p.version + ' · ' + p.ambito_display + (p.activa ? ' (vigente)' : ''));
            o.value = p.uuid;
            select.appendChild(o);
        });
        select.value = actual;
    }

    function bind() {
        const lista = d.getElementById('plantillas-lista');
        if (!lista || lista.dataset.bound) return;
        lista.dataset.bound = '1';
        lista.addEventListener('click', (ev) => {
            const b = ev.target.closest('button[data-accion]');
            if (b) accion(b.dataset.accion, b.dataset.uuid, b);
        });
        d.getElementById('plantilla-nueva')?.addEventListener('click', () => abrir(null));
        d.getElementById('plantilla-guardar').addEventListener('click', guardar);
    }

    async function init() {
        bind();
        await reload();
    }

    // La vigente de un ambito (tipo de contrato) segun la ultima lista cargada.
    const vigente = (ambito) => plantillas.find((p) => p.activa && p.ambito === ambito) || null;

    w.Sintel.Empleados.Plantillas = { init, reload, poblarSelect, vigente };
})(window, document);
