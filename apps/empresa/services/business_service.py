"""
Reglas de negocio de Empresa, Sede, Area y MailInboxConfig sobre las primitivas CRUD.

En crm_sintel cada metodo recibia `empresa_id` para el DSV anti-IDOR; en
single-tenant se conserva la validacion de existencia del objeto.
"""

import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.empresa.models import Area, Empresa, MailInboxConfig, Sede
from services.maildigester import maildigester_test_connection
from services.security.crypto import encrypt_password

from .crud_service import (
    actualizar_area_db,
    actualizar_empresa_db,
    actualizar_mailinbox_db,
    actualizar_sede_db,
    crear_area_db,
    crear_empresa_db,
    crear_mailinbox_db,
    crear_sede_db,
    eliminar_area_db,
    eliminar_mailinbox_db,
    eliminar_sede_db,
)
from .mailbox_provider import MailboxCredentialsError, build_mailbox_config

# Nombre legible de los campos que trae el RUT (para mostrar "que cambia" antes de actualizar la empresa).
ETIQUETAS_RUT = {
    "razon_social": "Razón social",
    "nit": "NIT",
    "dv": "Dígito de verificación",
    "direccion": "Dirección",
    "ciudad": "Ciudad",
    "departamento": "Departamento",
    "codigo_postal": "Código postal",
    "email": "Correo",
    "email_contacto": "Correo de contacto",
    "telefono": "Teléfono",
    "telefono_alterno": "Teléfono alterno",
    "regimen_tributario": "Régimen tributario",
    "ciiu_principal": "Actividad principal (CIIU)",
    "ciiu_secundario": "Actividad secundaria (CIIU)",
    "otras_actividades_ciiu": "Otras actividades (CIIU)",
    "responsable_iva": "Responsable de IVA",
    "gran_contribuyente": "Gran contribuyente",
    "autoretenedor": "Autorretenedor",
    "es_retenedor": "Agente retenedor",
    "responsabilidades_rut": "Responsabilidades del RUT",
    "representante_legal_nombre": "Representante legal",
    "representante_legal_documento": "Documento del representante",
    "representante_legal_desde": "Representante desde",
    "direccion_seccional": "Dirección seccional (DIAN)",
    "numero_formulario_rut": "N.º de formulario del RUT",
    "fecha_inicio_actividad": "Inicio de la actividad",
    "nombre_comercial": "Nombre comercial",
    "sigla": "Sigla",
}

# Campos de la empresa que el usuario puede corregir al cargarla desde el RUT (revision en el formulario).
AJUSTES_DESDE_RUT = (
    "razon_social",
    "direccion",
    "ciudad",
    "departamento",
    "nombre_comercial",
    "sigla",
    "tipo_persona",
    "pais",
    "codigo_municipio",
    "direccion_seccional",
    "fecha_inicio_actividad",
    "responsabilidades_rut",
    "representante_legal_nombre",
    "representante_legal_tipo_documento",
    "representante_legal_documento",
    "representante_legal_desde",
    "numero_formulario_rut",
    "codigo_postal",
    "email",
    "email_contacto",
    "telefono",
    "telefono_alterno",
    "regimen_tributario",
    "ciiu_principal",
    "ciiu_secundario",
    "otras_actividades_ciiu",
    "responsable_iva",
    "gran_contribuyente",
    "autoretenedor",
    "es_retenedor",
    "website",
    "moneda",
    "activa",
)


class EmpresaExistenteError(Exception):
    """La empresa central ya esta configurada; el llamador decide si la sobrescribe con el RUT."""

    def __init__(self, empresa: Empresa) -> None:
        super().__init__(f"ya existe la empresa {empresa.nit}")
        self.empresa = empresa


