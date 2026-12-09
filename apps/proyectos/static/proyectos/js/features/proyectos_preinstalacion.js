/**
 * proyectos_preinstalacion.js -- Fase 2: visita tecnica y planeacion de preinstalacion (lote 1).
 *
 * Tablero de 4 bloques (el 2 «Diseno» llega en otro lote): visita tecnica con fotos, recursos
 * verificados y diferencias frente a la cotizacion, ejecucion y seguridad (checklist existente) y
 * validacion/acta. Solo pinta y transporta: las reglas (obligatorios, diferencias, gate, acta) viven
 * en el backend; todo texto del servidor se pinta con textContent (nunca innerHTML).
 */
(function (w, d) {
    'use strict';

    const MOD = '[ProyectosPreinstalacion]';
    const API = '/api/v1/proyectos';
    const $ = (id) => d.getElementById(id);
    const http = (m, u, datos) => w.Sintel.Core.Http.request(m, u, datos);

    let proyecto = null;
    let res = null;
    let listos = false;

    const TIPO = { EQUIPO: 'Equipo', MATERIAL: 'Material', HERRAMIENTA: 'Herramienta' };
    const DISP = { POR_CONFIRMAR: 'Por confirmar', EN_STOCK: 'En stock', POR_COMPRAR: 'Por comprar', ALQUILAR: 'Alquilar' };
    const CAMPOS_VISITA = [
        ['fecha_visita', 'Fecha de la visita', 'date'],
        ['tecnico_nombre', 'Técnico que visitó', 'text'],
        ['asistentes', 'Asistentes', 'area'],
        ['hallazgos', 'Hallazgos', 'area'],
        ['cond_energia', 'Energía eléctrica', 'area'],
        ['cond_conectividad', 'Conectividad / red', 'area'],
        ['cond_obra_civil', 'Obra civil / canalización', 'area'],
        ['cond_acceso', 'Accesos y altura', 'area'],
    ];

    function el(tag, cls, texto) {
        const n = d.createElement(tag);
        if (cls) n.className = cls;
        if (texto !== undefined && texto !== null) n.textContent = texto;
        return n;
    }

    function boton(texto, cls, accion, extra) {
        const b = el('button', `btn btn-sm ${cls}`, texto);
        b.type = 'button';
        b.dataset.pre = accion;
        Object.assign(b.dataset, extra || {});
        return b;
    }

    function mensaje(texto, error) {
        const m = $('pry-pre-msg');
        if (!m) return;
        m.textContent = texto || '';
        m.className = `small mb-2 ${error ? 'text-danger' : 'text-success'}`;
    }

    function textoError(r) {
        const data = (r && r.data) || {};
        const e = data.errors || data;
        if (typeof e === 'string') return e;
        const partes = [];
        if (e.detail) partes.push(typeof e.detail === 'string' ? e.detail : JSON.stringify(e.detail));
        (e.bloqueos || e.bloqueos_preinstalacion || []).forEach((b) => partes.push(b));
        Object.keys(e).filter((k) => !['detail', 'error', 'bloqueos', 'bloqueos_preinstalacion', 'detail_code'].includes(k)).forEach((k) => {
            const v = e[k];
            partes.push(`${k}: ${Array.isArray(v) ? v.join(' ') : v}`);
        });
        return partes.join(' ') || 'No se pudo completar la acción.';
    }

    async function llamar(metodo, ruta, cuerpo, okMsg) {
        const r = await http(metodo, `${API}/${proyecto.uuid}/${ruta}`, cuerpo);
        if (!r.ok) {
            mensaje(textoError(r), true);
            return null;
        }
        res = r.data;
        mensaje(okMsg || '', false);
        pintar();
        return res;
    }

    // ------------------------------------------------------------------ pintado
    function pintarBloqueos() {
        const wrap = $('pry-pre-bloqueos-wrap');
        const ul = $('pry-pre-bloqueos');
        ul.replaceChildren();
        (res.bloqueos || []).forEach((b) => ul.appendChild(el('li', '', b)));
        wrap.hidden = !(res.bloqueos || []).length;
    }

    function campoVisita(v, [campo, etiqueta, tipo], editable) {
        const g = el('div', tipo === 'area' ? 'col-12' : 'col-md-6');
        const id = `pry-pre-v-${campo}`;
        const lab = el('label', 'form-label small mb-0', etiqueta);
        lab.htmlFor = id;
        const inp = tipo === 'area' ? el('textarea', 'form-control form-control-sm') : el('input', 'form-control form-control-sm');
        if (tipo === 'area') inp.rows = 2;
        else inp.type = tipo;
        inp.id = id;
        inp.dataset.campo = campo;
        inp.value = v[campo] || '';
        inp.disabled = !editable;
        g.append(lab, inp);
        return g;
    }

    function pintarVisitas() {
        const hechas = $('pry-pre-visitas-hechas');
        const activa = $('pry-pre-visita-activa');
        hechas.replaceChildren();
        activa.replaceChildren();
        const visitas = res.visitas || [];
        visitas.filter((v) => v.estado === 'REALIZADA').forEach((v) => {
            const c = el('div', 'border rounded p-2 mb-2 small');
            c.appendChild(el('div', 'fw-semibold', `Visita realizada el ${v.fecha_visita} — ${v.tecnico_nombre}`));
            c.appendChild(el('div', 'text-muted', v.hallazgos));
            if (v.adjuntos.length) {
                const ul = el('ul', 'mb-0 ps-3');
                v.adjuntos.forEach((a) => {
                    const li = el('li');
                    const link = el('a', '', a.nombre || 'adjunto');
                    link.href = `${API}/${proyecto.uuid}/visitas/${v.uuid}/adjuntos/${a.uuid}/`;
                    link.target = '_blank';
                    link.rel = 'noopener';
                    li.append(link, d.createTextNode(`${a.zona ? ` · ${a.zona}` : ''}${a.descripcion ? ` · ${a.descripcion}` : ''}`));
                    ul.appendChild(li);
                });
                c.appendChild(ul);
            }
            hechas.appendChild(c);
        });
        const borrador = visitas.find((v) => v.estado === 'BORRADOR');
        if (!borrador) {
            activa.appendChild(el('div', 'small text-muted mb-2', visitas.length ? 'Puede registrar otra visita si hace falta.' : 'Aún no hay una visita técnica registrada.'));
            if (res.editable) activa.appendChild(boton('Registrar visita técnica', 'btn-primary', 'visita-nueva'));
            return;
        }
        const editable = res.editable;
        activa.appendChild(el('h6', 'text-primary mb-2', 'Visita técnica en borrador'));
        const fila = el('div', 'row g-2');
        CAMPOS_VISITA.forEach((c) => fila.appendChild(campoVisita(borrador, c, editable)));
        activa.appendChild(fila);
        // Adjuntos
        const adj = el('div', 'mt-3');
        adj.appendChild(el('div', 'small fw-semibold', 'Registro fotográfico y planos'));
        const ul = el('ul', 'small ps-3 mb-2');
        borrador.adjuntos.forEach((a) => {
            const li = el('li');
            const link = el('a', '', a.nombre || 'adjunto');
            link.href = `${API}/${proyecto.uuid}/visitas/${borrador.uuid}/adjuntos/${a.uuid}/`;
            link.target = '_blank';
            link.rel = 'noopener';
            li.append(link, d.createTextNode(`${a.zona ? ` · ${a.zona}` : ''}${a.descripcion ? ` · ${a.descripcion}` : ''} `));
            if (editable) li.appendChild(boton('Quitar', 'btn-link text-danger p-0', 'adjunto-quitar', { visita: borrador.uuid, adjunto: a.uuid }));
            ul.appendChild(li);
        });
        if (!borrador.adjuntos.length) ul.appendChild(el('li', 'text-muted', 'Sin adjuntos todavía.'));
        adj.appendChild(ul);
        if (editable) {
            const f = el('div', 'row g-2 align-items-end');
            f.innerHTML = '';
            const mk = (cls, id, etiqueta, tipo) => {
                const g = el('div', cls);
                const l = el('label', 'form-label small mb-0', etiqueta);
                l.htmlFor = id;
                const i = el('input', 'form-control form-control-sm');
                i.type = tipo;
                i.id = id;
                if (tipo === 'file') i.accept = '.jpg,.jpeg,.png,.pdf';
                g.append(l, i);
                return g;
            };
            f.append(mk('col-md-4', 'pry-pre-a-archivo', 'Foto o plano (JPG, PNG, PDF)', 'file'), mk('col-md-3', 'pry-pre-a-zona', 'Zona', 'text'), mk('col-md-3', 'pry-pre-a-desc', 'Descripción', 'text'));
            const bc = el('div', 'col-md-2');
            bc.appendChild(boton('Adjuntar', 'btn-outline-primary w-100', 'adjunto-agregar', { visita: borrador.uuid }));
            f.appendChild(bc);
            adj.appendChild(f);
        }
        activa.appendChild(adj);
        if (borrador.faltantes.length) {
            activa.appendChild(el('div', 'small text-muted mt-2', `Para marcarla como realizada falta: ${borrador.faltantes.join(', ')}.`));
        }
        if (editable) {
            const b = el('div', 'd-flex gap-2 mt-3');
            b.append(
                boton('Guardar visita', 'btn-outline-secondary', 'visita-guardar', { visita: borrador.uuid }),
                boton('Marcar como realizada', 'btn-success', 'visita-realizar', { visita: borrador.uuid }),
            );
            activa.appendChild(b);
        }
    }

    function pintarRecursos() {
        const tb = $('pry-pre-recursos-tbody');
        tb.replaceChildren();
        (res.recursos || []).forEach((r) => {
            const tr = el('tr');
            tr.append(
                el('td', '', TIPO[r.tipo] || r.tipo),
                el('td', '', r.descripcion),
                el('td', 'text-end', `${r.cantidad} ${r.unidad || ''}`.trim()),
                el('td', '', DISP[r.disponibilidad] || r.disponibilidad),
            );
            const o = el('td', 'small');
            if (r.requisicion_numero) o.textContent = `Sol. compra ${r.requisicion_numero}`;
            else if (r.cotizacion_item_uuid && res.cotizacion) {
                o.textContent = `Cotización ${res.cotizacion.numero} (cotizado: ${r.cotizado || '—'})`;
            } else o.textContent = '—';
            tr.appendChild(o);
            const a = el('td', 'text-end');
            if (res.editable) a.appendChild(boton('Quitar', 'btn-link text-danger p-0', 'recurso-quitar', { recurso: r.uuid }));
            tr.appendChild(a);
            tb.appendChild(tr);
        });
        if (!(res.recursos || []).length) {
            const tr = el('tr');
            const td = el('td', 'text-muted small', 'Aún no hay recursos registrados.');
            td.colSpan = 6;
            tr.appendChild(td);
            tb.appendChild(tr);
        }
        const sel = $('pry-pre-r-item');
        const actual = sel.value;
        sel.replaceChildren(new Option('No cotizado', ''));
        (res.items_cotizacion || []).forEach((i) => sel.appendChild(new Option(`${i.descripcion} (cot. ${i.cantidad})`, i.uuid)));
        sel.value = actual;
        $('pry-pre-recurso-form').hidden = !res.editable;
    }

    function pintarDiferencias() {
        const cont = $('pry-pre-diferencias');
        cont.replaceChildren();
        const difs = res.diferencias || [];
        $('pry-pre-dif-resumen').textContent = res.cotizacion
            ? `Comparado con la cotización ${res.cotizacion.numero}. ${difs.length ? `${difs.length} diferencia(s).` : 'Sin diferencias.'}`
            : 'El proyecto no tiene cotización vinculada: no hay con qué comparar.';
        difs.forEach((x) => {
            const c = el('div', 'border rounded p-2 mb-2 small');
            c.appendChild(el('div', 'fw-semibold', `${x.tipo_display}: ${x.descripcion}`));
            c.appendChild(el('div', 'text-muted', `Cotizada: ${x.cantidad_cotizada || '—'} · Verificada: ${x.cantidad_verificada || '—'}`));
            const est = el('span', `badge ${x.estado === 'APROBADA' ? 'bg-success' : x.estado === 'RECHAZADA' ? 'bg-danger' : 'bg-warning text-dark'} ms-1`, x.estado);
            c.firstChild.appendChild(est);
            if (x.decision_motivo) c.appendChild(el('div', '', `Motivo: ${x.decision_motivo}`));
            if (res.editable) {
                const f = el('div', 'input-group input-group-sm mt-1');
                const i = el('input', 'form-control');
                i.type = 'text';
                i.placeholder = 'Motivo de la decisión';
                i.dataset.motivoDif = x.uuid;
                f.appendChild(i);
                f.append(
                    boton('Aprobar', 'btn-outline-success', 'dif-decidir', { dif: x.uuid, estado: 'APROBADA' }),
                    boton('Rechazar', 'btn-outline-danger', 'dif-decidir', { dif: x.uuid, estado: 'RECHAZADA' }),
                );
                c.appendChild(f);
            }
            cont.appendChild(c);
        });
    }

    function pintarPendientes() {
        const cont = $('pry-pre-pendientes');
        cont.replaceChildren();
        (res.pendientes || []).forEach((p) => {
            const f = el('div', 'd-flex align-items-center gap-2 small border-bottom py-1');
            const txt = el('span', p.estado === 'CERRADO' ? 'text-decoration-line-through text-muted' : '', `${p.descripcion}${p.responsable ? ` — ${p.responsable}` : ''}${p.fecha_limite ? ` (${p.fecha_limite})` : ''}`);
            f.appendChild(txt);
            if (p.critico) f.appendChild(el('span', 'badge bg-danger', 'Bloquea el acta'));
            if (res.editable) {
                f.appendChild(boton(p.estado === 'CERRADO' ? 'Reabrir' : 'Cerrar', 'btn-link p-0 ms-auto', 'pend-estado', { pend: p.uuid, estado: p.estado === 'CERRADO' ? 'ABIERTO' : 'CERRADO' }));
                f.appendChild(boton('Quitar', 'btn-link text-danger p-0', 'pend-quitar', { pend: p.uuid }));
            }
            cont.appendChild(f);
        });
        if (!(res.pendientes || []).length) cont.appendChild(el('div', 'small text-muted', 'Sin pendientes.'));
        $('pry-pre-pendiente-form').hidden = !res.editable;
    }

    function pintarActa() {
        const a = res.acta || {};
        const est = $('pry-pre-acta-estado');
        if (a.vigente) {
            est.textContent = `Acta v${a.vigente.version} aprobada.${a.desactualizada ? ' Quedó DESACTUALIZADA: la planeación cambió, genere y apruebe otra.' : ''}`;
        } else if (a.borrador) {
            est.textContent = `Acta v${a.borrador.version} en borrador, pendiente de aprobación.`;
        } else {
            est.textContent = 'Aún no se ha generado el acta.';
        }
        const ul = $('pry-pre-acta-bloqueos');
        ul.replaceChildren();
        (a.bloqueos_para_aprobar || []).forEach((b) => ul.appendChild(el('li', '', b)));
        $('pry-pre-acta-generar').hidden = !res.editable;
        $('pry-pre-acta-aprobar').hidden = !res.editable || !a.borrador;
        const pdf = $('pry-pre-acta-pdf');
        pdf.hidden = !(a.vigente || a.borrador);
        pdf.href = `${API}/${proyecto.uuid}/acta/pdf/`;
    }

    function pintar() {
        if (!res) return;
        pintarBloqueos();
        pintarVisitas();
        pintarRecursos();
        pintarDiferencias();
        pintarPendientes();
        pintarActa();
    }

    // ------------------------------------------------------------------ acciones
    function valoresVisita() {
        const o = {};
        d.querySelectorAll('#pry-pre-visita-activa [data-campo]').forEach((i) => { o[i.dataset.campo] = i.value; });
        return o;
    }

    async function actuar(b) {
        const a = b.dataset.pre;
        const base = (u) => `visitas/${u}/`;
        if (a === 'visita-nueva') return llamar('POST', 'visitas/', {}, 'Visita creada.');
        if (a === 'visita-guardar') return llamar('PATCH', base(b.dataset.visita), valoresVisita(), 'Visita guardada.');
        if (a === 'visita-realizar') {
            if (!(await llamar('PATCH', base(b.dataset.visita), valoresVisita()))) return null;
            return llamar('POST', `${base(b.dataset.visita)}realizar/`, {}, 'Visita registrada como realizada.');
        }
        if (a === 'adjunto-agregar') {
            const archivo = $('pry-pre-a-archivo').files[0];
            if (!archivo) { mensaje('Seleccione un archivo.', true); return null; }
            const fd = new FormData();
            fd.append('archivo', archivo);
            fd.append('zona', $('pry-pre-a-zona').value);
            fd.append('descripcion', $('pry-pre-a-desc').value);
            return llamar('POST', `${base(b.dataset.visita)}adjuntos/`, fd, 'Adjunto agregado.');
        }
        if (a === 'adjunto-quitar') return llamar('DELETE', `${base(b.dataset.visita)}adjuntos/${b.dataset.adjunto}/`, undefined, 'Adjunto quitado.');
        if (a === 'recurso-quitar') return llamar('DELETE', `recursos/${b.dataset.recurso}/`, undefined, 'Recurso quitado.');
        if (a === 'dif-decidir') {
            const motivo = (d.querySelector(`[data-motivo-dif="${b.dataset.dif}"]`) || {}).value || '';
            return llamar('POST', `diferencias/${b.dataset.dif}/decidir/`, { estado: b.dataset.estado, motivo }, 'Decisión registrada.');
        }
        if (a === 'pend-estado') return llamar('PATCH', `pendientes/${b.dataset.pend}/`, { estado: b.dataset.estado });
        if (a === 'pend-quitar') return llamar('DELETE', `pendientes/${b.dataset.pend}/`, undefined, 'Pendiente quitado.');
        return null;
    }

    function enganchar() {
        if (listos) return;
        listos = true;
        d.addEventListener('click', async (e) => {
            if (!proyecto) return;
            const t = e.target.closest ? e.target.closest('#pry-preinstalacion button, #pry-preinstalacion a') : null;
            if (!t) return;
            if (t.dataset && t.dataset.pre) { e.preventDefault(); await actuar(t); return; }
            if (t.id === 'pry-pre-r-agregar') {
                const r = await llamar('POST', 'recursos/', {
                    tipo: $('pry-pre-r-tipo').value,
                    descripcion: $('pry-pre-r-desc').value,
                    cantidad_requerida: $('pry-pre-r-cant').value,
                    cotizacion_item_uuid: $('pry-pre-r-item').value || null,
                    disponibilidad: $('pry-pre-r-disp').value,
                }, 'Recurso agregado.');
                if (r) { $('pry-pre-r-desc').value = ''; $('pry-pre-r-cant').value = ''; $('pry-pre-r-item').value = ''; }
            } else if (t.id === 'pry-pre-p-agregar') {
                const r = await llamar('POST', 'pendientes/', {
                    descripcion: $('pry-pre-p-desc').value,
                    responsable: $('pry-pre-p-resp').value,
                    fecha_limite: $('pry-pre-p-fecha').value || null,
                    critico: $('pry-pre-p-critico').checked,
                }, 'Pendiente agregado.');
                if (r) { $('pry-pre-p-desc').value = ''; $('pry-pre-p-resp').value = ''; $('pry-pre-p-fecha').value = ''; $('pry-pre-p-critico').checked = false; }
            } else if (t.id === 'pry-pre-acta-generar') {
                await llamar('POST', 'acta/generar/', {}, 'Acta generada (borrador).');
            } else if (t.id === 'pry-pre-acta-aprobar') {
                await llamar('POST', 'acta/aprobar/', {}, 'Acta aprobada.');
            }
        });
    }

    /** Llamado por proyectos_flujo_fases.js al cargar el proyecto. */
    async function refresh(datosProyecto) {
        if (!datosProyecto || !datosProyecto.uuid || !$('pry-preinstalacion')) return;
        proyecto = datosProyecto;
        enganchar();
        const r = await http('GET', `${API}/${proyecto.uuid}/planeacion-tecnica/`);
        if (!r.ok) {
            mensaje(textoError(r), true);
            return;
        }
        res = r.data;
        mensaje('', false);
        pintar();
    }

    w.Sintel = w.Sintel || {};
    w.Sintel.ProyectosPreinstalacion = { refresh };
    console.debug(`${MOD} listo`);
})(window, document);
