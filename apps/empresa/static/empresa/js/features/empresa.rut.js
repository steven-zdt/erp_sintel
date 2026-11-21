/**
 * Feature: "Cargar RUT" en el formulario de la empresa central + avance de la sincronizacion.
 *
 * La subida, el sondeo, los errores y el panel de revision viven en el cliente compartido
 * (core/js/common/rut-digest.client.js), igual que en Clientes y Proveedores. Aqui solo esta lo propio de la Empresa:
 *   1. como se rellena el formulario con la `sugerencia_empresa` del servidor;
 *   2. como se arma POST /empresas/desde-rut/ (sobrescribir = ya existe la empresa);
 *   3. el panel de avance de la sincronizacion posterior (sede principal, catalogos contables, auditoria de facturas
 *      en paralelo, y la alineacion de cada modulo): se consulta GET /empresas/sincronizacion/<id>/ hasta que termina.
 * Texto del documento o del servidor: siempre value/textContent, nunca innerHTML.
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Empresa = w.Sintel.Empresa || {};
  if (!w.Sintel.RutDigest) {
    console.error('[empresa.rut] Sintel.RutDigest no esta disponible (core/js/common/rut-digest.client.js).');
    return;
  }

  const OFFCANVAS = '#offcanvas-empresa';
  const URL_DESDE_RUT = '/api/v1/empresas/desde-rut/';
  const URL_SYNC = '/api/v1/empresas/sincronizacion/';
  const SYNC_POLL_MS = 1500;
  const SYNC_MAX_MS = 3 * 60 * 1000;

  const TEXTO = [
    'razon_social', 'direccion', 'ciudad', 'departamento', 'codigo_postal', 'telefono', 'telefono_alterno',
    'email', 'email_contacto', 'ciiu_principal', 'ciiu_secundario', 'otras_actividades_ciiu',
    'nombre_comercial', 'sigla', 'tipo_persona', 'pais', 'codigo_municipio', 'direccion_seccional',
    'fecha_inicio_actividad', 'responsabilidades_rut', 'representante_legal_nombre',
    'representante_legal_tipo_documento', 'representante_legal_documento', 'representante_legal_desde',
    'numero_formulario_rut',
  ];
  const BOOLEANOS = ['responsable_iva', 'gran_contribuyente', 'autoretenedor', 'es_retenedor'];
  // Campos que viajan como "ajustes" al guardar (NIT y DV salen del RUT, no del formulario).
  const AJUSTES = [...TEXTO, 'regimen_tributario', 'website', 'moneda', ...BOOLEANOS];
  // Ruta del dato en el resultado -> campo del formulario (para resaltar lo que requiere revision).
  const RUTA_A_CAMPO = {
    'identificacion.nit': 'nit',
    'identificacion.razon_social': 'razon_social',
    'ubicacion.correo_electronico': 'email',
    'ubicacion.telefono_1': 'telefono',
    'ubicacion.telefono_2': 'telefono_alterno',
    'ubicacion.direccion_principal': 'direccion',
    'ubicacion.ciudad': 'ciudad',
    'ubicacion.codigo_postal': 'codigo_postal',
    'ubicacion.codigo_municipio': 'codigo_municipio',
    'identificacion.nombre_comercial': 'nombre_comercial',
    'identificacion.sigla': 'sigla',
    'actividades_economicas.principal.fecha_inicio': 'fecha_inicio_actividad',
    'representantes.0.numero_identificacion': 'representante_legal_documento',
    'representantes.0.fecha_inicio': 'representante_legal_desde',
    'actividades_economicas.principal.ciiu': 'ciiu_principal',
    'actividades_economicas.secundaria.ciiu': 'ciiu_secundario',
  };

  let actual = null; // {datos, sugerencia, estado} mientras haya un RUT cargado

  const q = (sel) => d.querySelector(sel);
  const campo = (nombre) => q('#empresa-' + nombre);
  const existeEmpresa = () => !!((q('#empresa-id') || {}).value);

  function poner(nombre, valor) {
    const el = campo(nombre);
    if (!el || valor === undefined || valor === null) return;
    el.value = valor;
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function marcarRevisar(nombre) {
    const el = campo(nombre);
    if (!el) return;
    el.classList.add('erp-rut-revisar');
    el.setAttribute('title', 'Revisa este dato: la lectura del RUT tuvo poca confianza.');
  }

  function limpiarMarcas() {
    d.querySelectorAll('#form-empresa .erp-rut-revisar').forEach((el) => {
      el.classList.remove('erp-rut-revisar');
      el.removeAttribute('title');
    });
  }

  function bloquearIdentificacion(bloquear) {
    ['nit', 'dv'].forEach((n) => { const el = campo(n); if (el) el.readOnly = bloquear; });
  }

  function aplicar(res) {
    limpiarMarcas();
    const sug = res.sugerencia_empresa;
    if (!sug || !sug.empresa) return null;
    const e = sug.empresa;
    const nitAnterior = ((campo('nit') || {}).value || '').trim();
    poner('nit', e.nit);
    poner('dv', e.dv);
    TEXTO.forEach((n) => poner(n, e[n]));
    poner('regimen_tributario', e.regimen_tributario);
    BOOLEANOS.forEach((n) => { const el = campo(n); if (el) el.checked = !!e[n]; });
    bloquearIdentificacion(true);
    const baja = ((res.datos.validaciones || {}).campos_con_confianza_baja) || [];
    baja.forEach((ruta) => RUTA_A_CAMPO[ruta] && marcarRevisar(RUTA_A_CAMPO[ruta]));

    actual = { datos: res.datos, sugerencia: sug, estado: res.estado_digest, archivoRutUuid: res.archivo_rut_uuid || null };
    const avisos = [];
    if (existeEmpresa()) {
      mostrarCambios(res.datos);
      avisos.push('La empresa ya está registrada: al guardar se actualizará con los datos de este RUT.');
      if (nitAnterior && nitAnterior !== e.nit) {
        avisos.push('El NIT cambia de ' + nitAnterior + ' a ' + e.nit + ': la sincronización revisará la naturaleza de las facturas.');
      }
    }
    const nit = e.nit + (sug.dv !== null && sug.dv !== undefined ? '-' + sug.dv : '');
    return { titulo: e.razon_social, detalle: 'NIT ' + nit + (sug.ciiu_principal ? ' · CIIU ' + sug.ciiu_principal : ''), avisos };
  }

  /**
   * Actualizar el RUT: lista en el panel de revisión que cambiaría en la empresa (POST /empresas/rut-cambios/, no guarda
   * nada) para que el usuario vea el efecto antes de guardar. Llega después de pintar el panel y se agrega a sus avisos.
   */
  function mostrarCambios(datos) {
    w.Sintel.Core.Http.post('/api/v1/empresas/rut-cambios/', { datos }).then((r) => {
      const ul = d.querySelector(OFFCANVAS + ' #rut-avisos');
      if (!r.ok || !ul) return;
      const cambios = (r.data && r.data.cambios) || [];
      // Efecto en los recibos DIAN (F-2593/F-350): primero, porque cambia lo que se declara.
      ((r.data && r.data.avisos_tributarios) || []).forEach((a) => {
        const li = d.createElement('li');
        li.className = 'text-danger';
        li.textContent = 'DIAN · ' + a.titulo + '. ' + a.detalle;
        ul.appendChild(li);
      });
      const cab = d.createElement('li');
      cab.className = 'fw-semibold';
      cab.textContent = cambios.length
        ? 'Cambios respecto a lo registrado (' + cambios.length + '):'
        : 'No hay cambios respecto a lo registrado.';
      ul.appendChild(cab);
      cambios.slice(0, 12).forEach((c) => {
        const li = d.createElement('li');
        li.textContent = c.etiqueta + ': ' + c.antes + ' → ' + c.despues;
        ul.appendChild(li);
      });
      if (cambios.length > 12) {
        const mas = d.createElement('li');
        mas.textContent = 'y ' + (cambios.length - 12) + ' más.';
        ul.appendChild(mas);
      }
    });
  }

  function quitar() {
    actual = null;
    limpiarMarcas();
    bloquearIdentificacion(false);
  }

  /** Valores actuales del formulario para los campos ajustables (lo que el usuario dejo tras revisar). */
  function valoresFormulario() {
    const ajustes = {};
    AJUSTES.forEach((k) => {
      const el = campo(k);
      if (!el) return;
      ajustes[k] = el.type === 'checkbox' ? el.checked : (el.value || '').trim();
    });
    return ajustes;
  }

  /** Cuerpo de POST /empresas/desde-rut/ con el RUT completo y las correcciones del usuario. */
  function construirPeticion() {
    return {
      datos: actual.datos,
      archivo_rut_uuid: actual.archivoRutUuid,
      sobrescribir: existeEmpresa(),
      ajustes: valoresFormulario(),
      sincronizar: true,
    };
  }

  async function enviar() {
    return w.Sintel.Core.Http.post(URL_DESDE_RUT, construirPeticion());
  }

  /** Mensajes legibles para los errores propios de /desde-rut/ (UIManager.handleError espera `detail`). */
  function traducirError(res) {
    const e = res && res.data;
    if (!e || !e.codigo) return res;
    const plano = (v) => (Array.isArray(v) ? v.map(plano).join(' | ') : v && typeof v === 'object'
      ? Object.entries(v).map(([k, x]) => k + ': ' + plano(x)).join('; ') : String(v || ''));
    if (e.codigo === 'empresa_existente') {
      return { ...res, data: { detail: 'La empresa ya está registrada (' + (e.razon_social || '') + ', NIT ' + (e.nit || '') + '). Cierra y abre el formulario para actualizarla.' } };
    }
    if (e.codigo === 'datos_invalidos') {
      return { ...res, data: { detail: (e.mensaje || 'El RUT no es válido') + ': ' + plano(e.detalle) } };
    }
    return res;
  }

  // ------------------------------------------------------------------ avance de la sincronizacion

  const ICONOS = {
    PENDIENTE: ['bi-circle', 'text-muted', 'En espera'],
    EJECUTANDO: ['bi-arrow-repeat', 'text-primary', 'En curso'],
    OK: ['bi-check-circle-fill', 'text-success', 'Listo'],
    AVISO: ['bi-exclamation-triangle-fill', 'text-warning', 'Revisar'],
    ERROR: ['bi-x-circle-fill', 'text-danger', 'Falló'],
    OMITIDO: ['bi-dash-circle', 'text-muted', 'Omitido'],
  };

  function icono(estado) {
    const [clase, color, etiqueta] = ICONOS[estado] || ICONOS.PENDIENTE;
    const i = d.createElement('i');
    i.className = 'bi ' + clase + ' ' + color + (estado === 'EJECUTANDO' ? ' erp-sync__giro' : '');
    i.setAttribute('role', 'img');
    i.setAttribute('aria-label', etiqueta);
    return i;
  }

  function filaPaso(p) {
    const li = d.createElement('li');
    li.className = 'erp-sync__paso erp-sync__paso--' + String(p.estado || '').toLowerCase();
    const cab = d.createElement('div');
    cab.className = 'erp-sync__linea';
    const nombre = d.createElement('strong');
    nombre.textContent = p.nombre;
    cab.append(icono(p.estado), nombre);
    li.appendChild(cab);
    if (p.detalle) {
      const t = d.createElement('div');
      t.className = 'erp-sync__detalle';
      t.textContent = p.detalle;
      li.appendChild(t);
    }
    if ((p.items || []).length) {
      const ul = d.createElement('ul');
      ul.className = 'erp-sync__items list-unstyled';
      p.items.forEach((it) => {
        const f = d.createElement('li');
        const m = d.createElement('span');
        m.className = 'fw-semibold';
        m.textContent = it.modulo + ': ';
        f.append(icono(it.estado), d.createTextNode(' '), m, d.createTextNode(it.detalle));
        ul.appendChild(f);
      });
      li.appendChild(ul);
    }
    return li;
  }

  function pintarSync(estado) {
    const lista = q('#empresa-sync-pasos');
    if (!lista) return;
    lista.replaceChildren(...estado.pasos.map(filaPaso));
  }

  function cerrarSync(estado, mensaje) {
    const spinner = q('#empresa-sync-spinner');
    const ok = q('#empresa-sync-icono');
    if (spinner) spinner.classList.add('d-none');
    if (ok) {
      const hayAviso = estado && estado.pasos.some((p) => p.estado === 'AVISO');
      ok.className = 'bi ' + (estado && estado.ok === false ? 'bi-x-circle-fill text-danger'
        : hayAviso ? 'bi-exclamation-triangle-fill text-warning' : 'bi-check-circle-fill text-success');
    }
    const resumen = q('#empresa-sync-resumen');
    if (resumen) resumen.textContent = mensaje;
    const acciones = q('#empresa-sync-acciones');
    if (acciones) acciones.classList.remove('d-none');
  }

  const dormir = (ms) => new Promise((r) => setTimeout(r, ms));

  /** Muestra el panel y lo actualiza hasta que la sincronizacion termina. Devuelve el estado final (o null). */
  async function seguirSincronizacion(inicial) {
    const panel = q('#empresa-sync');
    if (!panel || !inicial) return null;
    panel.classList.remove('d-none');
    const titulo = q('#empresa-sync-titulo');
    if (titulo) titulo.textContent = 'Sincronizando los módulos con la empresa…';
    pintarSync(inicial);
    panel.scrollIntoView({ block: 'nearest' });
    const inicio = Date.now();
    let estado = inicial;
    while (Date.now() - inicio < SYNC_MAX_MS) {
      await dormir(SYNC_POLL_MS);
      const r = await w.Sintel.Core.Http.get(URL_SYNC + inicial.id + '/');
      if (r.status === 404) { cerrarSync(null, 'La sincronización expiró; revisa el estado de los módulos.'); return null; }
      if (!r.ok || !r.data) continue;
      estado = r.data;
      pintarSync(estado);
      if (estado.estado === 'TERMINADA') break;
    }
    if (estado.estado !== 'TERMINADA') {
      cerrarSync(estado, 'La sincronización sigue en curso en el servidor; puedes cerrar este panel.');
      return estado;
    }
    const avisos = estado.pasos.filter((p) => p.estado === 'AVISO').length;
    const fallos = estado.pasos.filter((p) => p.estado === 'ERROR').length;
    if (titulo) titulo.textContent = fallos ? 'Sincronización con errores' : avisos ? 'Sincronización lista, con avisos' : 'Todos los módulos están alineados';
    const mensaje = fallos ? fallos + ' paso(s) fallaron: revisa el detalle.'
      : avisos ? avisos + ' paso(s) necesitan revisión.' : 'La empresa quedó registrada y sincronizada.';
    cerrarSync(estado, mensaje);
    const fb = w.SintelFeedback;
    if (fb) (fallos ? fb.error : avisos ? fb.warning : fb.success).call(fb, mensaje);
    return estado;
  }

  w.Sintel.RutDigest.montar({ offcanvas: OFFCANVAS, aplicar, quitar });
  w.Sintel.Empresa.Rut = { activo: () => actual !== null, enviar, construirPeticion, traducirError, quitar, seguirSincronizacion };
})(window, document);