class EmpresaService:
    @staticmethod
    @transaction.atomic
    def get_or_create_empresa(data: dict) -> Empresa:
        empresa = Empresa.get_solo()
        if empresa:
            return empresa
        return crear_empresa_db(data)

    @staticmethod
    @transaction.atomic
    def update_empresa(data: dict) -> Empresa:
        empresa = Empresa.get_solo()
        if not empresa:
            raise Empresa.DoesNotExist("No existe empresa configurada.")
        return actualizar_empresa_db(empresa, data)

    @staticmethod
    @transaction.atomic
    def registrar_desde_rut(
        datos: dict, *, sobrescribir: bool = False, ajustes: dict | None = None
    ) -> tuple[Empresa, bool]:
        """
        Crea (o actualiza, si `sobrescribir`) la empresa central con el resultado normalizado del RUT, ya revisado
        por el usuario. `nit` va sin DV (el DV en `dv`). No toca logo, moneda, website ni owner_email de una empresa
        existente salvo que lleguen como ajustes. Retorna (empresa, creada).
        """
        from services.rut_digest import a_empresa, validar

        errores = validar(datos)
        if errores:
            raise ValidationError({"rut": errores})
        payload = a_empresa(datos)
        for campo, valor in (ajustes or {}).items():
            if campo not in AJUSTES_DESDE_RUT:
                raise ValidationError({"ajustes": [f"campo no ajustable: {campo}"]})
            payload[campo] = valor
        for campo_fecha in ("fecha_inicio_actividad", "representante_legal_desde"):
            if payload.get(campo_fecha) == "":  # casilla de fecha vacia del formulario
                payload[campo_fecha] = None
        payload.update(datos_rut=datos, rut_verificado_en=timezone.now())

        empresa = Empresa.get_solo()
        if empresa and not sobrescribir:
            raise EmpresaExistenteError(empresa)
        if empresa:
            return actualizar_empresa_db(empresa, payload), False
        return crear_empresa_db(payload), True

    @staticmethod
    def avisos_tributarios_rut(datos: dict, *, ajustes: dict | None = None) -> list[dict]:
        """Que implica para los recibos de la DIAN (F-2593, F-350) que el RUT nuevo cambie el regimen, la actividad o
        las responsabilidades (plan DIAN 2.5). Solo informa: no deduce el grupo del SIMPLE desde el CIIU (eso lo
        confirma el contador). [{codigo, titulo, detalle}]; vacio sin empresa o sin cambios con efecto tributario."""
        from services.rut_digest import a_empresa

        empresa = Empresa.get_solo()
        if empresa is None:
            return []
        nuevo = a_empresa(datos)
        for campo, valor in (ajustes or {}).items():
            if campo in AJUSTES_DESDE_RUT:
                nuevo[campo] = valor

        def antes(campo):
            return getattr(empresa, campo, None) or ""

        def despues(campo):
            return nuevo.get(campo) or ""

        def ciiu_set(fuente):
            return {
                c
                for c in [
                    fuente("ciiu_secundario"),
                    *re.split(r"[,\s]+", fuente("otras_actividades_ciiu")),
                ]
                if c
            }

        avisos: list[dict] = []
        reg_a, reg_d = antes("regimen_tributario"), despues("regimen_tributario")
        if reg_a == "SIMPLE" and reg_d and reg_d != "SIMPLE":
            avisos.append(
                {
                    "codigo": "sale_del_simple",
                    "titulo": "El RUT ya no tiene la responsabilidad 47 (Régimen SIMPLE)",
                    "detalle": (
                        f"Régimen {reg_a} → {reg_d}. Desde la fecha del cambio no se presentan más recibos F-2593: "
                        "el impuesto se liquida en el régimen ordinario (renta, IVA y retenciones). Confirmar con el "
                        "contador el último bimestre a presentar."
                    ),
                }
            )
        elif reg_d == "SIMPLE" and reg_a and reg_a != "SIMPLE":
            avisos.append(
                {
                    "codigo": "entra_al_simple",
                    "titulo": "El RUT agrega la responsabilidad 47 (Régimen SIMPLE)",
                    "detalle": (
                        f"Régimen {reg_a} → SIMPLE: desde el año de la inscripción se presentan los anticipos "
                        "bimestrales F-2593. El contador confirma el grupo (art. 908 E.T.) y la tarifa."
                    ),
                }
            )
        ciiu_a, ciiu_d = antes("ciiu_principal"), despues("ciiu_principal")
        if ciiu_d and ciiu_a != ciiu_d:
            avisos.append(
                {
                    "codigo": "ciiu_principal",
                    "titulo": "Cambia la actividad principal (CIIU)",
                    "detalle": (
                        f"CIIU {ciiu_a or '(vacío)'} → {ciiu_d}. Puede cambiar el grupo del SIMPLE (art. 908 E.T.) y "
                        "con él la tarifa de la casilla 36, la actividad del ICA (casilla 91) y la tarifa ICA que "
                        "reporta cada municipio. El contador confirma el grupo antes del siguiente F-2593."
                    ),
                }
            )
        sec_a, sec_d = ciiu_set(antes), ciiu_set(despues)
        if sec_d and sec_a != sec_d:
            avisos.append(
                {
                    "codigo": "ciiu_secundarias",
                    "titulo": "Cambian las actividades secundarias (CIIU)",
                    "detalle": (
                        f"{', '.join(sorted(sec_a)) or '(ninguna)'} → {', '.join(sorted(sec_d))}. Revisar que la "
                        "hoja 2 del F-2593 (ICA por actividad y municipio) use las actividades vigentes."
                    ),
                }
            )
        for campo, codigo, efecto in (
            (
                "responsable_iva",
                "responsable_iva",
                "el IVA del F-2593 (casillas 66-79) y la facturación con IVA",
            ),
            ("es_retenedor", "agente_retenedor", "la obligación de declarar retenciones (F-350)"),
            ("autoretenedor", "autorretenedor", "las autorretenciones del F-350"),
        ):
            if campo not in nuevo:
                continue
            a, d = bool(getattr(empresa, campo, False)), bool(nuevo[campo])
            if a != d:
                avisos.append(
                    {
                        "codigo": codigo,
                        "titulo": f"{ETIQUETAS_RUT[campo]}: {'Sí' if a else 'No'} → {'Sí' if d else 'No'}",
                        "detalle": f"Cambia {efecto}. Confirmar con el contador desde qué periodo aplica.",
                    }
                )
        return avisos

    @staticmethod
    def cambios_desde_rut(datos: dict, *, ajustes: dict | None = None) -> list[dict]:
        """Vista previa de `registrar_desde_rut(sobrescribir=True)`: que campos de la Empresa cambiarian con este RUT,
        sin guardar nada. [{campo, etiqueta, antes, despues}] con antes/despues ya legibles. Vacio si no hay empresa."""
        from apps.empresa.services.certificado_service import _legible
        from services.rut_digest import a_empresa, validar

        errores = validar(datos)
        if errores:
            raise ValidationError({"rut": errores})
        empresa = Empresa.get_solo()
        if empresa is None:
            return []
        payload = a_empresa(datos)
        for campo, valor in (ajustes or {}).items():
            if campo not in AJUSTES_DESDE_RUT:
                raise ValidationError({"ajustes": [f"campo no ajustable: {campo}"]})
            payload[campo] = valor
        cambios = []
        for campo, nuevo in payload.items():
            actual = getattr(empresa, campo, None)
            if nuevo in ("", None) and campo in (
                "fecha_inicio_actividad",
                "representante_legal_desde",
            ):
                nuevo = None
            if hasattr(actual, "isoformat") and isinstance(nuevo, str):
                actual = actual.isoformat()
            if (actual or "") == (nuevo or "") and not isinstance(nuevo, bool):
                continue
            if isinstance(nuevo, bool) and bool(actual) == nuevo:
                continue
            cambios.append(
                {
                    "campo": campo,
                    "etiqueta": ETIQUETAS_RUT.get(campo, campo),
                    **_legible({"antes": actual, "despues": nuevo}),
                }
            )
        return cambios

    @staticmethod
    @transaction.atomic
    def upsert_empresa(data: dict) -> tuple[Empresa, bool]:
        """Crea la empresa si no existe o la actualiza. Retorna (empresa, creada)."""
        empresa = Empresa.get_solo()
        if empresa:
            return actualizar_empresa_db(empresa, data), False
        return crear_empresa_db(data), True


