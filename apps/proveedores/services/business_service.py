"""
Business Service for Proveedores v3.5 - Business Logic & orchestration.
"""

import logging
import re
from decimal import Decimal

from django.apps import apps
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core.corte_saldos import es_anterior_o_igual_al_corte

from ..models import Proveedor, Representante
from .crud_service import ProveedorCRUDService, RepresentanteCRUDService
from .plantilla_service import GobernanzaProveedor, reglas_de_snapshot, resolver, snapshot
from .selectors import ProveedorSelector, RepresentanteSelector

logger = logging.getLogger(__name__)

# Campos del proveedor que el usuario puede corregir al crear/actualizar desde el RUT (revision en el formulario).
AJUSTES_DESDE_RUT = (
    "tipo_persona",
    "razon_social",
    "nombre_comercial",
    "regimen_tributario",
    "actividad_economica_ciiu",
    "responsable_iva",
    "gran_contribuyente",
    "autoretenedor",
    "es_retenedor",
    "aplica_retefuente",
    "retefuente_porcentaje",
    "aplica_reteica",
    "reteica_porcentaje",
    "aplica_reteiva",
    "reteiva_porcentaje",
    "email_contacto",
    "telefono_contacto",
    "direccion",
    "ciudad",
    "departamento",
    "codigo_postal",
    "telefono_alterno",
    "ciiu_secundario",
    "otras_actividades_ciiu",
    "plazo_pago_dias",
    "banco",
    "tipo_cuenta",
    "numero_cuenta",
    "cuenta_gasto_predeterminada",
    "activo",
    "observaciones",
)


def validar_cuenta_gasto_predeterminada(codigo: str | None) -> str:
    """Normaliza y valida el codigo PUC de la cuenta de gasto de un proveedor (vacio = sin cuenta).

    La cuenta debe existir, estar activa y ser auxiliar (nivel 6): si no, la contabilizacion de la siguiente
    compra fallaria o dejaria el gasto en una cuenta que no admite movimientos. Es el unico punto de verdad de
    la regla: lo usan el serializer de la API y el registro desde el RUT.
    """
    codigo = (codigo or "").strip()
    if not codigo:
        return ""
    # Import diferido: evita que el modulo de proveedores dependa de contabilidad al importarse.
    from apps.contabilidad.models import CuentaContable

    cuenta = (
        CuentaContable.objects.filter(codigo=codigo).values("activa", "nivel", "nombre").first()
    )
    if not cuenta:
        raise ValidationError(
            {
                "cuenta_gasto_predeterminada": [
                    f"La cuenta {codigo} no existe en el catalogo contable."
                ]
            }
        )
    if not cuenta["activa"]:
        raise ValidationError(
            {"cuenta_gasto_predeterminada": [f"La cuenta {codigo} esta inactiva."]}
        )
    if cuenta["nivel"] != 6:
        raise ValidationError(
            {
                "cuenta_gasto_predeterminada": [
                    f"La cuenta {codigo} ({cuenta['nombre']}) no es auxiliar: "
                    "solo las de nivel 6 reciben movimientos."
                ]
            }
        )
    return codigo


class ProveedorExistenteError(Exception):
    """Ya existe un proveedor con el NIT del RUT; el llamador decide si sobrescribe sus datos."""

    def __init__(self, proveedor: Proveedor) -> None:
        super().__init__(f"ya existe el proveedor {proveedor.numero_documento}")
        self.proveedor = proveedor


