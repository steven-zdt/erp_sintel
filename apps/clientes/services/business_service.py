import logging
import re
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core.corte_saldos import (
    es_anterior_o_igual_al_corte,
    fecha_corte_saldos_iniciales,
    fecha_local,
)

from ..models import Cliente, ClienteCuentaBancaria, ContactoCliente
from .crud_service import (
    CarteraCRUDService,
    ClienteCRUDService,
    ClienteCuentaBancariaCRUDService,
    ContactoCRUDService,
)
from .plantilla_parametros import ReglasCliente
from .plantilla_service import GobernanzaCliente, reglas_de_snapshot, resolver, snapshot
from .selectors import CarteraSelector, ClienteSelector
from .vencimiento import vence_para_cartera

logger = logging.getLogger(__name__)

# Un cobro que registra una persona (a mano o desde un comprobante del correo) se ajusta al saldo cobrable:
# si lo supera, o si le faltan solo centavos, se registra el saldo y la factura queda cobrada (decision del
# usuario 2026-11-27). Lo realmente recibido queda en `PagoCliente.valor_recibido`.
ORIGENES_CON_AJUSTE = ("MANUAL", "CORREO")
CENTAVOS_DE_AJUSTE = Decimal("1.00")


def valor_a_aplicar(recibido: Decimal, saldo: Decimal) -> Decimal:
    """Lo que se abona a una factura con `saldo` cuando una persona registra `recibido`."""
    if recibido > saldo or saldo - recibido < CENTAVOS_DE_AJUSTE:
        return saldo
    return recibido


# Campos del cliente que el usuario puede corregir al crear/actualizar desde el RUT (revision en el formulario).
AJUSTES_DESDE_RUT = (
    "tipo_persona",
    "razon_social",
    "nombre_comercial",
    "regimen_tributario",
    "es_retenedor",
    "aplica_retefuente",
    "retefuente_porcentaje",
    "aplica_reteica",
    "reteica_porcentaje",
    "aplica_reteiva",
    "reteiva_porcentaje",
    "email",
    "telefono",
    "direccion",
    "ciudad",
    "departamento",
    "codigo_postal",
    "telefono_alterno",
    "ciiu_principal",
    "ciiu_secundario",
    "otras_actividades_ciiu",
    "responsable_iva",
    "gran_contribuyente",
    "autoretenedor",
    "observaciones",
    "activo",
)


class ClienteExistenteError(Exception):
    """Ya existe un cliente con el NIT del RUT; el llamador decide si sobrescribe sus datos."""

    def __init__(self, cliente: Cliente) -> None:
        super().__init__(f"ya existe el cliente {cliente.numero_documento}")
        self.cliente = cliente