@transaction.atomic
def asegurar_estructura_organizacional_inicial() -> Sede:
    """Garantiza una Sede "Principal" con al menos un Area "General". Idempotente."""
    sede = Sede.objects.order_by("nombre").first()
    if sede is None:
        sede = SedeService.crear_sede({"nombre": "Principal"})

    if not Area.objects.filter(sede=sede).exists():
        AreaService.crear_area(
            {"sede": sede.id, "nombre": "General", "codigo_funcionamiento": "GEN"}
        )
    return sede


def _get_sede(uuid_str) -> Sede:
    sede = Sede.objects.filter(uuid=uuid_str).first()
    if not sede:
        raise Sede.DoesNotExist("Sede no encontrada.")
    return sede


def _get_area(uuid_str) -> Area:
    area = Area.objects.filter(uuid=uuid_str).first()
    if not area:
        raise Area.DoesNotExist("Area no encontrada.")
    return area


class SedeService:
    @staticmethod
    @transaction.atomic
    def crear_sede(data: dict) -> Sede:
        return crear_sede_db(data)

    @staticmethod
    @transaction.atomic
    def actualizar_sede(uuid_str, data: dict) -> Sede:
        return actualizar_sede_db(_get_sede(uuid_str), data)

    @staticmethod
    @transaction.atomic
    def eliminar_sede(uuid_str) -> None:
        eliminar_sede_db(_get_sede(uuid_str))


class AreaService:
    @staticmethod
    @transaction.atomic
    def crear_area(data: dict) -> Area:
        return crear_area_db(data)

    @staticmethod
    @transaction.atomic
    def actualizar_area(uuid_str, data: dict) -> Area:
        return actualizar_area_db(_get_area(uuid_str), data)

    @staticmethod
    @transaction.atomic
    def eliminar_area(uuid_str) -> None:
        eliminar_area_db(_get_area(uuid_str))


