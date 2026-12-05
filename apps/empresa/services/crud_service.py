"""
Primitivas de persistencia de Empresa, Sede, Area y MailInboxConfig (@transaction.atomic).

Las reglas de negocio viven en business_service.py.
"""

from typing import Any

from django.db import transaction

from apps.empresa.models import Area, Empresa, MailInboxConfig, Sede

EMPRESA_CAMPOS_EDITABLES = (
    "razon_social",
    "nit",
    "dv",
    "direccion",
    "ciudad",
    "departamento",
    "telefono",
    "email",
    "email_contacto",
    "activa",
    "regimen_tributario",
    "logo",
    "website",
    "moneda",
    # Datos que trae el RUT (ver PLAN_RUT_DIGEST.md)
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
    "telefono_alterno",
    "ciiu_principal",
    "ciiu_secundario",
    "otras_actividades_ciiu",
    "responsable_iva",
    "gran_contribuyente",
    "autoretenedor",
    "es_retenedor",
    "datos_rut",
    "rut_verificado_en",
)


def get_empresa_data() -> dict[str, Any] | None:
    """DTO de la empresa singleton (None si no esta configurada)."""
    empresa = Empresa.get_solo()
    if not empresa:
        return None
    return {
        "id": empresa.id,
        "razon_social": empresa.razon_social,
        "nit": str(empresa.nit),
        "dv": empresa.dv or None,
        "nit_completo": f"{empresa.nit}-{empresa.dv}" if empresa.dv else str(empresa.nit),
        "direccion": empresa.direccion or "",
        "telefono": empresa.telefono or "",
        "email_contacto": empresa.email_contacto or None,
        "regimen_tributario": empresa.regimen_tributario or "NO_RESP",
        "logo": empresa.logo.url if empresa.logo else None,
        "website": empresa.website or None,
        "moneda": empresa.moneda or "COP",
    }


@transaction.atomic
def crear_empresa_db(data: dict) -> Empresa:
    if Empresa.objects.filter(singleton_key=1).exists():
        raise ValueError("Ya existe la empresa configurada.")
    datos = {k: v for k, v in data.items() if k in EMPRESA_CAMPOS_EDITABLES}
    return Empresa.objects.create(**datos)


@transaction.atomic
def actualizar_empresa_db(empresa: Empresa, data: dict) -> Empresa:
    for campo, valor in data.items():
        if campo in EMPRESA_CAMPOS_EDITABLES:
            setattr(empresa, campo, valor)
    empresa.save()
    return empresa


@transaction.atomic
def crear_sede_db(data: dict) -> Sede:
    nombre = data.get("nombre")
    if Sede.objects.filter(nombre=nombre).exists():
        raise ValueError("Ya existe una sede con este nombre.")
    sede = Sede(
        nombre=nombre,
        direccion=data.get("direccion", ""),
        telefono=data.get("telefono", ""),
        encargado_nombre=data.get("encargado_nombre", ""),
        codigo_municipio=data.get("codigo_municipio", ""),
        municipio=data.get("municipio", ""),
    )
    sede.full_clean()
    sede.save()
    return sede


@transaction.atomic
def actualizar_sede_db(sede: Sede, data: dict) -> Sede:
    nombre = data.get("nombre")
    if nombre and Sede.objects.filter(nombre=nombre).exclude(pk=sede.pk).exists():
        raise ValueError("Ya existe otra sede con este nombre.")
    for campo in (
        "nombre",
        "direccion",
        "telefono",
        "encargado_nombre",
        "codigo_municipio",
        "municipio",
    ):
        if campo in data:
            setattr(sede, campo, data[campo])
    sede.full_clean()
    sede.save()
    return sede


@transaction.atomic
def eliminar_sede_db(sede: Sede) -> None:
    if sede.areas.exists():
        raise ValueError("No se puede eliminar la sede porque tiene areas asociadas.")
    sede.delete()


def _resolver_sede(sede_id) -> Sede:
    sede = Sede.objects.filter(pk=sede_id).first()
    if not sede:
        raise ValueError("La sede especificada no existe.")
    return sede


@transaction.atomic
def crear_area_db(data: dict) -> Area:
    sede = _resolver_sede(data.get("sede"))
    nombre = data.get("nombre")
    codigo_funcionamiento = data.get("codigo_funcionamiento")

    if Area.objects.filter(sede=sede, nombre=nombre).exists():
        raise ValueError("Ya existe un area con este nombre en la sede especificada.")
    if Area.objects.filter(sede=sede, codigo_funcionamiento=codigo_funcionamiento).exists():
        raise ValueError(
            "Ya existe un area con este codigo de funcionamiento en la sede especificada."
        )

    area = Area(sede=sede, nombre=nombre, codigo_funcionamiento=codigo_funcionamiento)
    area.full_clean()
    area.save()
    return area


@transaction.atomic
def actualizar_area_db(area: Area, data: dict) -> Area:
    if "sede" in data:
        area.sede = _resolver_sede(data["sede"])

    nombre = data.get("nombre", area.nombre)
    codigo_funcionamiento = data.get("codigo_funcionamiento", area.codigo_funcionamiento)

    otras = Area.objects.filter(sede=area.sede).exclude(pk=area.pk)
    if otras.filter(nombre=nombre).exists():
        raise ValueError("Ya existe otra area con este nombre en la sede especificada.")
    if otras.filter(codigo_funcionamiento=codigo_funcionamiento).exists():
        raise ValueError(
            "Ya existe otra area con este codigo de funcionamiento en la sede especificada."
        )

    area.nombre = nombre
    area.codigo_funcionamiento = codigo_funcionamiento
    area.full_clean()
    area.save()
    return area


@transaction.atomic
def eliminar_area_db(area: Area) -> None:
    area.delete()


MAILINBOX_CAMPOS_EDITABLES = (
    "nombre",
    "email_address",
    "provider",
    "imap_host",
    "imap_port",
    "imap_ssl",
    "imap_starttls",
    "imap_username",
    "imap_password",
    "imap_mailbox",
    "imap_mark_as_seen",
    "imap_move_processed_to",
    "imap_max_attachment_mb",
    "smtp_host",
    "smtp_port",
    "smtp_ssl",
    "smtp_starttls",
    "smtp_username",
    "smtp_password",
    "is_active",
)


@transaction.atomic
def crear_mailinbox_db(data: dict) -> MailInboxConfig:
    """`data` ya trae las contrasenas cifradas (MailInboxConfigService)."""
    config = MailInboxConfig(**{k: v for k, v in data.items() if k in MAILINBOX_CAMPOS_EDITABLES})
    config.full_clean()
    config.save()
    return config


@transaction.atomic
def actualizar_mailinbox_db(config: MailInboxConfig, data: dict) -> MailInboxConfig:
    for campo, valor in data.items():
        if campo in MAILINBOX_CAMPOS_EDITABLES:
            setattr(config, campo, valor)
    config.full_clean()
    config.save()
    return config


@transaction.atomic
def eliminar_mailinbox_db(config: MailInboxConfig) -> None:
    config.delete()