class ProveedorBusinessService:
    """
    Orchestration layer for Proveedor v3.5.
    Handles business rules, validations, financial calculations and complex flows.
    """

    def __init__(self):
        self.crud = ProveedorCRUDService()

    # ==============================================================================
    # 1. HELPERS & NORMALIZATION
    # ==============================================================================

    @staticmethod
    def normalize_document_number(value) -> str:
        """Normaliza documentos legales para emparejar XML importados."""
        if value is None:
            return ""
        raw = str(value).strip()
        return re.sub(r"[\s\.\-]", "", raw).upper()

    @staticmethod
    @transaction.atomic
    def resolver_o_crear_desde_factura_compra(
        emisor_nit: str,
        emisor_razon_social: str,
        emisor_email: str | None = None,
        emisor_telefono: str | None = None,
        emisor_direccion: str | None = None,
        emisor_actividad_ciiu: str | None = None,
    ):
        """Resuelve o crea el proveedor requerido por una factura de compra."""
        numero_documento = ProveedorBusinessService.normalize_document_number(emisor_nit)
        razon_social = str(emisor_razon_social or "").strip()

        if not numero_documento:
            raise ValidationError(
                {
                    "emisor_nit": "La factura de compra requiere NIT de emisor para vincular proveedor."
                }
            )
        if not razon_social:
            raise ValidationError(
                {
                    "emisor_razon_social": "La factura de compra requiere razon social de emisor para vincular proveedor."
                }
            )

        existing = ProveedorSelector.get_by_documento(
            tipo_documento="NIT",
            numero_documento=numero_documento,
        )
        if existing:
            return existing, False

        service = ProveedorBusinessService()
        proveedor = service.crear_proveedor(
            data={
                "tipo_persona": "JURIDICA",
                "tipo_documento": "NIT",
                "numero_documento": numero_documento,
                "razon_social": razon_social,
                "nombre_comercial": "",
                "regimen_tributario": "ORDINARIO",
                "actividad_economica_ciiu": str(emisor_actividad_ciiu or "").strip(),
                "email_contacto": str(emisor_email or "").strip(),
                "telefono_contacto": str(emisor_telefono or "").strip(),
                "direccion": str(emisor_direccion or "").strip(),
                "ciudad": "",
                "activo": True,
                "observaciones": "Creado automaticamente desde factura XML de compra.",
            },
            # RELEASE-CLOSE/PROVEEDORES-02: "todo Proveedor debe tener un
            # Representante" es una regla de la UI interactiva de creacion
            # (Fase 9/10 de la mision, "cuando el usuario crea un
            # proveedor..."). Este caller resuelve/crea un Proveedor de forma
            # automatica desde metadata fiscal de una Factura XML (sin
            # usuario ni representante disponibles en el documento) -- no
            # confundir con la creacion interactiva. Sin llamadores en vivo
            # hoy (verificado por grep repo-wide: solo el management command
            # backfill_proveedores_facturas_compra.py lo invoca), pero se
            # mantiene fail-open aqui para no romperlo.
            exigir_representante=False,
        )
        return proveedor, True

    @staticmethod
    def _get_contacto_proveedor_model():
        """Return ContactoProveedor model if it exists after refactors."""
        try:
            return apps.get_model("proveedores", "ContactoProveedor")
        except LookupError, ValueError:
            return None

    def _sanitize_retenciones(self, payload: dict, instancia=None) -> dict:
        """
        Zero Trust: Limpia flags y porcentajes de retención si el proveedor no es retenedor.

        Las retenciones se capturan en el proveedor (segun su RUT). Si el payload no trae
        ninguno de estos campos no se inyectan valores por defecto (reiniciaria los datos en
        cada edicion normal, ej. solo cambiar el email); lo que no llega se toma de la
        instancia.
        """
        from apps.contabilidad.services.retenciones_service import RetencionesService

        return RetencionesService.depurar_retenciones_tercero(payload, instancia)

    @staticmethod
    def _sincronizar_retenciones(proveedor, data: dict) -> None:
        """Refleja las retenciones del proveedor en Contabilidad (`ConfiguracionRetenciones`),
        que es lo que lee Gastos al procesar un documento soporte."""
        from apps.contabilidad.services.retenciones_service import RetencionesService

        if any(campo in data for campo in RetencionesService.CAMPOS_RETENCION_TERCERO):
            RetencionesService.sincronizar_configuracion_tercero(
                tercero=proveedor, tipo_tercero="PROVEEDOR", naturaleza="COMPRA"
            )

    # ==============================================================================
    # 2. CRUD ORCHESTRATION
    # ==============================================================================

    @staticmethod
    def _construir_payload_representante(
        representante_data: dict, usuario, tipo_persona: str
    ) -> dict:
        """
        Arma el payload final del Representante principal a crear junto con
        el Proveedor. Para NATURAL, precarga nombre/email/telefono/cargo
        desde el usuario real (Perfil + su User) cuando
        representante_data no los trae -- "no pedir datos que el sistema ya
        posee" (mandato de la mision). `numero_documento`/`tipo_documento`
        NUNCA se auto-rellenan: ni `User` ni `Perfil` tienen ese dato
        en el sistema hoy (verificado en apps/perfil/models.py) -- se
        exigen explicitos en el payload, ver crear_proveedor().
        """
        payload = dict(representante_data or {})
        payload.setdefault("tipo_documento", "CC")
        payload["es_principal"] = True

        if tipo_persona == "NATURAL" and usuario is not None:
            user_obj = getattr(usuario, "user", usuario)
            nombre = f"{getattr(user_obj, 'first_name', '') or ''} {getattr(user_obj, 'last_name', '') or ''}".strip()
            payload.setdefault(
                "nombre_completo", nombre or getattr(user_obj, "email", "") or "Representante"
            )
            payload.setdefault("email_contacto", getattr(user_obj, "email", "") or "")
            payload.setdefault(
                "telefono_contacto", getattr(usuario, "telefono_corporativo", "") or ""
            )
            payload.setdefault("cargo", getattr(usuario, "cargo", "") or "Representante Legal")

        return payload

    @transaction.atomic
    def crear_proveedor(
        self, data, representante_data=None, usuario=None, exigir_representante=True
    ):
        """
        Orquesta la creación de un proveedor con validaciones.

        representante_data / usuario (parametros nuevos, opcionales):
        permiten crear el Proveedor + su primer Representante en la MISMA
        transaccion atomica -- Regla de Oro de la mision Proveedores: "todo
        Proveedor debe tener al menos un Representante".
          - tipo_persona=JURIDICA: representante_data es obligatorio (numero_
            documento + nombre_completo como minimo) -- si falta, se rechaza
            ANTES de tocar la BD, nunca queda un Proveedor huerfano sin
            representante.
          - tipo_persona=NATURAL: se autogenera el representante principal
            usando datos reales del usuario que crea el proveedor
            (`usuario`, un Perfil) -- salvo numero_documento/
            tipo_documento, que el sistema no posee y SI se piden.

        exigir_representante (default True): la regla de arriba aplica a la
        creacion INTERACTIVA (ProveedorViewSet.create(), la UI real). Se
        pone en False para callers automatizados sistema-a-sistema que no
        tienen ni usuario ni datos de representante disponibles, ej.
        resolver_o_crear_desde_factura_compra() (resuelve un Proveedor desde
        metadata fiscal de una Factura XML, sin intervencion humana) -- con
        False se preserva el comportamiento historico (proveedor sin
        representante) para esos casos, en vez de romperlos.
        """
        data = dict(data)
        plantilla_uuid = data.pop("plantilla_uuid", None)
        data = self._sanitize_retenciones(data)
        # Gobernanza: la plantilla del tipo de persona fija y valida las reglas. La creacion
        # automatica (exigir_representante=False: factura XML, importacion masiva) la guarda
        # pero no la valida.
        plantilla, reglas = resolver(data.get("tipo_persona", "JURIDICA"), plantilla_uuid)
        data["plantilla"] = plantilla
        data["plantilla_snapshot"] = snapshot(plantilla, reglas)
        if exigir_representante:
            GobernanzaProveedor.validar_datos(reglas, GobernanzaProveedor.datos_finales(None, data))

        # Defensa-en-profundidad (FASE 3): valida ANTES del CRUD para error claro
        num_doc = ProveedorBusinessService.normalize_document_number(
            data.get("numero_documento", "")
        )
        tipo_doc = data.get("tipo_documento", "")
        if num_doc and tipo_doc and ProveedorSelector.existe_documento(tipo_doc, num_doc):
            raise ValidationError(
                {
                    "numero_documento": [
                        f"Ya existe un Proveedor registrado con el documento {tipo_doc} {num_doc}."
                    ]
                }
            )

        tipo_persona = data.get("tipo_persona", "JURIDICA")
        if tipo_persona == "NATURAL" and exigir_representante:
            # La persona natural es su propio representante: su documento es el del proveedor.
            representante_data = dict(representante_data or {})
            if not str(representante_data.get("numero_documento", "")).strip():
                representante_data["numero_documento"] = num_doc
                representante_data.setdefault("tipo_documento", tipo_doc or "CC")
        if not exigir_representante:
            pass
        elif tipo_persona == "JURIDICA":
            if not reglas.flag("requisitos", "representante"):
                pass
            elif (
                not representante_data
                or not str(representante_data.get("numero_documento", "")).strip()
            ):
                raise ValidationError(
                    {
                        "representante": [
                            "Un Proveedor Persona Jurídica requiere un Representante Legal "
                            "con número de documento."
                        ]
                    }
                )
            if (
                representante_data
                and not str(representante_data.get("nombre_completo", "")).strip()
            ):
                raise ValidationError(
                    {"representante": ["El Representante Legal requiere nombre completo."]}
                )
        elif (
            tipo_persona == "NATURAL"
            and not str((representante_data or {}).get("numero_documento", "")).strip()
        ):
            raise ValidationError(
                {
                    "representante": [
                        "Falta el número de documento del representante principal "
                        "(no existe en el sistema para el usuario actual, indíquelo)."
                    ]
                }
            )

        proveedor = self.crud.create(data)
        self._sincronizar_retenciones(proveedor, data)

        if representante_data or (exigir_representante and tipo_persona == "NATURAL"):
            rep_payload = ProveedorBusinessService._construir_payload_representante(
                representante_data, usuario, tipo_persona
            )
            RepresentanteCRUDService().create(proveedor.id, rep_payload)

        self.vincular_compras_pendientes(proveedor)
        return proveedor

    @staticmethod
    def vincular_compras_pendientes(proveedor) -> int:
        """
        Enlaza al proveedor las compras ya cargadas con su NIT que no tenian proveedor y, a las que no tienen pagos,
        les crea la cuenta por pagar con las reglas de `materializar_al_cargar` (D-P6). Decision del usuario
        2026-11-28. Devuelve cuantas enlazo; un fallo con una factura nunca bloquea el registro del proveedor.
        """
        from apps.facturas.models import Factura
        from apps.facturas.services.business_service import clean_nit
        from apps.facturas.services.crud_service import FacturaCRUDService

        # Misma identidad que al cargar la factura: solo documentos NIT, sin el digito de verificacion.
        nit = clean_nit(proveedor.numero_documento)
        if proveedor.tipo_documento != "NIT" or not nit:
            return 0
        sin_proveedor = Factura.objects.filter(
            naturaleza=Factura.Naturaleza.COMPRA, proveedor_uuid__isnull=True
        )
        propias = [
            pk
            for pk, emisor in sin_proveedor.values_list("pk", "emisor_nit")
            if clean_nit(emisor) == nit
        ]
        enlazadas = 0
        for factura in Factura.objects.filter(pk__in=propias).order_by("fecha_emision", "pk"):
            try:
                with transaction.atomic():
                    FacturaCRUDService.actualizar(factura, {"proveedor_uuid": proveedor.uuid})
                    # Con pagos ya anotados en la factura, la deuda no se asume: queda en la lista unificada.
                    if (
                        factura.estado_pago == Factura.EstadoPago.NO_PAGADA
                        and not factura.valor_pagado
                    ):
                        CuentasPagarBusinessService.materializar_al_cargar(factura)
                enlazadas += 1
            except Exception:
                logger.exception(
                    "[proveedores] no se pudo enlazar la compra %s al proveedor", factura.numero
                )
        return enlazadas

    def actualizar_proveedor(self, proveedor, data):
        """Orquesta la actualización de un proveedor con validaciones.

        Gobernanza: rige la copia de la plantilla con la que se creo el proveedor (si cambia el
        tipo de persona, la del tipo nuevo); las reglas de documento, regimen, retenciones y plazo
        solo se aplican a los campos enviados. Un proveedor historico sin copia no se valida."""
        data = dict(data)
        data.pop("plantilla_uuid", None)
        enviados = set(data)
        data = self._sanitize_retenciones(data, proveedor)
        tipo = data.get("tipo_persona") or proveedor.tipo_persona
        cambia_tipo = tipo != proveedor.tipo_persona
        if cambia_tipo:
            plantilla, reglas = resolver(tipo)
            data["plantilla"] = plantilla
            data["plantilla_snapshot"] = snapshot(plantilla, reglas)
        else:
            reglas = reglas_de_snapshot(proveedor.plantilla_snapshot)
        if reglas is not None:
            GobernanzaProveedor.validar_datos(
                reglas,
                GobernanzaProveedor.datos_finales(proveedor, data),
                None if cambia_tipo else enviados,
            )

        # Defensa-en-profundidad (FASE 3): excluye el UUID actual para evitar falso positivo
        num_doc = ProveedorBusinessService.normalize_document_number(
            data.get("numero_documento", str(proveedor.numero_documento))
        )
        tipo_doc = data.get("tipo_documento", proveedor.tipo_documento)
        if (
            num_doc
            and tipo_doc
            and ProveedorSelector.existe_documento(
                tipo_doc, num_doc, exclude_uuid=str(proveedor.uuid)
            )
        ):
            raise ValidationError(
                {
                    "numero_documento": [
                        f"Ya existe un Proveedor registrado con el documento {tipo_doc} {num_doc}."
                    ]
                }
            )

        proveedor = self.crud.update(proveedor, data)
        self._sincronizar_retenciones(proveedor, data)
        return proveedor

    @staticmethod
    def buscar_por_nit(nit: str, dv=None) -> Proveedor | None:
        """Proveedor NIT con ese numero (guardado sin DV, como exige el modelo, o con el)."""
        candidatos = {nit}
        if dv is not None:
            candidatos |= {f"{nit}{dv}", f"{nit}-{dv}"}
        return Proveedor.objects.filter(
            tipo_documento="NIT", numero_documento__in=candidatos
        ).first()

    @transaction.atomic
    def registrar_desde_rut(
        self,
        datos: dict,
        *,
        sobrescribir: bool = False,
        ajustes: dict | None = None,
        representante: dict | None = None,
    ) -> tuple[Proveedor, bool]:
        """
        Crea (o actualiza, si `sobrescribir`) un proveedor a partir del resultado normalizado del RUT, ya revisado
        por el usuario. `numero_documento` va sin DV y el DV en `digito_verificacion`. Al crear, el representante legal
        sale de `representante` (lo que el usuario dejo en el formulario) o, si no viene, del RUT; una persona juridica
        sin numero de identificacion del representante se rechaza (Regla de Oro de Proveedores). Al actualizar no se
        tocan los representantes.
        """
        from services.rut_digest import a_proveedor, representante_proveedor, validar

        errores = validar(datos)
        if errores:
            raise ValidationError({"rut": errores})
        ident = datos["identificacion"]
        payload = a_proveedor(datos)
        for campo, valor in (ajustes or {}).items():
            if campo not in AJUSTES_DESDE_RUT:
                raise ValidationError({"ajustes": [f"campo no ajustable: {campo}"]})
            payload[campo] = valor
        if payload["regimen_tributario"] not in dict(Proveedor.REGIMEN):
            raise ValidationError({"ajustes": ["regimen_tributario invalido"]})
        if payload["tipo_persona"] not in dict(Proveedor.TIPO_PERSONA):
            raise ValidationError({"ajustes": ["tipo_persona invalido"]})
        if "cuenta_gasto_predeterminada" in payload:
            payload["cuenta_gasto_predeterminada"] = validar_cuenta_gasto_predeterminada(
                payload["cuenta_gasto_predeterminada"]
            )
        payload.update(datos_rut=datos, rut_verificado_en=timezone.now())

        existente = self.buscar_por_nit(ident["nit"], ident.get("dv"))
        if existente and not sobrescribir:
            raise ProveedorExistenteError(existente)
        if existente:
            return self.actualizar_proveedor(existente, payload), False
        if representante is None:
            representante = representante_proveedor(
                datos, payload.get("email_contacto"), payload.get("telefono_contacto")
            )
        return self.crear_proveedor(payload, representante_data=representante), True

    def inactivar_proveedor(self, proveedor):
        """Cambia el estado del proveedor a inactivo."""
        return self.crud.update(proveedor, {"activo": False})

    def eliminar_proveedor(self, proveedor):
        """
        Elimina el proveedor de forma segura (hard delete con cascada automática).

        Comportamiento:
        - Si el proveedor está activo → Error (debe inactivarse primero)
        - Si el proveedor está inactivo → Eliminación física completa
        - Los DocumentoSoporte asociados se eliminan en cascada (CASCADE FK)
        """
        # Paso 1: Validar que no esté activo
        if proveedor.activo:
            raise ValidationError(
                {
                    "error": "active_record",
                    "message": "No se puede eliminar un proveedor activo. Márquelo como 'Inactivo' primero.",
                }
            )

        # El historial de cuentas por pagar (CASCADE) no se pierde por borrar al proveedor.
        if proveedor.cuentas_pagar.exists():
            raise ValidationError(
                {
                    "error": "tiene_cuentas_por_pagar",
                    "message": "No se puede eliminar el proveedor porque tiene cuentas por pagar "
                    "registradas; eliminarlo borraria ese historial.",
                }
            )

        # Paso 2: Hard delete (CASCADE automático de DocumentoSoporte)
        return self.crud.delete(proveedor)

    @transaction.atomic
    def registrar_proveedor_con_contactos(self, datos_proveedor, lista_contactos):
        """
        Mantiene compatibilidad con el flujo maestro-detalle de contactos.
        """
        datos_proveedor.pop("empresa", None)
        datos_proveedor.pop("empresa_id", None)

        # Normalizar numero_documento / nit
        nit = datos_proveedor.get("nit") or datos_proveedor.get("numero_documento")
        nit = (nit or "").strip().upper()
        if not nit:
            raise ValidationError(
                {"numero_documento": ["La identificacion tributaria es obligatoria."]}
            )

        datos_proveedor["numero_documento"] = nit

        # Usar update_or_create via CRUD (SSoT)
        proveedor_instancia, creado = self.crud.update_or_create(
            filter_data={"numero_documento": nit},
            defaults=datos_proveedor,
        )

        # Manejo de contactos (si el modelo existe)
        contacto_model = self._get_contacto_proveedor_model()
        if lista_contactos is not None and contacto_model:
            contacto_model.objects.filter(proveedor_id=proveedor_instancia.id).delete()
            for contacto_payload in lista_contactos:
                contacto_model.objects.create(
                    proveedor=proveedor_instancia,
                    **contacto_payload,
                )

        return proveedor_instancia, creado