def _get_mailinbox(uuid_str) -> MailInboxConfig:
    config = MailInboxConfig.objects.filter(uuid=uuid_str).first()
    if not config:
        raise MailInboxConfig.DoesNotExist("Configuracion de buzon no encontrada.")
    return config


class MailInboxConfigService:
    """
    Reglas de MailInboxConfig: presets de Gmail y cifrado de contrasenas.

    Un fallo de cifrado NUNCA degrada a texto plano: se lanza ValueError antes
    de tocar la BD (mismo criterio que el CRM).
    """

    @staticmethod
    def _aplicar_preset_gmail(data: dict) -> None:
        data["imap_host"] = "imap.gmail.com"
        data["imap_port"] = 993
        data["imap_ssl"] = True
        data["imap_starttls"] = False
        if not data.get("smtp_host"):
            data["smtp_host"] = "smtp.gmail.com"
        if not data.get("smtp_port"):
            data["smtp_port"] = 587
        data.setdefault("smtp_starttls", True)
        data.setdefault("smtp_ssl", False)
        if data["smtp_port"] == 465:
            data["smtp_ssl"], data["smtp_starttls"] = True, False
        elif data["smtp_port"] == 587:
            data["smtp_ssl"], data["smtp_starttls"] = False, True

    @staticmethod
    def _cifrar_contrasenas(data: dict) -> None:
        """Cifra las contrasenas presentes. Vacia = no cambiar; smtp_password None = borrar."""
        for campo, etiqueta in (("imap_password", "IMAP"), ("smtp_password", "SMTP")):
            if campo not in data:
                continue
            valor = data[campo]
            if valor is None and campo == "smtp_password":
                continue
            if not valor:
                data.pop(campo)
                continue
            try:
                data[campo] = encrypt_password(valor)
            except ValueError as exc:
                raise ValueError(
                    f"No se pudo cifrar la contrasena {etiqueta}. Verifique la configuracion "
                    "de seguridad del servidor (MAILCFG_FERNET_KEY)."
                ) from exc

    @classmethod
    def _preparar(cls, data: dict, provider: str) -> dict:
        data = dict(data)
        if provider == MailInboxConfig.PROVIDER_GMAIL:
            cls._aplicar_preset_gmail(data)
            # La contrasena de aplicacion de Google se muestra en 4 grupos con espacios: se guarda sin ellos.
            for campo in ("imap_password", "smtp_password"):
                if isinstance(data.get(campo), str):
                    data[campo] = "".join(data[campo].split())
        cls._cifrar_contrasenas(data)
        return data

    @classmethod
    @transaction.atomic
    def crear(cls, data: dict) -> MailInboxConfig:
        if not data.get("imap_password"):
            raise ValueError("La contrasena IMAP es obligatoria al crear una configuracion.")
        provider = data.get("provider") or MailInboxConfig.PROVIDER_CUSTOM
        return crear_mailinbox_db(cls._preparar(data, provider))

    @classmethod
    @transaction.atomic
    def actualizar(cls, uuid_str, data: dict) -> MailInboxConfig:
        config = _get_mailinbox(uuid_str)
        provider = data.get("provider") or config.provider
        if provider == MailInboxConfig.PROVIDER_GMAIL:
            # En el CRM un PATCH parcial reponia los SMTP por defecto (465 -> 587):
            # el preset debe partir de los valores guardados.
            smtp_actual = {
                c: getattr(config, c)
                for c in ("smtp_host", "smtp_port", "smtp_ssl", "smtp_starttls")
            }
            data = {**smtp_actual, **data}
        return actualizar_mailinbox_db(config, cls._preparar(data, provider))

    @staticmethod
    @transaction.atomic
    def eliminar(uuid_str) -> None:
        eliminar_mailinbox_db(_get_mailinbox(uuid_str))

    @staticmethod
    def probar_conexion(datos: dict) -> tuple[bool, str]:
        """Prueba credenciales sin persistir (formulario de alta)."""
        return maildigester_test_connection(datos)

    @staticmethod
    def probar_conexion_guardada(uuid_str) -> tuple[bool, str]:
        """Prueba la configuracion guardada, con su contrasena descifrada."""
        config = _get_mailinbox(uuid_str)
        if not config.imap_password:
            return False, "La configuracion no tiene una contrasena guardada."
        try:
            dto = build_mailbox_config(config)
        except MailboxCredentialsError as exc:
            return False, str(exc)
        return maildigester_test_connection(
            {
                "host": dto["host"],
                "port": dto["port"],
                "protocol": "imap",
                "username": dto["username"],
                "password": dto["password"],
                "use_ssl": dto["ssl"],
                "use_starttls": dto["starttls"],
            }
        )
