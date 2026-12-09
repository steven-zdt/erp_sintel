/**
 * proyectos_flujo_fases.js -- Flujo de 5 fases (plan de reestructuracion 2026-12-04).
 *
 * Fase 2: matriz de abastecimiento (proveedor sugerido y costo a la fecha por item, semaforo de
 *         margen, "Solicitar compra a proveedores") y checklist de personal/SST ("Guardar
 *         borrador").
 * Fase 4: balance cotizado vs. real, retroalimentacion, acciones de mejora, carga del acta
 *         firmada y "Cerrar Proyecto Definitivamente".
 *
 * Reglas: ids con prefijo `pry-` (el Workspace SPA comparte pagina); los mensajes del servidor se
 * pintan SIEMPRE con textContent (nunca innerHTML); el frontend solo pinta, los calculos
 * (semaforo, utilidad, dias) viven en el backend.
 */
(function (w, d) {
    'use strict';

    const MOD = '[ProyectosFlujoFases]';
    const API = '/api/v1/proyectos';
    const ITEMS_VERIF = ['PENDIENTE', 'CUMPLIDO', 'NO_APLICA'];
    const ETIQ_VERIF = { PENDIENTE: 'Pendiente', CUMPLIDO: 'Cumplido', NO_APLICA: 'No aplica' };
    const CLASE_SEMAFORO = { VERDE: 'bg-success', AMARILLO: 'bg-warning text-dark', ROJO: 'bg-danger' };

    let proyecto = null;
    let proveedores = null;
    let listenersListos = false;

    const $ = (id) => d.getElementById(id);
    const http = (metodo, url, datos) => w.Sintel.Core.Http.request(metodo, url, datos);
    const dinero = (n) => {
        const v = Number(n || 0);
        // Pesos enteros sin decimales; con centavos siempre 2 ("$ 704.721,50").
        const dec = Number.isInteger(v) ? 0 : 2;
        return `$ ${v.toLocaleString('es-CO', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;
    };

    function mensaje(id, texto, error = false) {
        const el = $(id);
        if (!el) return;
        el.textContent = texto || '';
        el.classList.toggle('text-danger', !!error);
        el.classList.toggle('text-muted', !error);
    }

    function textoError(res) {
        const data = (res && res.data) || {};
        const e = data.errors || data;
        if (typeof e === 'string') return e;
        if (e.detail) return String(e.detail);
        const primero = Object.values(e)[0];
        return Array.isArray(primero) ? String(primero[0]) : String(primero || 'No se pudo completar la acción.');
    }

    function pintarLista(idLista, idWrap, items) {
        const ul = $(idLista);
        const wrap = $(idWrap);
        if (!ul || !wrap) return;
        ul.textContent = '';
        (items || []).forEach((t) => {
            const li = d.createElement('li');
            li.textContent = t;
            ul.appendChild(li);
        });
        wrap.classList.toggle('d-none', !(items && items.length));
    }

    function pintarSemaforo(id, valor) {
        const el = $(id);
        if (!el) return;
        el.className = 'badge ' + (CLASE_SEMAFORO[valor] || 'bg-secondary');
        el.textContent = valor ? { VERDE: 'Margen sano', AMARILLO: 'Margen reducido', ROJO: 'Sobrecosto' }[valor] : '--';
    }

    // ------------------------------------------------------------------ Fase 2: abastecimiento
    // Tras crear o clasificar proveedores la lista se vuelve a pedir (sin recargar la pagina).
    d.addEventListener('proveedor-updated', () => { proveedores = null; }, true);

    async function cargarProveedores() {
        if (proveedores) return proveedores;
        proveedores = [];
        const res = await http('GET', '/api/v1/proveedores/?page_size=200');
        if (res.ok) {
            const lista = Array.isArray(res.data) ? res.data : (res.data.results || []);
            proveedores = lista.map((p) => ({
                id: p.id,
                nombre: p.razon_social || p.nombre || String(p.id),
                tipos: Array.isArray(p.tipos_suministro) ? p.tipos_suministro : [],
            }));
        }
        return proveedores;
    }

    function filaItem(it, bloqueada) {
        const tr = d.createElement('tr');
        tr.dataset.itemUuid = it.uuid;

        const tdChk = d.createElement('td');
        const chk = d.createElement('input');
        chk.type = 'checkbox';
        chk.className = 'form-check-input pry-abast-chk';
        chk.disabled = bloqueada || !!it.requisicion_uuid;
        tdChk.appendChild(chk);

        const tdDesc = d.createElement('td');
        const nombre = d.createElement('div');
        nombre.textContent = it.descripcion || it.categoria_display;
        const cat = d.createElement('small');
        cat.className = 'text-muted';
        cat.textContent = `${it.categoria_display} · cant. ${it.cantidad}`;
        tdDesc.append(nombre, cat);

        const tdVend = d.createElement('td');
        tdVend.className = 'text-end';
        tdVend.textContent = dinero(it.valor_vendido);

        const tdProv = d.createElement('td');
        const sel = d.createElement('select');
        sel.className = 'form-select form-select-sm pry-abast-prov';
        sel.disabled = bloqueada || !!it.requisicion_uuid;
        const op0 = d.createElement('option');
        op0.value = '';
        op0.textContent = '-- Sin proveedor --';
        sel.appendChild(op0);
        // Primero quienes declaran suministrar este tipo; luego los sin clasificar y los que declaran otro tipo.
        // Es un AVISO: nunca se oculta a nadie (decision del usuario 2026-12-06).
        const grupos = [
            ['Suministran ' + String(it.categoria_display || '').toLowerCase(), (p) => p.tipos.includes(it.categoria)],
            ['Sin clasificar', (p) => p.tipos.length === 0],
            ['Declaran otro tipo', (p) => p.tipos.length > 0 && !p.tipos.includes(it.categoria)],
        ];
        grupos.forEach(([titulo, aplica]) => {
            const delGrupo = (proveedores || []).filter(aplica);
            if (!delGrupo.length) return;
            const og = d.createElement('optgroup');
            og.label = titulo;
            delGrupo.forEach((p) => {
                const op = d.createElement('option');
                op.value = String(p.id);
                op.textContent = p.nombre;
                if (String(p.id) === String(it.proveedor_id)) op.selected = true;
                og.appendChild(op);
            });
            sel.appendChild(og);
        });
        tdProv.appendChild(sel);
        if (it.proveedor_suministro_aviso) {
            const aviso = d.createElement('small');
            aviso.className = 'text-warning-emphasis d-block';
            aviso.textContent = '⚠ ' + it.proveedor_suministro_aviso;
            tdProv.appendChild(aviso);
        }

        const tdCosto = d.createElement('td');
        const costo = d.createElement('input');
        costo.type = 'number';
        costo.min = '0';
        costo.step = '0.01';
        costo.className = 'form-control form-control-sm pry-abast-costo';
        costo.disabled = bloqueada || !!it.requisicion_uuid;
        costo.value = it.costo_planeado_fecha === null || it.costo_planeado_fecha === undefined ? '' : it.costo_planeado_fecha;
        tdCosto.appendChild(costo);

        const tdDesv = d.createElement('td');
        tdDesv.className = 'text-end';
        const b = d.createElement('span');
        b.className = 'badge ' + (CLASE_SEMAFORO[it.alerta] || 'bg-secondary');
        b.textContent = dinero(it.desviacion);
        tdDesv.appendChild(b);

        const tdReq = d.createElement('td');
        tdReq.textContent = it.requisicion_uuid ? 'Solicitada' : '--';

        tr.append(tdChk, tdDesc, tdVend, tdProv, tdCosto, tdDesv, tdReq);
        return tr;
    }

    function pintarMatriz(m) {
        const tbody = $('pry-abast-tbody');
        if (!tbody) return;
        const bloqueada = !proyecto || ['EJECUCION', 'CIERRE'].includes(proyecto.fase_actual);
        tbody.textContent = '';
        (m.items || []).forEach((it) => tbody.appendChild(filaItem(it, bloqueada)));
        pintarSemaforo('pry-abast-semaforo', m.items.length ? m.semaforo : null);
        $('pry-abast-resumen').textContent = m.items.length
            ? `Vendido ${dinero(m.valor_vendido_total)} · costo estimado hoy ${dinero(m.costo_estimado_total)} · margen ${m.margen_estimado_pct ?? '--'}%`
            : 'Sin ítems en el presupuesto.';
        const btn = $('pry-btn-generar-req');
        if (btn) btn.disabled = bloqueada;
    }

    async function refrescarAbastecimiento() {
        await cargarProveedores();
        const res = await http('GET', `${API}/${proyecto.uuid}/abastecimiento/`);
        if (res.ok) pintarMatriz(res.data);
    }

    const CLASE_ESTADO_COMPRA = {
        SIN_SOLICITAR: 'bg-secondary',
        REQUISICION_ENVIADA: 'bg-info text-dark',
        ORDEN_EN_TRAMITE: 'bg-info text-dark',
        ORDEN_APROBADA: 'bg-primary',
        RECIBIDO_PARCIAL: 'bg-warning text-dark',
        RECIBIDO: 'bg-success',
        FACTURADO: 'bg-success',
    };

    function pintarEstadoCompras(datos) {
        const tbody = $('pry-compras-tbody');
        if (!tbody) return;
        tbody.textContent = '';
        const filas = datos.requisiciones || [];
        filas.forEach((f) => {
            const tr = d.createElement('tr');
            const tdReq = d.createElement('td');
            tdReq.textContent = f.requisicion_numero || '--';
            const tdEst = d.createElement('td');
            const b = d.createElement('span');
            b.className = 'badge ' + (CLASE_ESTADO_COMPRA[f.estado] || 'bg-secondary');
            b.textContent = f.estado_display;
            tdEst.appendChild(b);
            if (f.alerta_sobrecosto) {
                const a = d.createElement('span');
                a.className = 'badge bg-danger ms-1';
                a.textContent = `Sobrecosto ${dinero(f.sobrecosto)}`;
                tdEst.appendChild(a);
            }
            const tdPlan = d.createElement('td');
            tdPlan.className = 'text-end';
            tdPlan.textContent = dinero(f.valor_planeado);
            const tdOrd = d.createElement('td');
            tdOrd.className = 'text-end';
            tdOrd.textContent = dinero(f.valor_ordenado);
            const tdRec = d.createElement('td');
            tdRec.className = 'text-end';
            // Orden compartida con otra requisicion: no se reparte, se avisa.
            tdRec.textContent = f.valor_recibido === null ? 'Orden compartida' : dinero(f.valor_recibido);
            const tdOrdenes = d.createElement('td');
            tdOrdenes.textContent = (f.ordenes || []).map((o) => o.numero).join(', ') || '--';
            tr.append(tdReq, tdEst, tdPlan, tdOrd, tdRec, tdOrdenes);
            tbody.appendChild(tr);
        });
        const t = datos.totales || {};
        $('pry-compras-resumen').textContent = filas.length
            ? `${filas.length} solicitud de compra(es) · ${t.items_sin_solicitar} ítem(s) sin solicitar de ${t.items_total}`
            : 'Aún no hay compras solicitadas.';
        const cont = $('pry-compras-alertas');
        cont.textContent = '';
        (datos.alertas || []).forEach((txt) => {
            const div = d.createElement('div');
            div.className = 'alert alert-danger py-1 small mb-2';
            div.textContent = txt;
            cont.appendChild(div);
        });
    }

    async function refrescarEstadoCompras() {
        const res = await http('GET', `${API}/${proyecto.uuid}/estado-compras/`);
        if (res.ok) pintarEstadoCompras(res.data);
    }

    async function guardarFilaAbastecimiento(tr) {
        const prov = tr.querySelector('.pry-abast-prov').value;
        const costo = tr.querySelector('.pry-abast-costo').value;
        const res = await http('POST', `${API}/${proyecto.uuid}/abastecimiento/actualizar-item/`, {
            item_uuid: tr.dataset.itemUuid,
            proveedor_id: prov ? Number(prov) : null,
            costo_planeado_fecha: costo === '' ? null : costo,
        });
        if (res.ok) {
            pintarMatriz(res.data);
            mensaje('pry-abast-msg', '');
        } else {
            mensaje('pry-abast-msg', textoError(res), true);
        }
    }

    async function generarRequisiciones() {
        const marcados = Array.from(d.querySelectorAll('#pry-abast-tbody .pry-abast-chk:checked'))
            .map((c) => c.closest('tr').dataset.itemUuid);
        if (!marcados.length) {
            mensaje('pry-abast-msg', 'Marque al menos un ítem.', true);
            return;
        }
        const res = await http('POST', `${API}/${proyecto.uuid}/generar-requisiciones/`, { items: marcados });
        if (res.ok) {
            pintarMatriz(res.data.abastecimiento);
            const nums = res.data.requisiciones.map((r) => r.numero_documento).join(', ');
            mensaje('pry-abast-msg', `Solicitudes de Compra creadas: ${nums}`);
            refrescarEstadoCompras();
        } else {
            mensaje('pry-abast-msg', textoError(res), true);
        }
    }

    // ------------------------------------------------------------------ Fase 2: checklist SST
    function pintarChecklist(c) {
        $('pry-nivel-riesgo').value = c.nivel_riesgo_cliente;
        $('pry-cantidad-personal').value = c.cantidad_personal;
        $('pry-req-alturas').checked = !!c.requiere_alturas;
        $('pry-req-andamios').checked = !!c.requiere_andamios;
        $('pry-req-escaleras').checked = !!c.requiere_escaleras;
        $('pry-herramientas').value = c.herramientas_requeridas || '';
        $('pry-checklist-obs').value = c.observaciones || '';
        const cont = $('pry-checklist-items');
        cont.textContent = '';
        const bloqueada = ['EJECUCION', 'CIERRE'].includes(proyecto.fase_actual);
        c.items.forEach((it) => {
            const col = d.createElement('div');
            col.className = 'col-md-6';
            const lab = d.createElement('label');
            lab.className = 'form-label small mb-1';
            lab.textContent = it.etiqueta + (it.critico ? ' *' : '');
            const sel = d.createElement('select');
            sel.className = 'form-select form-select-sm pry-chk-item';
            sel.dataset.clave = it.clave;
            sel.disabled = bloqueada;
            ITEMS_VERIF.forEach((v) => {
                const op = d.createElement('option');
                op.value = v;
                op.textContent = ETIQ_VERIF[v];
                if (v === it.estado) op.selected = true;
                sel.appendChild(op);
            });
            col.append(lab, sel);
            cont.appendChild(col);
        });
        pintarLista('pry-planeacion-bloqueos', 'pry-planeacion-bloqueos-wrap', c.bloqueos_planeacion);
        $('pry-btn-guardar-checklist').disabled = bloqueada;
    }

    async function refrescarChecklist() {
        const res = await http('GET', `${API}/${proyecto.uuid}/planeacion-checklist/`);
        if (res.ok) pintarChecklist(res.data);
    }

    async function guardarChecklist() {
        const cuerpo = {
            nivel_riesgo_cliente: $('pry-nivel-riesgo').value,
            cantidad_personal: Number($('pry-cantidad-personal').value || 0),
            requiere_alturas: $('pry-req-alturas').checked,
            requiere_andamios: $('pry-req-andamios').checked,
            requiere_escaleras: $('pry-req-escaleras').checked,
            herramientas_requeridas: $('pry-herramientas').value,
            observaciones: $('pry-checklist-obs').value,
        };
        d.querySelectorAll('#pry-checklist-items .pry-chk-item').forEach((s) => { cuerpo[s.dataset.clave] = s.value; });
        const res = await http('PATCH', `${API}/${proyecto.uuid}/planeacion-checklist/`, cuerpo);
        if (res.ok) {
            pintarChecklist(res.data);
            mensaje('pry-checklist-msg', 'Borrador guardado.');
        } else {
            mensaje('pry-checklist-msg', textoError(res), true);
        }
    }

    // ------------------------------------------------------------------ Fase 4: cierre
    let etiquetasDesviacion = [];

    function filaAccion(a) {
        const fila = d.createElement('div');
        fila.className = 'input-group input-group-sm mb-1 pry-accion-fila';
        const txt = d.createElement('input');
        txt.type = 'text';
        txt.className = 'form-control pry-accion-texto';
        txt.placeholder = 'Ej. Ajustar tiempos de instalación en cotizaciones';
        txt.value = (a && a.accion) || '';
        const tipo = d.createElement('select');
        tipo.className = 'form-select pry-accion-tipo';
        [['PREVENTIVA', 'Preventiva'], ['CORRECTIVA', 'Correctiva']].forEach(([v, l]) => {
            const op = d.createElement('option');
            op.value = v;
            op.textContent = l;
            if (a && a.tipo === v) op.selected = true;
            tipo.appendChild(op);
        });
        const etq = d.createElement('select');
        etq.className = 'form-select pry-accion-etiqueta';
        const sin = d.createElement('option');
        sin.value = '';
        sin.textContent = 'Causa (opcional)';
        etq.appendChild(sin);
        etiquetasDesviacion.forEach((e) => {
            const op = d.createElement('option');
            op.value = e.codigo;
            op.textContent = e.nombre;
            if (a && a.etiqueta === e.codigo) op.selected = true;
            etq.appendChild(op);
        });
        const quitar = d.createElement('button');
        quitar.type = 'button';
        quitar.className = 'btn btn-outline-danger pry-accion-quitar';
        quitar.title = 'Quitar';
        const ico = d.createElement('i');
        ico.className = 'bi bi-x-lg';
        quitar.appendChild(ico);
        fila.append(txt, tipo, etq, quitar);
        return fila;
    }

    /** Balance real (plan de sinergia, bloque 2): todo lo calcula el servidor, aqui solo se muestra. */
    function pintarBalanceReal(br) {
        if (!br || !$('pry-balr-vendido')) return;
        const c = br.columnas;
        const base = c.vendido.base_utilidad === 'FACTURADO' ? c.vendido.facturado : c.vendido.cotizado;
        $('pry-balr-vendido').textContent = `${dinero(base)} (${c.vendido.base_utilidad === 'FACTURADO' ? 'facturado' : 'cotizado'})`;
        $('pry-balr-planeado').textContent = dinero(c.planeado);
        $('pry-balr-comprometido').textContent = dinero(c.comprometido.total);
        $('pry-balr-ejecutado').textContent = dinero(c.ejecutado.total);
        const u = br.utilidad;
        $('pry-balr-utilidad').textContent = `${dinero(u.bruta_real)} (${u.bruta_real_pct ?? '--'}%)`;
        $('pry-balr-impuestos').textContent =
            `IVA de compras (aparte del costo): ${dinero(br.impuestos.iva_compras)} · retenciones practicadas: ${dinero(br.impuestos.retenciones_practicadas)}`;
        const ca = br.cartera;
        $('pry-balr-cartera').textContent =
            `Cartera: facturado ${dinero(ca.facturado)} · recaudado ${dinero(ca.recaudado)} · saldo ${dinero(ca.saldo)} (vencido ${dinero(ca.vencido)})`;
        const ul = $('pry-balr-advertencias');
        ul.textContent = '';
        (br.advertencias || []).forEach((t) => {
            const li = d.createElement('li');
            li.textContent = t;
            ul.appendChild(li);
        });
    }

    function pintarCierre(r) {
        const cerrado = !!r.cerrado_definitivamente;
        const rf = r.retroalimentacion || {};
        $('pry-observaciones-cierre').value = rf.observaciones_cierre || '';
        $('pry-resumen-admin').value = rf.resumen_administrativo || '';
        $('pry-retroalimentacion').value = rf.retroalimentacion || '';
        const cont = $('pry-acciones-mejora');
        cont.textContent = '';
        etiquetasDesviacion = rf.etiquetas_desviacion || [];
        (rf.acciones_mejora || []).forEach((a) => cont.appendChild(filaAccion(a)));

        const b = r.balance || {};
        $('pry-bal-cotizado').textContent = dinero(b.valor_cotizado);
        $('pry-bal-gastos').textContent = dinero(b.gastos_reales);
        $('pry-bal-utilidad').textContent = `${dinero(b.utilidad_real)} (${b.utilidad_real_pct ?? '--'}%)`;
        $('pry-bal-dias').textContent = `${b.dias_reales ?? '--'} / ${b.dias_planeados ?? '--'}`;
        pintarSemaforo('pry-balance-semaforo', b.semaforo);
        pintarBalanceReal(r.balance_real);

        pintarLista('pry-cierre-bloqueos', 'pry-cierre-bloqueos-wrap', cerrado ? [] : r.bloqueos_cierre_definitivo);
        ['pry-observaciones-cierre', 'pry-resumen-admin', 'pry-retroalimentacion', 'pry-btn-agregar-accion',
            'pry-btn-guardar-cierre', 'pry-btn-cerrar-definitivo', 'proyecto-acta-entrega-archivo',
            'proyecto-informe-final-archivo'].forEach((id) => {
            const el = $(id);
            if (el) el.disabled = cerrado;
        });
        d.querySelectorAll('#pry-acciones-mejora input, #pry-acciones-mejora select, #pry-acciones-mejora button')
            .forEach((el) => { el.disabled = cerrado; });
        if (cerrado) mensaje('pry-cierre-msg', 'Proyecto cerrado definitivamente (solo lectura).');
    }

    async function refrescarCierre() {
        const res = await http('GET', `${API}/${proyecto.uuid}/cierre/`);
        if (res.ok) {
            pintarCierre(res.data);
            pintarFacturas(res.data.inicio.facturas_venta.facturas, !!res.data.cerrado_definitivamente, res.data.inicio.facturas_venta.municipio_sugerido);
            await cargarFacturasDisponibles();
        }
    }

    function pintarFacturas(facturas, cerrado, sugerido) {
        const ul = $('pry-fv-lista');
        if (!ul) return;
        ul.textContent = '';
        if (!facturas.length) {
            const li = d.createElement('li');
            li.className = 'list-group-item text-muted';
            li.textContent = 'Sin facturas de venta asociadas.';
            ul.appendChild(li);
        }
        facturas.forEach((f) => {
            const li = d.createElement('li');
            li.className = 'list-group-item d-flex justify-content-between align-items-center';
            const t = d.createElement('span');
            const muni = f.municipio_prestacion ? ` · municipio ${f.municipio_prestacion}` : ' · sin municipio';
            t.textContent = `${f.numero} · ${f.tipo || ''} · ${dinero(f.total)}${muni}`;
            li.appendChild(t);
            // Sugerencia (no escritura automatica): quien conoce donde se presto el servicio la confirma.
            if (!cerrado && !f.municipio_prestacion && sugerido && f.tipo !== 'NC' && f.estado !== 'NO_ENCONTRADA') {
                const m = d.createElement('button');
                m.type = 'button';
                m.className = 'btn btn-sm btn-outline-secondary pry-fv-municipio';
                m.dataset.uuid = f.uuid;
                m.dataset.codigo = sugerido.codigo;
                m.textContent = `Confirmar municipio: ${sugerido.nombre} (${sugerido.codigo})`;
                li.appendChild(m);
            }
            if (!cerrado) {
                const b = d.createElement('button');
                b.type = 'button';
                b.className = 'btn btn-sm btn-outline-danger pry-fv-quitar';
                b.dataset.uuid = f.uuid;
                b.textContent = 'Quitar';
                li.appendChild(b);
            }
            ul.appendChild(li);
        });
        ['pry-fv-select', 'pry-fv-vincular'].forEach((id) => { if ($(id)) $(id).disabled = cerrado; });
    }

    /** El municipio se guarda en la Factura (Facturas valida contra Empresa > Sedes). */
    async function confirmarMunicipio(btn) {
        const res = await http('PATCH', `/api/v1/facturas/${btn.dataset.uuid}/`, {
            municipio_prestacion: btn.dataset.codigo,
        });
        if (res.ok) {
            mensaje('pry-fv-msg', 'Municipio confirmado en la factura.');
            await refrescarCierre();
        } else {
            mensaje('pry-fv-msg', textoError(res), true);
        }
    }

    async function cargarFacturasDisponibles() {
        const sel = $('pry-fv-select');
        if (!sel) return;
        const res = await http('GET', `${API}/${proyecto.uuid}/facturas-venta/disponibles/`);
        sel.textContent = '';
        const op0 = d.createElement('option');
        op0.value = '';
        op0.textContent = '-- Factura de venta disponible --';
        sel.appendChild(op0);
        if (!res.ok) return;
        res.data.forEach((f) => {
            const op = d.createElement('option');
            op.value = f.uuid;
            op.textContent = `${f.numero} · ${f.cliente || ''} · ${dinero(f.total)}`;
            sel.appendChild(op);
        });
    }

    async function cambiarFactura(accion, uuid) {
        if (!uuid) return;
        const res = await http('POST', `${API}/${proyecto.uuid}/facturas-venta/${accion}/`, { factura_uuid: uuid });
        mensaje('pry-fv-msg', res.ok ? '' : textoError(res), !res.ok);
        if (res.ok) await refrescarCierre();
    }

    function cuerpoCierre() {
        const acciones = Array.from(d.querySelectorAll('#pry-acciones-mejora .pry-accion-fila'))
            .map((f) => ({
                accion: f.querySelector('.pry-accion-texto').value.trim(),
                tipo: f.querySelector('.pry-accion-tipo').value,
                etiqueta: f.querySelector('.pry-accion-etiqueta').value,
            }))
            .filter((a) => a.accion);
        return {
            observaciones_cierre: $('pry-observaciones-cierre').value,
            resumen_administrativo: $('pry-resumen-admin').value,
            retroalimentacion: $('pry-retroalimentacion').value,
            acciones_mejora: acciones,
        };
    }

    async function guardarCierre() {
        // 1) texto y acciones (JSON)
        let res = await http('PATCH', `${API}/${proyecto.uuid}/`, cuerpoCierre());
        if (!res.ok) {
            mensaje('pry-cierre-msg', textoError(res), true);
            return false;
        }
        // 2) archivos (acta firmada / informe final) solo si se eligieron
        const fd = new FormData();
        ['proyecto-acta-entrega-archivo', 'proyecto-informe-final-archivo'].forEach((id) => {
            const input = $(id);
            if (input && input.files && input.files.length) fd.append(input.name, input.files[0]);
        });
        if ([...fd.keys()].length) {
            res = await http('PATCH', `${API}/${proyecto.uuid}/`, fd);
            if (!res.ok) {
                mensaje('pry-cierre-msg', textoError(res), true);
                return false;
            }
            proyecto = Object.assign(proyecto, res.data);
            ['proyecto-acta-entrega-archivo', 'proyecto-informe-final-archivo'].forEach((id) => { if ($(id)) $(id).value = ''; });
        }
        mensaje('pry-cierre-msg', 'Borrador guardado.');
        await refrescarCierre();
        return true;
    }

    async function cerrarDefinitivo() {
        if (!(await guardarCierre())) return;
        if (!w.confirm('¿Cerrar el proyecto definitivamente? Después será de solo lectura.')) return;
        const res = await http('POST', `${API}/${proyecto.uuid}/cerrar-definitivamente/`);
        if (res.ok) {
            proyecto = Object.assign(proyecto, res.data);
            mensaje('pry-cierre-msg', 'Proyecto cerrado definitivamente.');
            await refrescarCierre();
        } else {
            const data = res.data || {};
            if (Array.isArray(data.bloqueos_cierre)) pintarLista('pry-cierre-bloqueos', 'pry-cierre-bloqueos-wrap', data.bloqueos_cierre);
            mensaje('pry-cierre-msg', textoError(res), true);
        }
    }

    // ------------------------------------------------------------------ eventos y API publica
    function engancharEventos() {
        if (listenersListos) return;
        listenersListos = true;
        d.addEventListener('click', (e) => {
            if (!proyecto) return;
            const t = e.target;
            if (t.closest('#pry-btn-generar-req')) generarRequisiciones();
            else if (t.closest('#pry-btn-guardar-checklist')) guardarChecklist();
            else if (t.closest('#pry-btn-agregar-accion')) $('pry-acciones-mejora').appendChild(filaAccion(null));
            else if (t.closest('.pry-accion-quitar')) t.closest('.pry-accion-fila').remove();
            else if (t.closest('#pry-fv-vincular')) cambiarFactura('vincular', $('pry-fv-select').value);
            else if (t.closest('.pry-fv-municipio')) confirmarMunicipio(t.closest('.pry-fv-municipio'));
            else if (t.closest('.pry-fv-quitar')) cambiarFactura('desvincular', t.closest('.pry-fv-quitar').dataset.uuid);
            else if (t.closest('#pry-btn-guardar-cierre')) guardarCierre();
            else if (t.closest('#pry-btn-cerrar-definitivo')) cerrarDefinitivo();
        });
        d.addEventListener('change', (e) => {
            if (e.target && e.target.id === 'pry-tareas-es-solicitud') {
                const det = $('pry-tareas-detalle-solicitud');
                if (det) det.classList.toggle('d-none', !e.target.checked);
            }
            if (!proyecto) return;
            const fila = e.target.closest && e.target.closest('#pry-abast-tbody tr');
            if (fila && (e.target.matches('.pry-abast-prov') || e.target.matches('.pry-abast-costo'))) {
                guardarFilaAbastecimiento(fila);
            }
        });
    }

    /** Llamado por proyectos_editor.js tras cargar el detalle del proyecto. */
    async function refresh(datosProyecto) {
        if (!datosProyecto || !datosProyecto.uuid) return;
        proyecto = datosProyecto;
        engancharEventos();
        try {
            if ($('pry-abastecimiento')) {
                await Promise.all([refrescarAbastecimiento(), refrescarChecklist(), refrescarEstadoCompras()]);
                if (w.Sintel.ProyectosPreinstalacion) await w.Sintel.ProyectosPreinstalacion.refresh(datosProyecto);
            }
            if (proyecto.fase_actual === 'CIERRE' && $('pry-cierre-definitivo')) {
                await refrescarCierre();
            }
        } catch (err) {
            console.error(`${MOD} Error cargando el flujo de fases`, err);
        }
    }

    w.Sintel = w.Sintel || {};
    w.Sintel.ProyectosFlujoFases = { refresh, guardarCierre };
})(window, document);
