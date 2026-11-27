/**
 * Feature: "Cargar RUT" en el formulario de nuevo proveedor.
 *
 * La subida, el sondeo, los errores y el panel de revision viven en el cliente compartido
 * (core/js/common/rut-digest.client.js). Aqui solo esta lo propio de Proveedores: como se rellena el formulario con la
 * `sugerencia_proveedor` del servidor (las reglas fiscales las calcula el servidor) y como se arma la peticion de
 * guardado (POST /proveedores/desde-rut/). Texto del documento: siempre value/textContent, nunca innerHTML.
 */
(function (w, d) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Proveedores = w.Sintel.Proveedores || {};
  if (!w.Sintel.RutDigest) {
    console.error('[proveedores.rut] Sintel.RutDigest no esta disponible (core/js/common/rut-digest.client.js).');
    return;
  }

  const OFFCANVAS = '#offcanvas-proveedor';
  const TEXTO = [
    'razon_social', 'nombre_comercial', 'actividad_economica_ciiu', 'ciiu_secundario', 'otras_actividades_ciiu',
    'email_contacto', 'telefono_contacto', 'telefono_alterno', 'direccion', 'ciudad', 'departamento', 'codigo_postal',
  ];
  const BOOLEANOS = ['responsable_iva', 'gran_contribuyente', 'autoretenedor', 'es_retenedor'];
  // Campos del proveedor que viajan como "ajustes" al guardar (NIT y DV salen del RUT, no del formulario).
  const AJUSTES = [
    'tipo_persona', 'razon_social', 'nombre_comercial', 'regimen_tributario', 'actividad_economica_ciiu',
    'responsable_iva', 'gran_contribuyente', 'autoretenedor', 'es_retenedor', 'aplica_retefuente',
    'retefuente_porcentaje', 'aplica_reteica', 'reteica_porcentaje', 'aplica_reteiva', 'reteiva_porcentaje',
    'ciiu_secundario', 'otras_actividades_ciiu', 'email_contacto', 'telefono_contacto', 'telefono_alterno', 'direccion',
    'ciudad', 'departamento', 'codigo_postal', 'plazo_pago_dias', 'banco',
    'tipo_cuenta', 'numero_cuenta', 'cuenta_gasto_predeterminada', 'activo', 'observaciones',
  ];
  const RUTA_A_CAMPO = {
    'identificacion.nit': 'numero_documento',
    'identificacion.razon_social': 'razon_social',
    'identificacion.nombre_comercial': 'nombre_comercial',
    'ubicacion.correo_electronico': 'email_contacto',
    'ubicacion.telefono_1': 'telefono_contacto',
    'ubicacion.direccion_principal': 'direccion',
    'ubicacion.ciudad': 'ciudad',
    'ubicacion.telefono_2': 'telefono_alterno',
    'ubicacion.codigo_postal': 'codigo_postal',
    'actividades_economicas.principal.ciiu': 'actividad_economica_ciiu',
    'actividades_economicas.secundaria.ciiu': 'ciiu_secundario',
  };

  let actual = null; // {datos, sugerencia, estado} mientras haya un RUT cargado

  const q = (sel) => d.querySelector(sel);
  const campo = (nombre) => q('#proveedor-' + nombre);

  function poner(el, valor, evento) {
    if (!el || valor === undefined || valor === null) return;
    el.value = valor;
    el.dispatchEvent(new Event(evento || 'input', { bubbles: true }));
  }

  function marcarRevisar(nombre) {
    const el = campo(nombre);
    if (!el) return;
    el.classList.add('erp-rut-revisar');
    el.setAttribute('title', 'Revisa este dato: la lectura del RUT tuvo poca confianza.');
  }

  function limpiarMarcas() {
    d.querySelectorAll('#form-proveedor .erp-rut-revisar').forEach((el) => {
      el.classList.remove('erp-rut-revisar');
      el.removeAttribute('title');
    });
  }

  function bloquearIdentificacion(bloquear) {
    ['numero_documento', 'digito_verificacion'].forEach((n) => { const el = campo(n); if (el) el.readOnly = bloquear; });
    const tipo = campo('tipo_documento');
    if (tipo) tipo.disabled = bloquear;
  }

  /** Rellena el panel del representante legal (JURIDICA) o su documento (NATURAL). Devuelve true si lo precargo. */
  function precargarRepresentante(sug) {
    const prov = sug.proveedor;
    if (prov.tipo_persona === 'NATURAL') {
      poner(q('#representante-natural-tipo_documento'), 'CC', 'change');
      poner(q('#representante-natural-numero_documento'), prov.numero_documento);
      return false;
    }
    const rep = sug.representante;
    if (!rep) return false;
    poner(q('#representante-juridica-tipo_documento'), rep.tipo_documento, 'change');
    poner(q('#representante-juridica-numero_documento'), rep.numero_documento);
    poner(q('#representante-juridica-nombre_completo'), rep.nombre_completo);
    poner(q('#representante-juridica-email_contacto'), rep.email_contacto);
    poner(q('#representante-juridica-telefono_contacto'), rep.telefono_contacto);
    poner(q('#representante-juridica-cargo'), rep.cargo);
    const correo = q('#representante-juridica-email_contacto');
    if (correo) correo.setAttribute('title', 'El RUT no trae el correo del representante: se puso el de la empresa. Cámbialo si hace falta.');
    return true;
  }

  function aplicar(res) {
    limpiarMarcas();
    const sug = res.sugerencia_proveedor;
    if (!sug || !sug.proveedor) return null;
    const p = sug.proveedor;
    poner(campo('tipo_persona'), p.tipo_persona, 'change'); // alterna el panel NATURAL/JURIDICA del representante
    poner(campo('tipo_documento'), p.tipo_documento, 'change');
    poner(campo('numero_documento'), p.numero_documento);
    poner(campo('digito_verificacion'), p.digito_verificacion);
    poner(campo('regimen_tributario'), p.regimen_tributario, 'change');
    TEXTO.forEach((n) => poner(campo(n), p[n]));
    BOOLEANOS.forEach((n) => {
      const el = campo(n);
      if (!el) return;
      el.checked = !!p[n];
      el.dispatchEvent(new Event('change', { bubbles: true })); // es_retenedor muestra u oculta las retenciones
    });
    const conRepresentante = precargarRepresentante(sug);
    bloquearIdentificacion(true);
    const baja = ((res.datos.validaciones || {}).campos_con_confianza_baja) || [];
    baja.forEach((ruta) => RUTA_A_CAMPO[ruta] && marcarRevisar(RUTA_A_CAMPO[ruta]));

    actual = { datos: res.datos, sugerencia: sug, estado: res.estado_digest, archivoRutUuid: res.archivo_rut_uuid || null };
    const avisos = [];
    if (p.tipo_persona === 'JURIDICA' && !conRepresentante) {
      avisos.push('El RUT no trae el número de documento del representante legal: complétalo en la sección «Representante legal».');
    } else if (conRepresentante) {
      avisos.push('Se precargó el representante legal: confirma su correo.');
    }
    const nit = p.numero_documento + (sug.dv !== null && sug.dv !== undefined ? '-' + sug.dv : '');
    return { titulo: p.razon_social, detalle: 'NIT ' + nit + (sug.ciiu_principal ? ' · CIIU ' + sug.ciiu_principal : ''), avisos };
  }

  function quitar() {
    actual = null;
    limpiarMarcas();
    bloquearIdentificacion(false);
  }

  /**
   * Cuerpo de POST /proveedores/desde-rut/ a partir de lo que el usuario dejo en el formulario.
   * `payload` es lo que arma proveedores_form.js (buildPayload + representante).
   */
  function construirPeticion(payload) {
    const ajustes = {};
    AJUSTES.forEach((k) => { if (payload[k] !== undefined) ajustes[k] = payload[k]; });
    const cuerpo = { datos: actual.datos, archivo_rut_uuid: actual.archivoRutUuid, sobrescribir: false, ajustes };
    if (payload.representante) cuerpo.representante = payload.representante;
    return cuerpo;
  }

  /** Mensajes legibles para los errores propios de /desde-rut/ (UIManager.handleError espera `detail`). */
  function traducirError(res) {
    const e = res && res.data;
    if (!e || !e.codigo) return res;
    const plano = (v) => (Array.isArray(v) ? v.map(plano).join(' | ') : v && typeof v === 'object'
      ? Object.entries(v).map(([k, x]) => k + ': ' + plano(x)).join('; ') : String(v || ''));
    if (e.codigo === 'proveedor_existente') {
      return { ...res, data: { detail: 'Ya existe un proveedor con este NIT: ' + (e.razon_social || '') + '. Búscalo en la lista en lugar de crearlo de nuevo.' } };
    }
    if (e.codigo === 'datos_invalidos') {
      return { ...res, data: { detail: (e.mensaje || 'El RUT no es válido') + ': ' + plano(e.detalle) } };
    }
    return res;
  }

  w.Sintel.RutDigest.montar({ offcanvas: OFFCANVAS, aplicar, quitar });
  w.Sintel.Proveedores.Rut = { activo: () => actual !== null, construirPeticion, traducirError, quitar };
})(window, document);
