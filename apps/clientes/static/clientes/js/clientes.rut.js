/**
 * Feature: "Cargar RUT" en el formulario de nuevo cliente.
 *
 * La subida, el sondeo, los errores y el panel de revision viven en el cliente compartido
 * (core/js/common/rut-digest.client.js). Aqui solo esta lo propio de Clientes: como se rellena el formulario con la
 * `sugerencia_cliente` del servidor (las reglas fiscales las calcula el servidor, no esto) y como se arma la peticion de
 * guardado (POST /clientes/desde-rut/). Texto del documento: siempre value/textContent, nunca innerHTML.
 */
(function (w, d) {
    'use strict';

    w.AppCliente = w.AppCliente || {};
    if (!w.Sintel || !w.Sintel.RutDigest) {
        console.error('[clientes.rut] Sintel.RutDigest no esta disponible (core/js/common/rut-digest.client.js).');
        return;
    }

    const OFFCANVAS = '#offcanvas-cliente';
    const CAMPOS_TEXTO = [
        'razon_social', 'nombre_comercial', 'email', 'telefono', 'telefono_alterno', 'direccion', 'ciudad', 'departamento',
        'codigo_postal', 'digito_verificacion', 'ciiu_principal', 'ciiu_secundario', 'otras_actividades_ciiu',
    ];
    const BOOLEANOS = ['responsable_iva', 'gran_contribuyente', 'autoretenedor'];
    // Campos del cliente que viajan como "ajustes" al guardar (el NIT sale del RUT, no del formulario).
    const AJUSTES = [
        'tipo_persona', 'razon_social', 'nombre_comercial', 'regimen_tributario', 'es_retenedor',
        'aplica_retefuente', 'retefuente_porcentaje', 'aplica_reteica', 'reteica_porcentaje',
        'aplica_reteiva', 'reteiva_porcentaje', 'email', 'telefono', 'telefono_alterno', 'direccion', 'ciudad',
        'departamento', 'codigo_postal', 'ciiu_principal', 'ciiu_secundario', 'otras_actividades_ciiu',
        'responsable_iva', 'gran_contribuyente', 'autoretenedor', 'observaciones', 'activo',
    ];
    // Ruta del dato en el resultado -> campo del formulario (para resaltar lo que requiere revision).
    const RUTA_A_CAMPO = {
        'identificacion.nit': 'numero_documento',
        'identificacion.razon_social': 'razon_social',
        'identificacion.nombre_comercial': 'nombre_comercial',
        'ubicacion.correo_electronico': 'email',
        'ubicacion.telefono_1': 'telefono',
        'ubicacion.direccion_principal': 'direccion',
        'ubicacion.ciudad': 'ciudad',
        'ubicacion.telefono_2': 'telefono_alterno',
        'ubicacion.codigo_postal': 'codigo_postal',
        'actividades_economicas.principal.ciiu': 'ciiu_principal',
    };

    const q = (sel) => d.querySelector(sel);
    const campo = (nombre) => q('#cliente-' + nombre);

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
        d.querySelectorAll('#form-cliente .erp-rut-revisar').forEach((el) => {
            el.classList.remove('erp-rut-revisar');
            el.removeAttribute('title');
        });
    }

    function bloquearIdentificacion(bloquear) {
        ['numero_documento', 'digito_verificacion', 'tipo_documento'].forEach((n) => {
            const el = campo(n);
            if (!el) return;
            if (el.tagName === 'SELECT') el.disabled = bloquear;
            else el.readOnly = bloquear;
        });
    }

    function precargarRepresentante(contacto) {
        const cont = q('#contenedor-contactos');
        if (!contacto || !cont) return false;
        let fila = cont.querySelector('.contacto-item');
        const vacia = !fila || !(fila.querySelector('.contacto-nombre').value || '').trim();
        if (!vacia) return false; // no pisamos lo que el usuario ya escribio
        if (!fila) { w.ClienteUtils.agregarContacto('#contenedor-contactos'); fila = cont.querySelector('.contacto-item'); }
        fila.querySelector('.contacto-nombre').value = contacto.nombre_completo || '';
        fila.querySelector('.contacto-cargo').value = contacto.cargo || '';
        fila.querySelector('.contacto-email').value = contacto.email || '';
        fila.querySelector('.contacto-telefono').value = contacto.telefono || '';
        fila.querySelector('.contacto-principal').checked = !!contacto.is_principal;
        fila.querySelector('.contacto-representante-legal').checked = !!contacto.es_representante_legal;
        fila.querySelector('.contacto-email').setAttribute('title',
            'El RUT no trae el correo del representante: se puso el de la empresa. Cámbialo si hace falta.');
        return true;
    }

    function aplicar(res) {
        limpiarMarcas();
        const sug = res.sugerencia_cliente;
        if (!sug || !sug.cliente) return null;
        const c = sug.cliente;
        poner('tipo_persona', c.tipo_persona);
        poner('tipo_documento', c.tipo_documento);
        poner('numero_documento', c.numero_documento);
        poner('regimen_tributario', c.regimen_tributario);
        CAMPOS_TEXTO.forEach((n) => poner(n, c[n]));
        BOOLEANOS.forEach((n) => { const el = campo(n); if (el) el.checked = !!c[n]; });
        const actividad = q('#cliente-actividad'); // la seccion de actividad queda abierta con lo leido
        if (actividad && w.bootstrap && w.bootstrap.Collapse) w.bootstrap.Collapse.getOrCreateInstance(actividad, { toggle: false }).show();
        const retenedor = campo('es_retenedor');
        if (retenedor) {
            retenedor.checked = !!c.es_retenedor;
            retenedor.dispatchEvent(new Event('change', { bubbles: true })); // muestra u oculta las retenciones
        }
        const representante = precargarRepresentante(sug.contacto_representante);
        bloquearIdentificacion(true);
        const baja = ((res.datos.validaciones || {}).campos_con_confianza_baja) || [];
        baja.forEach((ruta) => RUTA_A_CAMPO[ruta] && marcarRevisar(RUTA_A_CAMPO[ruta]));

        w.AppCliente.rutDigest = { datos: res.datos, sugerencia: sug, estado: res.estado_digest, archivoRutUuid: res.archivo_rut_uuid || null };
        const nit = c.numero_documento + (sug.dv !== null && sug.dv !== undefined ? '-' + sug.dv : '');
        const avisos = representante ? ['Se agregó el representante legal como contacto: confirma su correo.'] : [];
        return { titulo: c.razon_social, detalle: 'NIT ' + nit + (sug.ciiu_principal ? ' · CIIU ' + sug.ciiu_principal : ''), avisos };
    }

    function quitar() {
        w.AppCliente.rutDigest = null;
        limpiarMarcas();
        bloquearIdentificacion(false);
    }

    /**
     * Arma el cuerpo de POST /clientes/desde-rut/ a partir de lo que el usuario dejo en el formulario.
     * Lo llama clientes.editor.js al guardar cuando hay un RUT cargado.
     */
    function construirPeticion(payload) {
        const ajustes = {};
        AJUSTES.forEach((k) => { if (payload[k] !== undefined) ajustes[k] = payload[k]; });
        return {
            datos: w.AppCliente.rutDigest.datos,
            archivo_rut_uuid: w.AppCliente.rutDigest.archivoRutUuid,
            sobrescribir: false,
            ajustes,
            contactos: payload.contactos || [],
            cuentas_bancarias: payload.cuentas_bancarias || [],
        };
    }

    w.AppCliente.rutDigest = null;
    w.Sintel.RutDigest.montar({ offcanvas: OFFCANVAS, aplicar, quitar });
    w.AppCliente.rut = { construirPeticion, quitar };
})(window, document);