class ClienteBusinessService:
    """Orchestration and Business logic for Clientes."""

    def __init__(self):
        self.crud = ClienteCRUDService()
        self.contacto_crud = ContactoCRUDService()
        self.selector = ClienteSelector()

    @staticmethod
    def normalize_document_number(value) -> str:
        """Normalizes legal document values for matching imported XML data."""
        if value is None:
            return ""
        raw = str(value).strip()
        return re.sub(r"[\s\.\-]", "", raw).upper()

    @staticmethod
    @transaction.atomic
    def resolver_o_crear_desde_factura_venta(
        receptor_nit: str,
        receptor_razon_social: str,
        receptor_email: str | None = None,
        receptor_telefono: str | None = None,
        receptor_direccion: str | None = None,
    ) -> tuple[Cliente, bool]:
        """
        Resolves or creates the Cliente required by an imported sales invoice.
        """
        numero_documento = ClienteBusinessService.normalize_document_number(receptor_nit)
        razon_social = str(receptor_razon_social or "").strip()

        if not numero_documento:
            raise ValidationError(
                {
                    "receptor_nit": "La factura de venta requiere NIT de receptor para vincular cliente."
                }
            )
        if not razon_social:
            raise ValidationError(
                {
                    "receptor_razon_social": "La factura de venta requiere razon social de receptor para vincular cliente."
                }
            )

        existing = ClienteSelector.get_cliente_by_documento(
            tipo_documento="NIT",
            numero_documento=numero_documento,
        )
        if existing:
            return existing, False

        service = ClienteBusinessService()
        cliente, _ = service.registrar_cliente_completo(
            data={
                "tipo_persona": "JURIDICA",
                "tipo_documento": "NIT",
                "numero_documento": numero_documento,
                "razon_social": razon_social,
                "nombre_comercial": "",
                "regimen_tributario": "ORDINARIO",
                "email": str(receptor_email or "").strip(),
                "telefono": str(receptor_telefono or "").strip(),
                "direccion": str(receptor_direccion or "").strip(),
                "ciudad": "",
                "activo": True,
                "observaciones": "Creado automaticamente desde factura XML de venta.",
            },
            contactos_raw=None,
        )

        email = str(receptor_email or "").strip()
        if email:
            ContactoCliente.objects.get_or_create(
                cliente=cliente,
                email=email,
                defaults={
                    "nombre_completo": razon_social[:180],
                    "telefono": str(receptor_telefono or "").strip(),
                    "is_principal": True,
                    "activo": True,
                },
            )

        return cliente, True

    @staticmethod
    def buscar_por_nit(nit: str, dv: int | str | None = None) -> Cliente | None:
        """Cliente NIT con el mismo numero, guardado sin DV (convencion de las facturas XML) o con el."""
        candidatos = {nit}
        if dv is not None:
            candidatos |= {f"{nit}{dv}", f"{nit}-{dv}"}
        return Cliente.objects.filter(tipo_documento="NIT", numero_documento__in=candidatos).first()

    @staticmethod
    def _contacto_representante(datos: dict, payload: dict) -> list | None:
        """Contacto con el representante legal del RUT (usa el correo de la empresa: el RUT no trae el suyo)."""
        from services.rut_digest import contacto_representante

        contacto = contacto_representante(datos, payload.get("email"), payload.get("telefono"))
        return [contacto] if contacto else None

    @transaction.atomic
    def registrar_desde_rut(
        self,
        datos: dict,
        *,
        sobrescribir: bool = False,
        ajustes: dict | None = None,
        crear_representante: bool = True,
        contactos: list | None = None,
        cuentas_bancarias: list | None = None,
    ) -> tuple[Cliente, bool]:
        """
        Crea (o actualiza, si `sobrescribir`) un cliente a partir del resultado normalizado del RUT, ya revisado
        por el usuario. `numero_documento` va sin DV (como el NIT de las facturas XML); el DV queda en `datos_rut`.
        Contactos: si `contactos` viene (el formulario de captura), es la lista completa y se aplica la regla del
        representante legal como en la captura manual; si no, al crear se agrega el representante legal del RUT
        (si `crear_representante`) y al actualizar no se tocan los contactos.
        """
        from services.rut_digest import a_cliente, validar

        errores = validar(datos)
        if errores:
            raise ValidationError({"rut": errores})
        ident = datos["identificacion"]
        payload = a_cliente(datos)
        payload["numero_documento"] = ident["nit"]
        for campo, valor in (ajustes or {}).items():
            if campo not in AJUSTES_DESDE_RUT:
                raise ValidationError({"ajustes": [f"campo no ajustable: {campo}"]})
            payload[campo] = valor
        if payload["regimen_tributario"] not in dict(Cliente.REGIMEN):
            raise ValidationError({"ajustes": ["regimen_tributario invalido"]})
        if payload["tipo_persona"] not in dict(Cliente.TIPO_PERSONA):
            raise ValidationError({"ajustes": ["tipo_persona invalido"]})
        payload.update(datos_rut=datos, rut_verificado_en=timezone.now())

        existente = self.buscar_por_nit(ident["nit"], ident.get("dv"))
        if existente and not sobrescribir:
            raise ClienteExistenteError(existente)
        desde_formulario = contactos is not None
        if not desde_formulario and existente is None and crear_representante:
            contactos = self._contacto_representante(datos, payload)
        return self.registrar_cliente_completo(
            payload,
            contactos_raw=contactos,
            cliente_instance=existente,
            validar_representante=desde_formulario,
            cuentas_raw=cuentas_bancarias,
        )

    @transaction.atomic
    def registrar_cliente_completo(
        self,
        data: dict,
        contactos_raw: list = None,
        cliente_instance: Cliente = None,
        validar_representante: bool = False,
        cuentas_raw: list = None,
    ) -> tuple:
        """
        Orchestrates creation or update of a client and their contacts.
        If cliente_instance is provided, updates directly without upsert logic.

        `validar_representante` (default False, opt-in explicito): la
        regla de representante legal (seccion 7-10 de la mision) solo debe
        exigirse en el formulario de captura manual (ClienteViewSet, que
        pasa True). Los flujos de resolucion automatica desde documentos
        externos -- `resolver_o_crear_desde_factura_venta()` (XML de
        factura de venta) y el wrapper legacy `services.crear_cliente()`
        usado solo por tests de idempotencia -- crean un Cliente JURIDICA
        de snapshot sin datos de representante disponibles en ese momento;
        exigirla ahi habria roto ambos flujos reales sin beneficio (la
        info de representante no viene en el XML de la factura).
        """
        created = False
        data = dict(data)
        # Viajan en el serializer, no son campos del modelo.
        plantilla_uuid = data.pop("plantilla_uuid", None)
        if "cuentas_bancarias" in data:
            lista = data.pop("cuentas_bancarias")
            cuentas_raw = lista if cuentas_raw is None else cuentas_raw
        enviados = set(data)
        if cliente_instance:
            destino = cliente_instance
        else:
            # 1. Normalize and check uniqueness; upsert logic (Idempotency)
            destino = Cliente.objects.filter(
                tipo_documento=data.get("tipo_documento"),
                numero_documento=data.get("numero_documento"),
            ).first()
        data = self._sanitize_retenciones(data, destino)
        reglas = self._aplicar_plantilla(
            data, destino, plantilla_uuid, enviados, validar=validar_representante
        )
        if destino:
            cliente = self.crud.update_cliente(destino, data)
        else:
            cliente = self.crud.create_cliente(data)
            created = True

        # 1b. Las retenciones del cliente viajan a Contabilidad y a Ventas
        if created or any(campo in data for campo in self._retenciones_campos()):
            self._sincronizar_retenciones(cliente)

        # 2. Sync contacts if provided
        if contactos_raw is not None:
            self.sincronizar_contactos(cliente.id, contactos_raw)

        # 2b. Cuentas bancarias del cliente (con las que paga): lista completa, reemplaza las anteriores
        if cuentas_raw is not None:
            self.sincronizar_cuentas_bancarias(cliente, cuentas_raw)

        # 3. Representante legal -- solo si el caller opta explicitamente
        # (ver docstring), y solo al crear o cuando esta peticion toco los
        # contactos explicitamente (un PATCH que no envia 'contactos', ej.
        # solo cambia telefono, no debe romper clientes JURIDICA
        # historicos que nunca tuvieron esta regla). Se valida contra el
        # estado REAL en BD (post-sincronizacion, misma transaccion
        # atomica): si falla, transaction.atomic() revierte Cliente +
        # ContactoCliente juntos (nunca cliente incompleto).
        if validar_representante and (
            created or contactos_raw is not None or cuentas_raw is not None
        ):
            GobernanzaCliente.validar_relaciones(
                reglas or ReglasCliente(None, cliente.tipo_persona),
                cliente,
                contactos=created or contactos_raw is not None,
                cuentas=reglas is not None and (created or cuentas_raw is not None),
            )

        return cliente, created

    @staticmethod
    def _aplicar_plantilla(data, destino, plantilla_uuid, enviados, *, validar):
        """Gobernanza del cliente. Al crear (o si cambia el tipo de persona) resuelve la plantilla
        vigente del tipo, guarda en `data` la plantilla y su copia, y devuelve las reglas; al editar
        usa la copia con la que el cliente se creo. Con `validar` (captura manual) rechaza los datos
        que no cumplen. Un cliente historico sin copia devuelve None: solo rige la regla previa del
        representante legal."""
        tipo = data.get("tipo_persona") or (destino.tipo_persona if destino else None)
        cambia_tipo = destino is not None and tipo != destino.tipo_persona
        if destino is None or cambia_tipo:
            plantilla, reglas = resolver(tipo, plantilla_uuid)
            data["plantilla"] = plantilla
            data["plantilla_snapshot"] = snapshot(plantilla, reglas)
        else:
            reglas = reglas_de_snapshot(destino.plantilla_snapshot)
        if validar and reglas is not None:
            GobernanzaCliente.validar_datos(
                reglas,
                GobernanzaCliente.datos_finales(destino, data),
                None if destino is None or cambia_tipo else enviados,
            )
        return reglas

    @staticmethod
    def validar_representante_legal(cliente: Cliente) -> None:
        """
        Regla central (mision "Clientes + Cartera" seccion 9): NATURAL es
        valido sin representante; JURIDICA exige al menos un
        ContactoCliente activo marcado es_representante_legal=True.
        """
        if cliente.tipo_persona != "JURIDICA":
            return
        tiene_representante = (
            ContactoCliente.objects.filter(
                cliente_id=cliente.id,
                es_representante_legal=True,
                activo=True,
            )
            .only("id")
            .exists()
        )
        if not tiene_representante:
            raise ValidationError(
                {
                    "representante_legal": (
                        "Un cliente de tipo Persona Juridica debe tener al menos un "
                        "contacto marcado como Representante Legal."
                    )
                }
            )

    def sincronizar_contactos(self, cliente_id: int, contactos_raw: list):
        """
        Sync contacts for a client (Create/Update/Delete).
        MOVED FROM VIEWSET - Fase 0 Phantom Logic Purge.
        """
        if not isinstance(contactos_raw, list):
            return

        existing_ids = set(
            ContactoCliente.objects.filter(cliente_id=cliente_id).values_list("id", flat=True)
        )
        submitted_ids = set()

        for c_data in contactos_raw:
            if not isinstance(c_data, dict):
                continue

            # Basic validation
            nombre = str(c_data.get("nombre_completo", "")).strip()
            email = str(c_data.get("email", "")).strip()
            if not nombre or not email:
                continue

            try:
                validate_email(email)
            except DjangoValidationError:
                raise ValidationError(
                    {"contactos": [f"El correo '{email}' del contacto '{nombre}' no es valido."]}
                ) from None

            c_id = c_data.get("id")
            if c_id not in (None, ""):
                try:
                    c_id = int(c_id)
                except TypeError, ValueError:
                    raise ValidationError(
                        {"contactos": [f"El id de contacto '{c_id}' no es valido."]}
                    ) from None
            if c_id and c_id in existing_ids:
                # Update
                contacto = ContactoCliente.objects.get(id=c_id)
                payload = self._clean_payload(c_data)
                self.contacto_crud.update_contacto(contacto, payload)
                submitted_ids.add(int(c_id))
            else:
                # Create
                payload = self._clean_payload(c_data)
                payload["cliente_id"] = cliente_id
                new_c = self.contacto_crud.create_contacto(payload)
                submitted_ids.add(new_c.id)

        # Delete removed contacts
        to_delete = existing_ids - submitted_ids
        if to_delete:
            ContactoCliente.objects.filter(id__in=to_delete).delete()

    @staticmethod
    def sincronizar_cuentas_bancarias(cliente: Cliente, cuentas_raw: list) -> None:
        """
        Cuentas bancarias con las que paga el cliente (alta/edicion/baja). `cuentas_raw` es la lista completa:
        una cuenta con `uuid` existente se actualiza, una sin uuid se crea y las que no vienen se eliminan.
        Cada cuenta exige banco, tipo (AHORROS | CORRIENTE) y numero de al menos 6 digitos; el numero es unico
        en todo el sistema porque Bancos lo usa para reconocer quien pago.
        """
        if not isinstance(cuentas_raw, list):
            return
        tipos = dict(ClienteCuentaBancaria.TIPO_CUENTA_BANCARIA)
        existentes = {str(c.uuid): c for c in ClienteCuentaBancaria.objects.filter(cliente=cliente)}
        conservadas = set()
        errores = []
        limpias = []
        for i, c in enumerate(cuentas_raw, start=1):
            if not isinstance(c, dict):
                continue
            banco = str(c.get("banco") or "").strip()
            numero = str(c.get("numero_cuenta") or "").strip()
            tipo = str(c.get("tipo_cuenta") or "").strip().upper()
            if not (banco or numero):
                continue  # fila vacia del formulario
            if not banco:
                errores.append(f"Cuenta {i}: falta el nombre del banco.")
            if tipo not in tipos:
                errores.append(f"Cuenta {i}: el tipo debe ser Ahorros o Corriente.")
            if len(re.sub(r"\D", "", numero)) < 6:
                errores.append(f"Cuenta {i}: el numero de cuenta debe tener al menos 6 digitos.")
            limpias.append(
                {
                    "uuid": str(c.get("uuid") or ""),
                    "banco": banco[:100],
                    "tipo_cuenta": tipo,
                    "numero_cuenta": numero[:50],
                    "titular": str(c.get("titular") or "").strip()[:180],
                    "activo": bool(c.get("activo", True)),
                }
            )
        if errores:
            raise ValidationError({"cuentas_bancarias": errores})
        for datos in limpias:
            uuid_cuenta = datos.pop("uuid")
            if uuid_cuenta in existentes:
                ClienteCuentaBancariaCRUDService.update_cuenta(existentes[uuid_cuenta], datos)
                conservadas.add(uuid_cuenta)
            else:
                nueva = ClienteCuentaBancariaCRUDService.create_cuenta(
                    {**datos, "cliente": cliente}
                )
                conservadas.add(str(nueva.uuid))
        for uuid_cuenta, cuenta in existentes.items():
            if uuid_cuenta not in conservadas:
                ClienteCuentaBancariaCRUDService.delete_cuenta(cuenta)

    def _sanitize_retenciones(self, payload: dict, instancia: Cliente | None = None) -> dict:
        """
        Zero Trust: deja coherentes las retenciones capturadas en el cliente (segun su RUT).
        Un PATCH que no las toca no las reinicia (antes cualquier edicion, p. ej. cambiar el
        email, las borraba): lo que no llega se toma de la instancia.
        """
        from apps.contabilidad.services.retenciones_service import RetencionesService

        return RetencionesService.depurar_retenciones_tercero(payload, instancia)

    @staticmethod
    def _retenciones_campos() -> tuple:
        from apps.contabilidad.services.retenciones_service import RetencionesService

        return RetencionesService.CAMPOS_RETENCION_TERCERO

    @staticmethod
    def _sincronizar_retenciones(cliente: Cliente) -> None:
        """Refleja las retenciones del cliente en Contabilidad (`ConfiguracionRetenciones`) y
        recalcula las ventas en BORRADOR del cliente, que son las unicas que aun pueden cambiar."""
        from apps.contabilidad.services.retenciones_service import RetencionesService
        from apps.ventas.services.retenciones import VentaRetencionesService

        RetencionesService.sincronizar_configuracion_tercero(
            tercero=cliente, tipo_tercero="CLIENTE", naturaleza="VENTA"
        )
        VentaRetencionesService.refrescar_borradores_de_cliente(cliente)

    def _clean_payload(self, data: dict) -> dict:
        """Removes metadata fields before DB save."""
        p = dict(data)
        p.pop("id", None)
        p.pop("empresa", None)
        p.pop("empresa_id", None)
        p.pop("cliente", None)
        return p