# ==============================================================================
# CuentasPagar Business Service (Control de Deudas y Abonos)
# ==============================================================================


class CuentasPagarBusinessService:
    """
    Logica de negocio para Cuentas por Pagar a Proveedores.
    Se encarga del registro de obligaciones y gestion de pagos.
    """

    @staticmethod
    @transaction.atomic
    def registrar_cuenta_pagar(
        proveedor,
        datos_cuenta_pagar: dict,
    ):
        """
        Crea o recupera un registro de CuentasPagar para una factura de compra.
        Idempotente: si ya existe para (proveedor, numero_factura), la retorna.
        """
        from apps.proveedores.models import CuentasPagar

        numero_factura = datos_cuenta_pagar.get("numero_factura")

        # Configuracion inicial de campos
        defaults = {
            "fecha_emision": datos_cuenta_pagar.get("fecha_emision"),
            "fecha_vencimiento": datos_cuenta_pagar.get("fecha_vencimiento"),
            "valor_total": Decimal(str(datos_cuenta_pagar.get("valor_total", 0))),
            "observaciones": datos_cuenta_pagar.get("observaciones", ""),
            "orden_compra_uuid": datos_cuenta_pagar.get("orden_compra_uuid"),
            # PLAN_VINCULAR_FACTURA_COMPRA_COMPRAS Fase 20: soft reference
            # opcional a la Factura de compra real, cuando ya se conoce.
            "factura_uuid": datos_cuenta_pagar.get("factura_uuid"),
        }

        cuenta_pagar_obj, created = CuentasPagar.objects.get_or_create(
            proveedor=proveedor,
            numero_factura=numero_factura,
            defaults=defaults,
        )

        return cuenta_pagar_obj

    @staticmethod
    def _materializar_desde_factura(factura_uuid: str):
        """
        Si `factura_uuid` corresponde a una Factura(COMPRA) real
        sin CuentasPagar vinculada aun, la materializa de forma
        idempotente (get_or_create, mismo patron que
        CuentasPagarBusinessService.registrar_cuenta_pagar()) para poder
        operar sobre ella (abono). Retorna None si el uuid no corresponde a
        ninguna Factura de compra real.

        [RELEASE-CLOSE / PROVEEDORES-02] Hallazgo real: antes de este metodo,
        "Abonar" sobre una fila de CxP originada en una Factura (la fuente
        PRIMARIA del listado unificado -- ver CuentasPagarSelector.
        qs_list_unificado) fallaba con 400 "no encontrado", porque
        registrar_abono() solo buscaba en CuentasPagar por uuid, y ninguna
        Factura tiene una CuentasPagar vinculada hasta su primer abono.
        """

        from apps.facturas.models import Factura
        from apps.proveedores.models import CuentasPagar, Proveedor

        factura = (
            Factura.objects.filter(uuid=factura_uuid, naturaleza="COMPRA")
            .exclude(tipo=Factura.TipoFactura.NC)  # G4-01: una NC no es una deuda
            .only(
                "id",
                "uuid",
                "numero",
                "proveedor_uuid",
                "emisor_nit",
                "emisor_razon_social",
                "total",
                "fecha_emision",
                "payment_due_date",
            )
            .first()
        )
        if not factura:
            return None

        proveedor = None
        if factura.proveedor_uuid:
            proveedor = Proveedor.objects.filter(uuid=factura.proveedor_uuid).only("id").first()
        elif factura.emisor_nit and factura.emisor_razon_social:
            # La factura aun no esta ligada a un proveedor (ingesta por XML/correo): se resuelve
            # por el NIT del emisor, o se crea con los datos de la factura.
            proveedor, _creado = ProveedorBusinessService.resolver_o_crear_desde_factura_compra(
                factura.emisor_nit, factura.emisor_razon_social
            )
        if not proveedor:
            return None

        fecha_emision = factura.fecha_emision.date() if factura.fecha_emision else None
        cuenta_pagar_obj, _created = CuentasPagar.objects.get_or_create(
            proveedor=proveedor,
            numero_factura=factura.numero,
            defaults={
                "factura_uuid": factura.uuid,
                "fecha_emision": fecha_emision or factura.payment_due_date,
                "fecha_vencimiento": factura.payment_due_date or fecha_emision,
                "valor_total": factura.total,
            },
        )
        if not cuenta_pagar_obj.factura_uuid:
            # get_or_create encontro una CxP preexistente con el mismo numero
            # (ej. creada a mano antes de que llegara la Factura electronica) --
            # se vincula ahora para que quede como fuente autoritativa unica.
            cuenta_pagar_obj.factura_uuid = factura.uuid
            cuenta_pagar_obj.save(update_fields=["factura_uuid"])
        return cuenta_pagar_obj

    @staticmethod
    def materializar_al_cargar(factura):
        """
        D-P6 (decision del usuario 2026-11-13): una compra nace con su CxP al cargarse la factura, no en el primer
        abono. Solo cuando hay certeza: factura de COMPRA que no sea nota credito, anulada ni rechazada, con
        fecha de emision posterior al corte de saldos (D-P5), valor mayor a cero y un proveedor YA existente
        (nunca se crea un tercero al cargar). Idempotente. Devuelve la CxP o None si no aplica.
        """
        from apps.facturas.models import Factura
        from apps.proveedores.models import Proveedor

        # Recien creada, la factura aun trae los valores crudos del DTO (texto): se lee tal como quedo guardada.
        factura = Factura.objects.filter(pk=factura.pk).first()
        if factura is None:
            return None
        if (
            factura.naturaleza != Factura.Naturaleza.COMPRA
            or factura.tipo == Factura.TipoFactura.NC
            or factura.estado in (Factura.Estado.ANULADA, Factura.Estado.RECHAZADA)
            or not factura.total
            or factura.total <= Decimal("0")
            or not factura.fecha_emision
            or es_anterior_o_igual_al_corte(factura.fecha_emision)
            or not factura.proveedor_uuid
            or not Proveedor.objects.filter(uuid=factura.proveedor_uuid).exists()
        ):
            return None
        return CuentasPagarBusinessService._materializar_desde_factura(factura.uuid)

    @staticmethod
    def resolver_cuenta_pagar(cuenta_pagar_uuid: str):
        """
        Resuelve una CuentasPagar por uuid aceptando los 2 origenes posibles
        del listado unificado: (a) uuid de una CuentasPagar real, o (b) uuid
        de una Factura(COMPRA) sin CuentasPagar aun -- se materializa antes
        de devolverla. Usado por mutaciones (registrar_abono); el detalle de
        solo lectura usa CuentasPagarSelector.resolver_fila_por_uuid() (no
        escribe).
        """
        from apps.proveedores.models import CuentasPagar

        cuenta_pagar_obj = CuentasPagar.objects.filter(
            uuid=cuenta_pagar_uuid,
        ).first()
        if cuenta_pagar_obj:
            return cuenta_pagar_obj
        return CuentasPagarBusinessService._materializar_desde_factura(cuenta_pagar_uuid)

    @staticmethod
    @transaction.atomic
    def registrar_abono(
        cuenta_pagar_uuid: str,
        monto,
        observaciones: str,
        fecha=None,
        origen: str = "MANUAL",
        contabilizar: bool = True,
    ):
        """Abono simple (compatibilidad): devuelve la CxP. El detalle completo (medio, referencia,
        reverso, historial) lo escribe `PagoProveedorService`; ambos pasan por `aplicar_abono`."""
        cuenta, _pago = CuentasPagarBusinessService.aplicar_abono(
            cuenta_pagar_uuid,
            monto,
            observaciones,
            fecha=fecha,
            origen=origen,
            contabilizar=contabilizar,
        )
        return cuenta

    @staticmethod
    @transaction.atomic
    def aplicar_abono(
        cuenta_pagar_uuid: str,
        monto,
        observaciones: str,
        fecha=None,
        origen: str = "MANUAL",
        contabilizar: bool = True,
        detalle: dict | None = None,
    ):
        """
        Registra un abono sobre una factura en Cuentas por Pagar. Devuelve `(cuenta, pago)`;
        `detalle` son campos extra de `PagoProveedor` (medio, referencia, grupo, usuarios...) que
        fija `PagoProveedorService` (paridad con `CarteraBusinessService.aplicar_abono`).

        Fase 2 de PLAN_SSOT_PAGOS_FACTURACION.md: con `factura_uuid`, la escritura real ocurre en
        `PagoFacturaService` (Factura.valor_pagado/estado_pago -- la autoridad real); esta fila de
        CuentasPagar queda como un ESPEJO de la Factura (muchos consumidores todavia la leen
        directo, ver `CuentasPagarSelector`). Sin `factura_uuid` (CxP manual, sin documento fiscal
        aun) sigue siendo autoritativa por si misma, sin cambios de comportamiento.
        Deja el detalle (`PagoProveedor`) que Contabilidad lee para cancelar la deuda contra el banco.
        """
        from django.utils import timezone

        from apps.proveedores.models import CuentasPagar, PagoProveedor

        resuelta = CuentasPagarBusinessService.resolver_cuenta_pagar(cuenta_pagar_uuid)
        cuenta_pagar_obj = (
            CuentasPagar.objects.select_for_update().filter(pk=resuelta.pk).first()
            if resuelta
            else None
        )

        if not cuenta_pagar_obj:
            raise ValidationError(
                f"Registro de Cuentas por Pagar con UUID {cuenta_pagar_uuid} no encontrado."
            )

        if cuenta_pagar_obj.anulada:
            # CXP-008: su documento de origen (OC/Factura) se anulo con esta
            # obligacion pendiente -- no admite nuevos abonos.
            raise ValidationError(
                "Esta obligacion fue anulada junto con su documento de origen; no admite abonos."
            )

        # D-P5 (decision del usuario 2026-11-13): las compras con fecha de emision <= corte de saldos (2025) se
        # mantienen fuera de Cuentas por Pagar hasta D-C2 (relacion de pendientes al 31-12-2025 del contador):
        # el XML no dice si se pagaron y su deuda real ya vive en la apertura (220505). No se les abona.
        if cuenta_pagar_obj.factura_uuid and es_anterior_o_igual_al_corte(
            cuenta_pagar_obj.fecha_emision
        ):
            raise ValidationError(
                "Esta compra es anterior al corte de saldos iniciales: su estado de pago no se "
                "gestiona en el ERP hasta que se defina su saldo de apertura (relacion de pendientes "
                "al 31-12-2025). No admite abonos ni pagos."
            )

        monto_dec = Decimal(str(monto))
        if monto_dec <= Decimal("0"):
            raise ValidationError("El monto del abono debe ser mayor a cero.")

        factura = None
        if cuenta_pagar_obj.factura_uuid:
            from apps.facturas.models import Factura

            factura = (
                Factura.objects.select_for_update()
                .filter(uuid=cuenta_pagar_obj.factura_uuid)
                .first()
            )
            if factura is not None and factura.tipo == Factura.TipoFactura.NC:
                # G4-01: una nota credito reduce lo que se debe; no se "paga".
                raise ValidationError(
                    "Una nota credito no es una obligacion: no admite abonos ni pagos."
                )

        limite = factura.saldo if factura else cuenta_pagar_obj.saldo
        if monto_dec > limite:
            raise ValidationError(
                f"El abono ({monto_dec}) supera el saldo pendiente de la factura ({limite})."
            )

        if factura:
            from apps.facturas.services.pagos_service import PagoFacturaService

            factura = PagoFacturaService.registrar_abono(factura, monto_dec, bloquear=False)
            cuenta_pagar_obj.valor_pagado = factura.valor_pagado
        else:
            cuenta_pagar_obj.valor_pagado += monto_dec

        # Anexamos la observacion si se provee alguna
        if observaciones:
            separador = " | " if cuenta_pagar_obj.observaciones else ""
            cuenta_pagar_obj.observaciones += f"{separador}Abono: {observaciones}"

        # Se hace un save completo para asegurar que las validaciones y el calculo
        # dinamico de saldo y estado_pago de CuentasPagar.save() se ejecuten adecuadamente.
        cuenta_pagar_obj.save()
        pago = PagoProveedor.objects.create(
            cuenta_pagar=cuenta_pagar_obj,
            fecha=fecha or timezone.localdate(),
            monto=monto_dec,
            origen=origen,
            observaciones=(observaciones or "")[:300],
            contabilizar=contabilizar,
            # Entrega 3: un pago manual o en lote nace SIN respaldo bancario (si no hay soporte en Bancos se
            # puede registrar igual); se vincula luego con un debito (`respaldar_pago`). Un pago de Bancos
            # ya tiene su movimiento.
            **{"historico_sin_respaldo": origen in ("LOTE", "MANUAL", "CORREO"), **(detalle or {})},
        )

        return cuenta_pagar_obj, pago

    @staticmethod
    @transaction.atomic
    def revertir_abono_desde_conciliacion_bancaria(factura_uuid, monto, motivo=""):
        """
        Reverso (B-07) de un abono hecho por Bancos sobre una CxP: resta `monto` de lo pagado
        (nunca mas de lo pagado) y lo deja anotado en las observaciones. Retorna la CxP, o None
        si no hay nada que revertir.

        Fase 2: esta fila siempre tiene `factura_uuid` (viene de buscar por ese campo) -- el
        reverso real ocurre en `PagoFacturaService.revertir_abono` y CuentasPagar queda como
        espejo, mismo criterio que `registrar_abono`.
        """
        from apps.proveedores.models import CuentasPagar

        try:
            monto = Decimal(str(monto or "0"))
        except Exception:
            return None
        if monto <= Decimal("0"):
            return None

        cuenta = CuentasPagar.objects.select_for_update().filter(factura_uuid=factura_uuid).first()
        if cuenta is None or cuenta.valor_pagado <= Decimal("0"):
            return None

        from apps.facturas.models import Factura
        from apps.facturas.services.pagos_service import PagoFacturaService

        factura = Factura.objects.select_for_update().filter(uuid=factura_uuid).first()
        if factura:
            factura = PagoFacturaService.revertir_abono(factura, monto, bloquear=False)
            reverso = cuenta.valor_pagado - factura.valor_pagado
            cuenta.valor_pagado = factura.valor_pagado
        else:
            reverso = min(monto, cuenta.valor_pagado)
            cuenta.valor_pagado -= reverso
        nota = f"Reverso de abono bancario por {reverso}. {motivo}".strip()
        cuenta.observaciones = f"{cuenta.observaciones} | {nota}" if cuenta.observaciones else nota
        cuenta.save()
        from django.utils import timezone

        from apps.proveedores.models import PagoProveedor

        # Entrega 2: si el abono bancario que se deshace es identificable (mismo monto, vigente), el reverso
        # queda ENLAZADO a el (reversa_de) y el original pasa a REVERSADO, igual que en Cartera.
        original = (
            PagoProveedor.objects.select_for_update()
            .filter(cuenta_pagar=cuenta, origen="BANCOS", estado="CONFIRMADO", monto=reverso)
            .order_by("-id")
            .first()
        )
        PagoProveedor.objects.create(
            cuenta_pagar=cuenta,
            fecha=timezone.localdate(),
            monto=-reverso,
            origen="BANCOS",
            observaciones=nota[:300],
            reversa_de=original,
            motivo_reverso=(motivo or "")[:300],
            grupo=original.grupo if original else None,
        )
        if original is not None:
            original.estado = "REVERSADO"
            original.save(update_fields=["estado", "updated_at"])
        return cuenta

    @staticmethod
    def registrar_abono_desde_conciliacion_bancaria(
        factura_uuid, monto, fecha=None, observaciones=None
    ):
        """
        PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (BAN-P0-02/LOOP 4, 2026-10-07): equivalente exacto, del lado de CxP, de
        CarteraBusinessService.registrar_abono_desde_conciliacion_bancaria()
        (Cartera es CxC). Gap real encontrado: Bancos conciliaba egresos contra
        Factura(COMPRA)/proveedor_uuid sin que NADA actualizara CuentasPagar --
        a diferencia de Cartera, que ya sincronizaba desde 2026-09-11 (DEUDA-C03).

        Resuelve o materializa la CuentasPagar asociada a la factura (reutiliza
        _materializar_desde_factura() vía resolver_cuenta_pagar(), nunca
        reimplementa esa logica) y abona el monto disponible -- nunca sobrepago
        (se acota al saldo real, mismo criterio que Cartera), nunca lanza
        excepcion hacia el caller (Bancos): una discrepancia de CxP no debe
        bloquear ni revertir una conciliacion bancaria ya validada por su
        propio dominio.

        Retorna None si la factura no es de naturaleza COMPRA, no tiene
        proveedor vinculado, el monto es <= 0, o la CxP ya esta PAGADA.
        """
        from decimal import Decimal

        from apps.facturas.models import Factura

        try:
            monto = Decimal(str(monto or "0"))
        except Exception:
            return None
        if monto <= Decimal("0"):
            return None

        factura = (
            Factura.objects.filter(
                uuid=factura_uuid,
                naturaleza="COMPRA",
            )
            .only("id", "uuid", "proveedor_uuid")
            .first()
        )
        # Sin `proveedor_uuid` NO se abandona (Entrega 2): ~la mitad de las compras reales no lo traen y el
        # abono bancario quedaba en silencio sin aplicarse; `resolver_cuenta_pagar` resuelve el proveedor por el
        # NIT del emisor igual que el pago manual.
        if not factura:
            return None

        cuenta_pagar_obj = CuentasPagarBusinessService.resolver_cuenta_pagar(str(factura.uuid))
        if not cuenta_pagar_obj:
            return None
        if cuenta_pagar_obj.estado_pago == "PAGADA":
            return cuenta_pagar_obj

        monto_aplicable = min(monto, cuenta_pagar_obj.saldo)
        if monto_aplicable <= Decimal("0"):
            return cuenta_pagar_obj

        return CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta_pagar_obj.uuid),
            monto=monto_aplicable,
            observaciones=observaciones or "",
            fecha=fecha,
            origen="BANCOS",
        )

    @staticmethod
    def pagar_lote(
        uuids=None,
        aplicar: bool = False,
        observaciones: str = "",
        proveedor_uuid=None,
        fecha=None,
        contabilizar: bool = True,
    ):
        """
        Pago rapido: salda por completo las obligaciones con saldo pendiente (todas, las de un
        proveedor o solo las `uuids` pedidas). Cada una pasa por `registrar_abono` (misma regla de
        saldo, mismo historial). Con `aplicar=False` solo simula. Un fallo en una fila no frena las demas.
        Si luego llega el extracto del banco, Bancos acota el abono al saldo (ya 0): no se paga dos veces.
        """
        from apps.proveedores.services.selectors import CuentasPagarSelector

        pedidas = {str(u) for u in uuids} if uuids else None
        filas = CuentasPagarSelector.qs_list_unificado(proveedor_uuid=proveedor_uuid)
        candidatas = [
            f
            for f in filas
            if f.estado_pago != "PAGADA"
            and (f.saldo or Decimal("0")) > Decimal("0")
            and (pedidas is None or str(f.uuid) in pedidas)
        ]
        resultado = {
            "aplicado": aplicar,
            "cantidad": len(candidatas),
            "total": sum((f.saldo for f in candidatas), Decimal("0")),
            "pagadas": 0,
            "errores": [],
            "muestra": [
                {
                    "numero_factura": f.numero,
                    "proveedor": f.emisor_razon_social,
                    "saldo": f.saldo,
                }
                for f in candidatas[:10]
            ],
        }
        if not aplicar:
            return resultado
        nota = observaciones or "Pago total registrado desde Cuentas por Pagar"
        for f in candidatas:
            try:
                CuentasPagarBusinessService.registrar_abono(
                    str(f.uuid),
                    f.saldo,
                    nota,
                    fecha=fecha,
                    origen="LOTE",
                    contabilizar=contabilizar,
                )
                resultado["pagadas"] += 1
            except Exception as exc:  # una fila mala no frena el lote
                resultado["errores"].append({"numero_factura": f.numero, "error": str(exc)})
        return resultado

    @staticmethod
    @transaction.atomic
    def anular_cuenta_pagar(cuenta_pagar, motivo: str = ""):
        """
        CXP-008: cierra una CuentasPagar cuando su documento de origen (Orden
        de Compra o Factura de compra) se anula -- antes de esta correccion,
        anular el origen dejaba la obligacion activa con su saldo intacto
        (gap documentado en CLAUDE.md y
        CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md, CXP-008).

        Marca `anulada=True` SOLO si todavia hay saldo pendiente (SIN_PAGO/
        PARCIAL) -- una CxP ya PAGADA no se marca (describirla como
        "anulada" seria falso: la obligacion se cumplio, no se cancelo).
        `estado_pago`/`saldo` quedan intactos a proposito (no se reutiliza
        "PAGADA" ni se agrega un 4o valor a ESTADO_PAGO -- ver docstring de
        `eliminar_cuenta_pagar`); los agregados de deuda pendiente
        (CuentasPagarSelector.resumen_por_empresa, qs_list) excluyen
        `anulada=True`. Idempotente: una CxP ya anulada no se vuelve a tocar.

        Recibe la instancia ya bloqueada (select_for_update) por el caller,
        mismo patron que los demas metodos de esta clase que reciben
        `cuenta_pagar_obj` resuelto.
        """
        if cuenta_pagar.anulada:
            return cuenta_pagar

        nota = motivo.strip() if motivo else ""
        if cuenta_pagar.saldo <= Decimal("0"):
            # Ya esta PAGADA: nada que reversar, solo se deja constancia.
            if nota:
                separador = " | " if cuenta_pagar.observaciones else ""
                cuenta_pagar.observaciones += f"{separador}{nota}"
                cuenta_pagar.save(update_fields=["observaciones", "updated_at"])
            return cuenta_pagar

        cuenta_pagar.anulada = True
        if nota:
            separador = " | " if cuenta_pagar.observaciones else ""
            cuenta_pagar.observaciones += f"{separador}{nota}"
        cuenta_pagar.save()
        return cuenta_pagar

    @staticmethod
    @transaction.atomic
    def anular_cuentas_pagar_relacionadas(
        *, factura_uuid=None, orden_compra_uuid=None, motivo: str = ""
    ) -> int:
        """
        CXP-008: punto de entrada para los dos origenes reales de anulacion --
        FacturaBusinessService.reversar_cxp_por_anulacion() (factura_uuid) y
        OrdenCompraBusinessService._anular_cuenta_por_pagar() (orden_compra_uuid).
        No hace nada si no hay ninguna CuentasPagar materializada todavia
        (caso comun: la obligacion solo existe como fila "virtual" derivada
        de la Factura en CuentasPagarSelector.qs_list_facturas_compra(), que
        ya excluye las facturas ANULADA -- ver ese selector). Devuelve
        cuantas CxP reales se anularon.
        """
        from apps.proveedores.models import CuentasPagar

        filtros = {}
        if factura_uuid:
            filtros["factura_uuid"] = factura_uuid
        if orden_compra_uuid:
            filtros["orden_compra_uuid"] = orden_compra_uuid
        if not filtros:
            return 0

        cuentas = CuentasPagar.objects.select_for_update().filter(**filtros)
        total = 0
        for cuenta in cuentas:
            antes = cuenta.anulada
            CuentasPagarBusinessService.anular_cuenta_pagar(cuenta, motivo)
            if not antes and cuenta.anulada:
                total += 1
        return total

    @staticmethod
    @transaction.atomic
    def eliminar_cuenta_pagar(cuenta_pagar_uuid: str):
        """
        Elimina una Cuenta por Pagar preservando integridad financiera.

        Regla (decision explicita, no se inventa un estado ANULADA nuevo --
        la maquina de estados de CuentasPagar se mantiene minima a
        proposito, ver PROVEEDORES_AUDIT.md):
          - Debe ser una CuentasPagar real, SIN Factura asociada
            (factura_uuid IS NULL). Una fila originada en una Factura NUNCA
            es eliminable desde aqui -- el documento fiscal sigue existiendo
            en Facturas y volveria a aparecer en el listado unificado en la
            siguiente carga; "eliminar" esa fila no elimina la obligacion
            real, solo la trazabilidad de sus abonos.
          - valor_pagado == 0 -> hard delete permitido (no hay historial de
            pagos que perder).
          - valor_pagado > 0 -> rechazado (400), preserva el historial
            financiero. No hard-delete parcial ni soft-delete disponible hoy.
        """
        from apps.proveedores.models import CuentasPagar

        cuenta_pagar_obj = (
            CuentasPagar.objects.select_for_update().filter(uuid=cuenta_pagar_uuid).first()
        )
        if not cuenta_pagar_obj:
            raise ValidationError("Registro de Cuentas por Pagar no encontrado.")
        if cuenta_pagar_obj.factura_uuid:
            raise ValidationError(
                "Esta obligacion proviene de una Factura registrada -- "
                "no puede eliminarse desde Cuentas por Pagar."
            )
        if cuenta_pagar_obj.valor_pagado > Decimal("0"):
            raise ValidationError(
                "No se puede eliminar una obligacion con pagos registrados "
                f"(valor pagado: {cuenta_pagar_obj.valor_pagado})."
            )
        cuenta_pagar_obj.delete()


