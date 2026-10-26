/**
 * Feature: Existencia y representación legal (certificado de la Cámara de Comercio).
 *
 * Gobierna cada [data-cert-root] (pestaña "Existencia y representación legal" y el formulario "Editar empresa"):
 *   - consulta el certificado vigente y la alineación fiscal/contable (GET /empresas/certificados-existencia/...);
 *   - sube el PDF (POST multipart): el servidor lo guarda, lo lee y lo asocia a la empresa;
 *   - "Aplicar a la empresa" copia grupo NIIF, matrícula, RIT y representante legal certificados.
 * El partial no usa ids (se repite en la misma página): todo se busca dentro de la raíz por [data-cert-*].
 * Texto del documento o del servidor: siempre textContent/value, nunca innerHTML.
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Empresa = w.Sintel.Empresa || {};

  const API = '/api/v1/empresas/certificados-existencia/';
  const GRUPOS = { GRUPO_1: 'Grupo 1 (NIIF plenas)', GRUPO_2: 'Grupo 2 (NIIF para Pymes)', GRUPO_3: 'Grupo 3 (microempresas)' };
  const TAMANOS = { MICRO: 'Microempresa', PEQUENA: 'Pequeña', MEDIANA: 'Mediana', GRANDE: 'Grande' };
  const ESTADOS = {
    OK: { clase: 'erp-cert__item--ok', icono: 'bi-check-circle-fill', etiqueta: 'Al día', badge: 'text-bg-success' },
    AVISO: { clase: 'erp-cert__item--aviso', icono: 'bi-exclamation-circle-fill', etiqueta: 'Revisar', badge: 'text-bg-warning' },
    ALERTA: { clase: 'erp-cert__item--alerta', icono: 'bi-x-octagon-fill', etiqueta: 'Atender', badge: 'text-bg-danger' },
  };
  const PESO = { ALERTA: 0, AVISO: 1, OK: 2 };
  const CAMPOS_APLICADOS = {
    grupo_niif: 'Grupo NIIF', tamano_empresarial: 'Tamaño empresarial', matricula_mercantil: 'Matrícula mercantil',
    fecha_matricula: 'Fecha de matrícula', ultimo_anio_renovado: 'Último año renovado',
    fecha_renovacion_matricula: 'Fecha de renovación', fecha_inscripcion_rit: 'Inscripción en el RIT',
    representante_legal_nombre: 'Representante legal', representante_legal_tipo_documento: 'Tipo de documento',
    representante_legal_documento: 'Documento del representante', representante_legal_desde: 'Representante desde',
  };

  function el(tag, clase, texto) {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    if (texto !== undefined && texto !== null) n.textContent = texto;
    return n;
  }
  const q = (raiz, rol) => raiz.querySelector('[data-cert-' + rol + ']');
  const fecha = (iso) => (iso ? new Date(iso + 'T00:00:00').toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '—');

  /** Mensaje legible a partir de un error de la API ({mensaje}, {detail}, {campo: [..]} o {campo: "..."}). */
  function mensajeError(r) {
    const dato = (r && r.data) || {};
    if (dato.mensaje) return dato.mensaje;
    if (dato.detail) return String(dato.detail);
    const partes = Object.values(dato).map((v) => (Array.isArray(v) ? v.join(' ') : String(v)));
    return partes.length ? partes.join(' ') : 'No se pudo completar la operación.';
  }

  function estado(raiz, tipo, texto) {
    const e = q(raiz, 'estado');
    if (!tipo) { e.className = 'erp-cert__estado d-none'; e.textContent = ''; return; }
    e.className = 'erp-cert__estado erp-cert__estado--' + tipo;
    e.textContent = texto;
  }

  function pintarVigente(raiz, cert) {
    const caja = q(raiz, 'vigente');
    q(raiz, 'pedir').classList.toggle('d-none', !!cert);
    caja.classList.toggle('d-none', !cert);
    if (!cert) return;
    const dl = q(raiz, 'datos');
    dl.replaceChildren();
    const fila = (t, v) => { const g = el('div'); g.append(el('dt', null, t), el('dd', null, v || '—')); dl.appendChild(g); };
    fila('Expedido', fecha(cert.fecha_expedicion) + ' (' + cert.dias + ' días)');
    fila('Código de verificación', cert.codigo_verificacion);
    fila('Cámara de Comercio de', cert.camara);
    fila('Representante legal', cert.representante_legal_nombre + (cert.representante_legal_documento ? ' · C.C. ' + cert.representante_legal_documento : ''));
    fila('Marco contable', GRUPOS[cert.grupo_niif] || cert.grupo_niif);
    const datos = cert.datos || {};
    if (datos.matricula) fila('Matrícula', datos.matricula.numero + ' · renovada ' + (datos.matricula.ultimo_anio_renovado || '—'));
    if (datos.tamano_empresarial) fila('Tamaño empresarial', TAMANOS[datos.tamano_empresarial] || datos.tamano_empresarial);
    if (datos.capital && datos.capital.suscrito.valor) {
      fila('Capital suscrito / pagado', '$' + Number(datos.capital.suscrito.valor).toLocaleString('es-CO') + ' / $' + Number(datos.capital.pagado.valor || 0).toLocaleString('es-CO'));
    }
    q(raiz, 'pdf').href = cert.descarga;
    const aplicar = q(raiz, 'aplicar');
    if (aplicar) aplicar.classList.toggle('d-none', !!cert.aplicado_en);
    const adv = q(raiz, 'advertencias');
    adv.replaceChildren();
    (cert.advertencias || []).forEach((t) => adv.appendChild(el('li', null, t)));
    adv.classList.toggle('d-none', !(cert.advertencias || []).length);
    raiz.dataset.certUuid = cert.uuid;
  }

  function pintarAlineacion(raiz, a) {
    const caja = q(raiz, 'alineacion');
    caja.classList.remove('d-none');
    const badge = q(raiz, 'resumen-badge');
    const e = ESTADOS[a.estado];
    badge.className = 'badge ' + e.badge;
    badge.textContent = a.alertas || a.avisos ? a.alertas + ' por atender · ' + a.avisos + ' por revisar' : 'Todo en orden';
    const lista = q(raiz, 'items');
    lista.replaceChildren();
    const items = [...a.items].sort((x, y) => PESO[x.estado] - PESO[y.estado]);
    items.forEach((it) => {
      const est = ESTADOS[it.estado];
      const fila = el('div', 'erp-cert__item ' + est.clase);
      fila.appendChild(el('i', 'bi ' + est.icono + ' erp-cert__item-icono'));
      const cuerpo = el('div', 'erp-cert__item-cuerpo');
      const t = el('div', 'erp-cert__item-titulo', it.titulo);
      t.appendChild(el('span', 'erp-cert__item-area', it.area));
      cuerpo.appendChild(t);
      if (it.detalle) cuerpo.appendChild(el('div', 'erp-cert__item-detalle', it.detalle));
      if (it.accion) cuerpo.appendChild(el('div', 'erp-cert__item-accion', '→ ' + it.accion));
      fila.appendChild(cuerpo);
      lista.appendChild(fila);
    });
  }

  function pintarHistorial(raiz, filas) {
    const caja = q(raiz, 'historial');
    if (!caja) return;
    caja.classList.toggle('d-none', !filas.length);
    const cuerpo = q(raiz, 'filas');
    cuerpo.replaceChildren();
    filas.forEach((c) => {
      const tr = el('tr');
      tr.append(
        el('td', null, fecha(c.fecha_expedicion) + (c.vigente ? ' · vigente' : '')),
        el('td', null, c.codigo_verificacion),
        el('td', null, c.representante_legal_nombre),
        el('td', null, GRUPOS[c.grupo_niif] || c.grupo_niif),
        el('td', null, c.aplicado_en ? fecha(c.aplicado_en.slice(0, 10)) : 'No'),
      );
      const td = el('td', 'text-end');
      const a = el('a', 'btn btn-link btn-sm p-0');
      a.href = c.descarga;
      a.target = '_blank';
      a.rel = 'noopener';
      a.textContent = 'PDF';
      td.appendChild(a);
      tr.appendChild(td);
      cuerpo.appendChild(tr);
    });
  }

  async function refrescar(raiz) {
    const Http = w.Sintel.Core.Http;
    const lista = await Http.get(API);
    if (!lista.ok) { estado(raiz, 'error', mensajeError(lista)); return; }
    const filas = Array.isArray(lista.data) ? lista.data : (lista.data.results || []);
    let detalle = null;
    if (filas.length) {
      const vigente = filas.find((c) => c.vigente) || filas[0];
      const r = await Http.get(API + vigente.uuid + '/');
      detalle = r.ok ? r.data : vigente;
    }
    pintarVigente(raiz, detalle);
    pintarHistorial(raiz, filas);
    const al = await Http.get(API + 'alineacion/');
    if (al.ok) {
      pintarAlineacion(raiz, al.data);
      pintarDocumentos(raiz, al.data.documentos);
    }
    if (detalle) {
      const c = await Http.get(API + detalle.uuid + '/cambios/');
      if (c.ok) pintarCambios(raiz, c.data);
    }
  }

  /** Lista "campo: antes → después" (textContent). `vacio` es el texto si no hay cambios. */
  function pintarLista(ul, cambios) {
    ul.replaceChildren();
    cambios.forEach((c) => {
      const li = el('li');
      li.appendChild(el('strong', null, c.etiqueta + ': '));
      li.appendChild(el('span', 'text-muted', c.antes));
      li.appendChild(el('span', null, ' → '));
      li.appendChild(el('span', null, c.despues));
      ul.appendChild(li);
    });
  }

  /** Qué cambiaría en la empresa al aplicar el certificado vigente y qué cambió frente al anterior. */
  function pintarCambios(raiz, data) {
    const caja = q(raiz, 'cambios');
    if (!caja) return;
    const prop = data.propuestos || [];
    const ant = (data.vs_anterior || {}).cambios || [];
    q(raiz, 'cambios-titulo').textContent = prop.length
      ? 'Esto cambiaría en la empresa al aplicar este certificado (' + prop.length + ')'
      : 'La empresa ya tiene los datos de este certificado.';
    pintarLista(q(raiz, 'cambios-lista'), prop);
    const tituloAnt = q(raiz, 'anterior-titulo');
    tituloAnt.classList.toggle('d-none', !ant.length);
    pintarLista(q(raiz, 'anterior-lista'), ant);
    caja.classList.remove('d-none');
  }

  /** Tarjetas de los dos documentos que cambian: el RUT (DIAN) y el certificado de la matrícula. */
  function pintarDocumentos(raiz, docs) {
    const caja = q(raiz, 'docs');
    if (!caja || !docs) return;
    caja.classList.remove('d-none');
    const rut = docs.rut || {};
    q(raiz, 'rut-estado').textContent = rut.cargado
      ? 'Cargado el ' + fecha((rut.verificado_en || '').slice(0, 10)) + ' (hace ' + rut.dias + ' días)'
        + (rut.numero_formulario ? ' · formulario ' + rut.numero_formulario : '')
      : 'Aún no se ha cargado el RUT.';
    const ul = q(raiz, 'rut-archivos');
    ul.replaceChildren();
    (rut.archivos || []).forEach((a) => {
      const li = el('li');
      const enlace = el('a');
      enlace.href = a.descarga;
      enlace.target = '_blank';
      enlace.rel = 'noopener';
      enlace.textContent = 'RUT del ' + fecha((a.fecha || '').slice(0, 10)) + ' (PDF)';
      li.appendChild(enlace);
      ul.appendChild(li);
    });
    const cert = docs.certificado;
    q(raiz, 'matricula-estado').textContent = cert
      ? 'Certificado del ' + fecha(cert.fecha_expedicion) + ' (' + cert.dias + ' días)'
        + (cert.ultimo_anio_renovado ? ' · matrícula renovada ' + cert.ultimo_anio_renovado : '')
        + (cert.cambios_pendientes ? ' · ' + cert.cambios_pendientes + ' cambio(s) sin aplicar' : ' · aplicado a la empresa')
      : 'Aún no se ha subido el certificado.';
  }

  async function subir(raiz) {
    const input = q(raiz, 'archivo');
    const boton = q(raiz, 'subir');
    const archivo = input.files[0];
    if (!archivo) return;
    if (archivo.size > 10 * 1024 * 1024) { estado(raiz, 'error', 'El PDF supera los 10 MB.'); return; }
    boton.disabled = true;
    estado(raiz, 'progreso', 'Subiendo y leyendo el certificado…');
    const fd = new FormData();
    fd.append('archivo', archivo);
    const r = await w.Sintel.Core.Http.upload('POST', API, fd);
    boton.disabled = false;
    if (!r.ok) { estado(raiz, 'error', mensajeError(r)); return; }
    input.value = '';
    boton.disabled = true;
    estado(raiz, 'ok', r.status === 201
      ? 'Certificado guardado. Revisa la alineación y aplícalo a la empresa.'
      : 'Ese certificado ya estaba guardado.');
    d.querySelectorAll('[data-cert-root]').forEach(refrescar);
  }

  async function aplicar(raiz) {
    const uuid = raiz.dataset.certUuid;
    if (!uuid) return;
    estado(raiz, 'progreso', 'Aplicando los datos a la empresa…');
    const r = await w.Sintel.Core.Http.request('POST', API + uuid + '/aplicar/');
    if (!r.ok) { estado(raiz, 'error', mensajeError(r)); return; }
    const n = (r.data.cambios || []).length;
    const cuales = (r.data.cambios || []).map((c) => CAMPOS_APLICADOS[c.campo] || c.campo).join(', ');
    estado(raiz, 'ok', n ? 'Datos aplicados (' + cuales + '). Cierra y vuelve a abrir la empresa para verlos.' : 'La empresa ya tenía estos datos.');
    d.body.dispatchEvent(new CustomEvent('empresa-updated'));
    d.querySelectorAll('[data-cert-root]').forEach(refrescar);
  }

  function iniciar(raiz) {
    if (raiz.dataset.certListo) return;
    raiz.dataset.certListo = '1';
    const input = q(raiz, 'archivo');
    const boton = q(raiz, 'subir');
    if (input && boton) {
      input.addEventListener('change', () => { boton.disabled = !input.files.length; estado(raiz, null); });
      boton.addEventListener('click', () => subir(raiz));
    }
    const ap = q(raiz, 'aplicar');
    if (ap) ap.addEventListener('click', () => aplicar(raiz));
    // Actualizar el RUT: se abre "Editar empresa", donde "Leer RUT" muestra que cambia antes de guardar.
    const rutBtn = q(raiz, 'rut-actualizar');
    if (rutBtn) rutBtn.addEventListener('click', () => { const b = d.getElementById('btn-empresa-editar'); if (b) b.click(); });
    // Actualizar la matricula: se sube el certificado nuevo (queda como el vigente).
    const matBtn = q(raiz, 'matricula-actualizar');
    if (matBtn && input) matBtn.addEventListener('click', () => { if (input.scrollIntoView) input.scrollIntoView({ block: 'center' }); input.click(); });
    refrescar(raiz);
  }

  function buscar(nodo) {
    (nodo.matches && nodo.matches('[data-cert-root]') ? [nodo] : []).concat(
      Array.from((nodo.querySelectorAll ? nodo.querySelectorAll('[data-cert-root]') : []))).forEach(iniciar);
  }

  // El formulario "Editar empresa" se inyecta dinamicamente: se observa el DOM para iniciar cada raiz que aparezca.
  new MutationObserver((muts) => muts.forEach((m) => m.addedNodes.forEach((n) => n.nodeType === 1 && buscar(n))))
    .observe(d.documentElement, { childList: true, subtree: true });
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', () => buscar(d.body));
  else buscar(d.body);

  w.Sintel.Empresa.Certificado = { refrescar };
})(window, document);