class CarteraBusinessService:
    """Orchestration and Business logic for Cartera."""

    def __init__(self):
        self.crud = CarteraCRUDService()
        self.selector = CarteraSelector()

    @staticmethod
    @transaction.atomic
    def registrar_cartera(data: dict):
        """
        Idempotent registration of a Cartera record from invoice synchronization.
        """
        from ..models import Cartera

        cliente_id = data.get("cliente_id")
        cliente = Cliente.objects.filter(id=cliente_id).first()
        if not cliente:
            raise ValidationError({"cliente": ["El cliente especificado no existe."]})

        numero_factura = data.get("numero_factura")

        cartera, created = Cartera.objects.get_or_create(
            cliente=cliente,
            numero_factura=numero_factura,
            defaults={
                "factura_uuid": data.get("factura_uuid"),
                "fecha_emision": data.get("fecha_emision"),
                "fecha_vencimiento": data.get("fecha_vencimiento"),
                "valor_total": data.get("valor_total"),
                "valor_pagado": data.get("valor_pagado", 0),
                "observaciones": data.get("observaciones", ""),
            },
        )

        if not created:
            cartera.factura_uuid = data.get("factura_uuid", cartera.factura_uuid)
            cartera.fecha_emision = data.get("fecha_emision", cartera.fecha_emision)
            cartera.fecha_vencimiento = data.get("fecha_vencimiento", cartera.fecha_vencimiento)
            cartera.valor_total = data.get("valor_total", cartera.valor_total)
            if "valor_pagado" in data:
                cartera.valor_pagado = data.get("valor_pagado")
            if "observaciones" in data:
                cartera.observaciones = data.get("observaciones")
            cartera.save()

        return cartera, created

    @staticmethod
    def _materializar_desde_factura(factura_uuid: str):
        """
        Fase 3 de PLAN_SSOT_PAGOS_FACTURACION.md: simetrico a CuentasPagarBusinessService.
        _materializar_desde_factura() (compras) -- si `factura_uuid` corresponde a una
        Factura(VENTA) real sin Cartera vinculada aun, la materializa de forma idempotente
        (get_or_create) para poder operar sobre ella (abonar desde el boton de la Factura, que
        no tiene por que saber si ya existe una fila de Cartera). Retorna None si el uuid no
        corresponde a ninguna Factura de venta real, o no tiene como identificar al cliente
        (ni `cliente_uuid` ni NIT/razon social de receptor en la factura).

        Fase 4: si la factura aun no tiene `cliente_uuid` pero si trae NIT/razon social del
        receptor (ingesta XML/correo), resuelve o crea el Cliente -- igual que ya hacia el lado
        de compras (`ProveedorBusinessService.resolver_o_crear_desde_factura_compra`). Sin esto,
        un abono sobre una factura de venta sin cliente vinculado caia al camino directo de
        `PagoFacturaService` sin dejar ningun registro que Contabilidad pueda leer.
        """
        from apps.facturas.models import Factura

        from ..models import Cartera

        factura = (
            Factura.objects.filter(uuid=factura_uuid, naturaleza="VENTA")
            .exclude(tipo=Factura.TipoFactura.NC)  # G2-01: una NC nunca es deuda
            .exclude(estado__in=(Factura.Estado.ANULADA, Factura.Estado.RECHAZADA))
            .only(
                "id",
                "uuid",
                "numero",
                "cliente_uuid",
                "receptor_nit",
                "receptor_razon_social",
                "total",
                "fecha_emision",
                "payment_due_date",
            )
            .first()
        )
        if not factura:
            return None

        cliente = None
        if factura.cliente_uuid:
            cliente = (
                Cliente.objects.filter(uuid=factura.cliente_uuid).only("id", "dias_credito").first()
            )
        elif factura.receptor_nit and factura.receptor_razon_social:
            # La factura aun no esta ligada a un cliente (ingesta por XML/correo): se resuelve
            # por el NIT del receptor, o se crea con los datos de la factura.
            cliente, _creado = ClienteBusinessService.resolver_o_crear_desde_factura_venta(
                factura.receptor_nit, factura.receptor_razon_social
            )
        if not cliente:
            return None

        fecha_emision = factura.fecha_emision.date() if factura.fecha_emision else None
        cartera, _created = Cartera.objects.get_or_create(
            cliente=cliente,
            numero_factura=factura.numero,
            defaults={
                "factura_uuid": factura.uuid,
                "fecha_emision": fecha_emision or factura.payment_due_date,
                "fecha_vencimiento": vence_para_cartera(factura, cliente, fecha_emision),
                "valor_total": factura.total,
            },
        )
        if not cartera.factura_uuid:
            cartera.factura_uuid = factura.uuid
            cartera.save(update_fields=["factura_uuid"])
        return cartera

    @staticmethod
    def resolver_cartera(cartera_uuid: str):
        """
        Resuelve una Cartera por uuid aceptando los 2 origenes posibles del listado unificado:
        (a) uuid de una Cartera real, o (b) uuid de una Factura(VENTA) sin Cartera aun -- se
        materializa antes de devolverla. Mismo patron que CuentasPagarBusinessService.
        resolver_cuenta_pagar() (compras).
        """
        from ..models import Cartera

        cartera = Cartera.objects.filter(uuid=cartera_uuid).first()
        if cartera:
            return cartera
        return CarteraBusinessService._materializar_desde_factura(cartera_uuid)

    @staticmethod
    @transaction.atomic
    def registrar_abono(
        cartera_uuid, monto, fecha=None, origen: str = "MANUAL", contabilizar: bool = True
    ) -> tuple:
        """Abono simple: devuelve `(cartera, monto)`. Ver `aplicar_abono` para el detalle."""
        cartera, monto, _pago = CarteraBusinessService.aplicar_abono(
            cartera_uuid, monto, fecha=fecha, origen=origen, contabilizar=contabilizar
        )
        return cartera, monto

    @staticmethod
    @transaction.atomic
    def aplicar_abono(
        cartera_uuid,
        monto,
        fecha=None,
        origen: str = "MANUAL",
        contabilizar: bool = True,
        detalle: dict | None = None,
    ) -> tuple:
        """
        Atomic payment/abono registration on a Cartera record with locking.
        Devuelve `(cartera, monto, pago_cliente)`; `detalle` son campos extra del `PagoCliente`
        (medio, referencia, grupo, usuarios...) que fija `PagoCarteraService`. En los origenes de
        `ORIGENES_CON_AJUSTE`, `monto` es lo recibido y se abona `valor_a_aplicar` (el devuelto).

        Plan de Cartera (2026-11-11): Cartera es la UNICA escritora del pago de las facturas de
        venta; `Factura.valor_pagado/estado_pago` son su proyeccion y solo se escriben desde aqui.

        Fase 2 de PLAN_SSOT_PAGOS_FACTURACION.md: con `factura_uuid`, la escritura real ocurre en
        `PagoFacturaService` (Factura.valor_pagado/estado_pago -- la autoridad real); esta fila de
        Cartera queda como un ESPEJO de la Factura (muchos consumidores todavia la leen directo).

        Fase 3: `cartera_uuid` tambien acepta el uuid de una Factura(VENTA) sin Cartera aun
        (se materializa via resolver_cartera()) -- el boton "Abonar" de la Factura no necesita
        saber si ya existe una fila de Cartera.
        """
        from decimal import Decimal

        from ..models import Cartera

        if monto is None or Decimal(str(monto)) <= Decimal("0"):
            raise ValidationError({"monto": ["El monto del abono debe ser mayor a cero."]})

        monto = Decimal(str(monto))

        resuelta = CarteraBusinessService.resolver_cartera(cartera_uuid)
        cartera = (
            Cartera.objects.select_for_update().filter(pk=resuelta.pk).first() if resuelta else None
        )
        if not cartera:
            raise ValidationError({"detail": "La obligacion de cartera no existe."})

        if cartera.estado_pago == "PAGADA":
            raise ValidationError({"detail": "La obligacion ya esta pagada en su totalidad."})

        factura = None
        if cartera.factura_uuid:
            from apps.facturas.models import Factura

            factura = Factura.objects.select_for_update().filter(uuid=cartera.factura_uuid).first()

        limite = factura.saldo if factura else cartera.saldo
        detalle = dict(detalle or {})
        if origen in ORIGENES_CON_AJUSTE:
            # El saldo de Cartera descuenta las retenciones; el de la factura no.
            cobrable = min(
                cartera.valor_total - cartera.retenciones_de_la_factura() - cartera.valor_pagado,
                limite,
            )
            if cobrable <= Decimal("0"):
                raise ValidationError({"monto": ["La obligacion no tiene saldo por cobrar."]})
            recibido, monto = monto, valor_a_aplicar(monto, cobrable)
            if monto != recibido:
                detalle.setdefault("valor_recibido", recibido)
                nota = f"Recibido {recibido}, abonado el saldo {monto}."
                previas = detalle.get("observaciones", "")
                detalle["observaciones"] = f"{nota} {previas}".strip()[:300]

        if monto > limite:
            raise ValidationError(
                {"monto": [f"El abono ({monto}) no puede ser mayor al saldo pendiente ({limite})."]}
            )

        if factura:
            from apps.facturas.services.pagos_service import PagoFacturaService

            factura = PagoFacturaService.registrar_abono(factura, monto, bloquear=False)
            cartera.valor_pagado = factura.valor_pagado
        else:
            cartera.valor_pagado += monto
        cartera.save()
        # G6-02: el detalle fechado del cobro es lo que Contabilidad lee para el asiento.
        from django.utils import timezone

        from ..models import PagoCliente

        pago = PagoCliente.objects.create(
            cartera=cartera,
            fecha=fecha or timezone.localdate(),
            monto=monto,
            origen=origen,
            contabilizar=contabilizar,
            **detalle,
        )

        return cartera, monto, pago

    @staticmethod
    def agregar_nota(cartera_uuid, texto: str, usuario=None, tipo: str = "SEGUIMIENTO"):
        """
        Registra una anotacion de seguimiento sobre una obligacion de
        Cartera (mision "Clientes + Cartera" seccion 29-30). Append-only --
        nunca actualiza/borra notas existentes, ni el campo `observaciones`
        legado de `Cartera` (siguen siendo dos cosas distintas).
        """
        from ..models import Cartera, CarteraNota

        texto = str(texto or "").strip()
        if not texto:
            raise ValidationError({"texto": ["El texto de la nota es requerido."]})

        cartera = Cartera.objects.filter(uuid=cartera_uuid).only("id").first()
        if not cartera:
            raise ValidationError({"detail": "La obligacion de cartera no existe."})

        return CarteraNota.objects.create(
            cartera=cartera,
            usuario=usuario,
            tipo=tipo,
            texto=texto,
        )

    @staticmethod
    @transaction.atomic
    def revertir_abono_desde_conciliacion_bancaria(factura_uuid, monto, motivo=""):
        """
        Reverso (B-07) de un abono hecho por Bancos: se borro/redujo la aplicacion o se
        des-concilio el movimiento. Resta `monto` de lo pagado (nunca mas de lo pagado) y deja
        una CarteraNota con el motivo. Igual que el abono: nunca propaga una excepcion al caller.
        Retorna la Cartera, o None si no hay nada que revertir.
        """
        from decimal import Decimal

        from ..models import Cartera, CarteraNota

        try:
            monto = Decimal(str(monto or "0"))
        except Exception:
            return None
        if monto <= Decimal("0"):
            return None

        cartera = Cartera.objects.select_for_update().filter(factura_uuid=factura_uuid).first()
        if cartera is None or cartera.valor_pagado <= Decimal("0"):
            return None

        from apps.facturas.models import Factura
        from apps.facturas.services.pagos_service import PagoFacturaService

        factura = Factura.objects.select_for_update().filter(uuid=factura_uuid).first()
        if factura:
            factura = PagoFacturaService.revertir_abono(factura, monto, bloquear=False)
            reverso = cartera.valor_pagado - factura.valor_pagado
            cartera.valor_pagado = factura.valor_pagado
        else:
            reverso = min(monto, cartera.valor_pagado)
            cartera.valor_pagado -= reverso
        cartera.save()
        CarteraNota.objects.create(
            cartera=cartera,
            tipo="OTRO",
            texto=f"Reverso de abono bancario por {reverso}. {motivo}".strip(),
        )
        if reverso > Decimal("0"):
            from django.utils import timezone

            from ..models import PagoCliente

            PagoCliente.objects.create(
                cartera=cartera,
                fecha=timezone.localdate(),
                monto=-reverso,
                origen="BANCOS",
                observaciones=(motivo or "Reverso de abono bancario")[:300],
            )
        return cartera

    @staticmethod
    @transaction.atomic
    def registrar_abono_desde_conciliacion_bancaria(factura_uuid, monto, fecha=None):
        """
        DEUDA-C03 "Clientes + Cartera" (decision del usuario, 2026-09-11):
        Bancos es la unica fuente que dispara este metodo, al conciliar una
        TransaccionBancaria contra una Factura de VENTA (ver
        apps/bancos/services/crud_service.py::conciliar_transaccion()).
        Cartera queda como la UNICA SSoT real de pagos -- nunca se vuelve a
        inferir el pago solo del enum Factura.estado_pago.

        Resuelve o crea la Cartera asociada (mismo patron get_or_create ya
        usado en CarteraViewSet.render_offcanvas_abono_factura()) y aplica
        el abono via registrar_abono() -- reutiliza sus guards existentes
        (select_for_update, no-sobrepago, no-doble-pago), nunca los duplica.

        Disenado para NUNCA propagar una excepcion al caller (Bancos): una
        discrepancia de Cartera no debe bloquear ni revertir una
        conciliacion bancaria ya validada por su propio dominio. Por eso el
        monto se acota al saldo disponible en vez de fallar por sobrepago
        -- una diferencia de centavos entre el monto bancario real y el
        saldo de Cartera (por redondeos u otros movimientos) no debe
        impedir la sincronizacion del grueso del pago.

        Retorna None si la factura no es de naturaleza VENTA (Cartera es
        CxC, no CxP -- las compras se gestionan en `proveedores`), no tiene
        cliente vinculado, o el monto es <= 0. Nunca lanza ValidationError
        hacia el caller.
        """
        from decimal import Decimal

        from django.utils import timezone as tz

        from apps.facturas.models import Factura

        from ..models import Cartera

        try:
            monto = Decimal(str(monto or "0"))
        except Exception:
            return None
        if monto <= Decimal("0"):
            return None

        factura = (
            Factura.objects.filter(
                uuid=factura_uuid,
                naturaleza="VENTA",
            )
            .exclude(tipo=Factura.TipoFactura.NC)  # G2-01: una NC nunca es deuda
            .exclude(estado__in=(Factura.Estado.ANULADA, Factura.Estado.RECHAZADA))
            .only(
                "id",
                "uuid",
                "numero",
                "total",
                "payment_due_date",
                "fecha_emision",
                "cliente_uuid",
            )
            .first()
        )
        if not factura or not factura.cliente_uuid:
            return None

        cartera = Cartera.objects.filter(factura_uuid=factura.uuid).first()
        if not cartera:
            cliente = (
                Cliente.objects.filter(uuid=factura.cliente_uuid).only("id", "dias_credito").first()
            )
            if not cliente:
                return None
            hoy = fecha or tz.now().date()
            fecha_emision = fecha_local(factura.fecha_emision)
            cartera = Cartera.objects.create(
                cliente=cliente,
                numero_factura=factura.numero[:50],
                factura_uuid=factura.uuid,
                fecha_emision=fecha_emision or hoy,
                fecha_vencimiento=vence_para_cartera(factura, cliente, hoy),
                valor_total=factura.total or Decimal("0"),
            )

        if cartera.estado_pago == "PAGADA":
            return cartera

        monto_aplicable = min(monto, cartera.saldo)
        if monto_aplicable <= Decimal("0"):
            return cartera

        cartera, _ = CarteraBusinessService.registrar_abono(
            cartera_uuid=cartera.uuid,
            monto=monto_aplicable,
            fecha=fecha or tz.now().date(),
            origen="BANCOS",
        )
        return cartera

    @staticmethod
    def registrar_factura_vencida(factura):
        """
        Registra en Cartera una factura de VENTA sin pagar cuyo plazo ya vencio: la fecha que ella
        declara o, si no trae, emision + `Cliente.dias_credito`. Deja una nota con el atraso
        detectado. Idempotente (una factura que ya tiene Cartera no se toca: sus abonos mandan) y
        nunca propaga una excepcion al caller (la ingesta de facturas no debe fallar por esto).

        Devuelve la Cartera creada o None (no vence, sin plazo declarado, pagada o ya registrada).
        """
        from django.db import IntegrityError

        from apps.facturas.models import Factura

        from ..models import Cartera, CarteraNota
        from .vencimiento import dias_de_atraso, vencimiento_efectivo

        try:
            if (
                factura.naturaleza != Factura.Naturaleza.VENTA
                # CAR-002 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): una
                # Nota Credito/Debito no es una venta nueva por cobrar -- sin este filtro,
                # cualquier NC/ND que llegara con estado_pago=NO_PAGADA (su default) y pareciera
                # vencida generaba una fila de Cartera basura (NC139, real en produccion).
                or factura.tipo != Factura.TipoFactura.FE
                or factura.estado in (Factura.Estado.ANULADA, Factura.Estado.RECHAZADA)
                or not factura.cliente_uuid
                or factura.estado_pago != Factura.EstadoPago.NO_PAGADA
                # Ejercicios anuales (Fase 0): una venta anterior o igual al corte de saldos
                # iniciales ya esta resumida en la apertura; no es deuda "vencida" de este año.
                or es_anterior_o_igual_al_corte(factura.fecha_emision)
            ):
                return None
            cliente = (
                Cliente.objects.filter(uuid=factura.cliente_uuid).only("id", "dias_credito").first()
            )
            if not cliente:
                return None
            vence, origen = vencimiento_efectivo(
                factura.fecha_emision, factura.payment_due_date, cliente.dias_credito
            )
            atraso = dias_de_atraso(vence)
            if not atraso:
                return None
            if (
                Cartera.objects.filter(factura_uuid=factura.uuid).exists()
                or Cartera.objects.filter(
                    cliente=cliente, numero_factura__iexact=factura.numero[:50]
                ).exists()
            ):
                return None
            emision = factura.fecha_emision
            emision = timezone.localtime(emision).date() if hasattr(emision, "date") else emision
            with transaction.atomic():
                cartera = Cartera.objects.create(
                    cliente=cliente,
                    numero_factura=factura.numero[:50],
                    factura_uuid=factura.uuid,
                    fecha_emision=emision,
                    fecha_vencimiento=vence,
                    valor_total=factura.total,
                )
                detalle = (
                    "la fecha de vencimiento de la factura"
                    if origen == "FACTURA"
                    else f"el plazo de {cliente.dias_credito} dias del cliente"
                )
                CarteraNota.objects.create(
                    cartera=cartera,
                    tipo="OTRO",
                    texto=(
                        f"Vencida automaticamente: vencio el {vence:%d/%m/%Y} segun {detalle}; "
                        f"lleva {atraso} dias de atraso."
                    ),
                )
            return cartera
        except IntegrityError:
            return None  # otra ejecucion la registro al mismo tiempo
        except Exception:
            logger.exception(
                "cartera: no se pudo evaluar el vencimiento de la factura %s", factura.pk
            )
            return None

    @staticmethod
    def sincronizar_facturas_vencidas() -> dict:
        """
        Recorre las facturas de VENTA sin pagar, vinculadas a un cliente y vencidas que aun no
        tienen Cartera, y las registra. La corre la tarea diaria: una factura puede vencer sin que
        nadie la toque, o el cliente pudo cambiar su plazo despues de cargada.
        """
        from apps.facturas.models import Factura

        from ..models import Cartera
        from .vencimiento import anotar_vencimiento

        hoy = timezone.localdate()
        con_cartera = Cartera.objects.filter(factura_uuid__isnull=False).values("factura_uuid")
        candidatas = (
            anotar_vencimiento(
                Factura.objects.filter(
                    naturaleza=Factura.Naturaleza.VENTA,
                    estado_pago=Factura.EstadoPago.NO_PAGADA,
                    cliente_uuid__isnull=False,
                    fecha_emision__date__gt=fecha_corte_saldos_iniciales(),
                ).exclude(estado__in=(Factura.Estado.ANULADA, Factura.Estado.RECHAZADA))
            )
            .filter(vence__lt=hoy)
            .exclude(uuid__in=con_cartera)
        )
        revisadas = registradas = 0
        for factura in candidatas.iterator():
            revisadas += 1
            if CarteraBusinessService.registrar_factura_vencida(factura):
                registradas += 1
        return {"revisadas": revisadas, "registradas": registradas}

    @staticmethod
    def sincronizar_pago_factura(factura):
        """
        Una factura de VENTA registrada como PAGADA sale de Cartera de inmediato: la obligacion que
        ya tenga (SSoT de los saldos) se salda por lo que faltaba y queda una nota. Sin fila de
        Cartera no hay nada que cerrar: el listado ya toma el estado de la factura. Nunca propaga
        una excepcion al caller (guardar la factura no debe fallar por Cartera).
        """
        from decimal import Decimal

        from apps.facturas.models import Factura

        from ..models import Cartera, CarteraNota

        try:
            if (
                factura.naturaleza != Factura.Naturaleza.VENTA
                or factura.estado_pago != Factura.EstadoPago.PAGADA
            ):
                return None
            with transaction.atomic():
                cartera = (
                    Cartera.objects.select_for_update().filter(factura_uuid=factura.uuid).first()
                )
                if not cartera or cartera.estado_pago == "PAGADA":
                    return cartera
                saldado = cartera.saldo
                cartera.valor_pagado = cartera.valor_total
                cartera.save()
                CarteraNota.objects.create(
                    cartera=cartera,
                    tipo="OTRO",
                    texto=(
                        "Pagada: la factura se registro como pagada"
                        + (f" (saldo saldado: {saldado:,.2f})." if saldado > Decimal("0") else ".")
                    ),
                )
            return cartera
        except Exception:
            logger.exception("cartera: no se pudo sincronizar el pago de la factura %s", factura.pk)
            return None