# ==============================================================================
# Representante Business Service (DSV + Validaciones)
# ==============================================================================


class RepresentanteBusinessService:
    """
    Orchestration layer for Representante.
    Handles business rules, DSV validation, and complex flows.
    """

    def __init__(self):
        self.crud = RepresentanteCRUDService()

    @staticmethod
    def _existe_documento_representante(
        proveedor_id: int,
        numero_documento: str,
        exclude_uuid: str | None = None,
    ) -> bool:
        """
        Verifica si ya existe un Representante con el mismo documento
        para el mismo proveedor.
        """
        qs = Representante.objects.filter(
            proveedor_id=proveedor_id,
            numero_documento=numero_documento,
        )
        if exclude_uuid:
            qs = qs.exclude(uuid=str(exclude_uuid))
        return qs.only("id").exists()

    @transaction.atomic
    def crear_representante(self, proveedor_uuid: str, data: dict):
        """
        Orquesta la creación de un representante con validaciones DSV.

        DSV (Double Semantic Verification):
        1. Valida que el proveedor exista
        2. Valida unicidad de documento por proveedor

        Regla de un solo principal (RELEASE-CLOSE / PROVEEDORES-02): si el
        nuevo representante se crea con es_principal=True (default del
        modelo) y el proveedor ya tiene otro principal, ese otro se degrada
        a es_principal=False en la MISMA transaccion -- nunca quedan dos
        representantes principales del mismo proveedor. Antes de este fix
        solo existia el guard al ELIMINAR el ultimo principal (ver
        eliminar_representante), ninguno al crear uno nuevo.
        """
        # DSV: Proveedor existe
        proveedor = Proveedor.objects.filter(uuid=proveedor_uuid).only("id").first()
        if not proveedor:
            raise ValidationError({"proveedor": ["El proveedor no existe."]})

        # Validación 2: Unicidad de documento por proveedor
        numero_documento = data.get("numero_documento", "").strip()
        if numero_documento and self._existe_documento_representante(
            proveedor.id, numero_documento
        ):
            raise ValidationError(
                {
                    "numero_documento": [
                        "Ya existe un representante con este documento para este proveedor."
                    ]
                }
            )

        if data.get("es_principal", True):
            Representante.objects.filter(
                proveedor_id=proveedor.id,
                es_principal=True,
            ).update(es_principal=False)

        # CRUD: Crear con proveedor_id (DSV)
        return self.crud.create(proveedor.id, data)

    @transaction.atomic
    def actualizar_representante(self, representante_uuid: str, data: dict):
        """
        Orquesta la actualización de un representante con validaciones DSV.

        Regla de un solo principal: si esta actualización marca
        es_principal=True, degrada a False cualquier OTRO representante
        principal del mismo proveedor (misma regla que crear_representante).
        """
        # DSV 1: Representante existe
        representante = RepresentanteSelector.get_by_uuid(representante_uuid)
        if not representante:
            raise ValidationError({"representante": ["El representante no existe."]})

        # Validación 2: Unicidad de documento (excluyendo el registro actual)
        numero_documento = data.get("numero_documento", representante.numero_documento).strip()
        if numero_documento and self._existe_documento_representante(
            representante.proveedor_id,
            numero_documento,
            exclude_uuid=representante_uuid,
        ):
            raise ValidationError(
                {
                    "numero_documento": [
                        "Ya existe otro representante con este documento para este proveedor."
                    ]
                }
            )

        if data.get("es_principal") is False and representante.es_principal:
            hay_otro = (
                Representante.objects.filter(
                    proveedor_id=representante.proveedor_id, es_principal=True
                )
                .exclude(uuid=representante_uuid)
                .exists()
            )
            if not hay_otro:
                raise ValidationError(
                    {
                        "es_principal": [
                            "El proveedor debe conservar un representante principal; "
                            "marque primero a otro como principal."
                        ]
                    }
                )

        if data.get("es_principal") is True:
            Representante.objects.filter(
                proveedor_id=representante.proveedor_id,
                es_principal=True,
            ).exclude(uuid=representante_uuid).update(es_principal=False)

        # CRUD: Actualizar
        return self.crud.update(representante, data)

    def eliminar_representante(self, representante_uuid: str):
        """
        Orquesta la eliminación de un representante con validaciones.
        """
        # DSV: Representante existe
        representante = RepresentanteSelector.get_by_uuid(representante_uuid)
        if not representante:
            raise ValidationError({"representante": ["El representante no existe."]})

        # Validación: No eliminar el único representante principal
        otros_principales = (
            Representante.objects.filter(proveedor_id=representante.proveedor_id, es_principal=True)
            .exclude(uuid=representante_uuid)
            .exists()
        )

        if representante.es_principal and not otros_principales:
            raise ValidationError(
                {
                    "error": [
                        "No se puede eliminar el único representante principal. "
                        "Asigne primero otro representante como principal."
                    ]
                }
            )

        # CRUD: Eliminar
        return self.crud.delete(representante)
