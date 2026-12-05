"""
Selectores de Empresa, Sede, Area y MailInboxConfig (solo lectura con .only()).
"""

from django.db.models import Q

from apps.empresa.models import Area, Empresa, MailInboxConfig, Sede

LIST_FIELDS = (
    "id",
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
    "moneda",
    "created_at",
    "updated_at",
)

DETAIL_FIELDS = (
    *LIST_FIELDS,
    "logo",
    "website",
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

SEDE_LIST_FIELDS = (
    "id",
    "uuid",
    "nombre",
    "direccion",
    "telefono",
    "encargado_nombre",
    "codigo_municipio",
    "municipio",
    "created_at",
    "updated_at",
)

SEDE_DETAIL_FIELDS = SEDE_LIST_FIELDS

# Solo atributos directos del modelo: validos en Meta.fields y en .only().
AREA_LIST_FIELDS = (
    "id",
    "uuid",
    "sede_id",
    "nombre",
    "codigo_funcionamiento",
    "created_at",
    "updated_at",
)

AREA_DETAIL_FIELDS = AREA_LIST_FIELDS

# Traversals ORM SOLO para .only(), nunca en Meta.fields de un serializer.
_SEDE_AREA_TRAVERSALS = ("sede__id", "sede__uuid", "sede__nombre")


class EmpresaSelector:
    @staticmethod
    def get_list(search=None):
        qs = Empresa.objects.only(*LIST_FIELDS)
        if search:
            qs = qs.filter(
                Q(razon_social__icontains=search)
                | Q(nit__icontains=search)
                | Q(email_contacto__icontains=search)
                | Q(direccion__icontains=search)
                | Q(telefono__icontains=search)
            )
        return qs

    @staticmethod
    def get_detail():
        """Empresa singleton o None."""
        return Empresa.objects.filter(singleton_key=1).only(*DETAIL_FIELDS).first()

    @staticmethod
    def get_by_id(pk):
        return Empresa.objects.filter(pk=pk).only(*DETAIL_FIELDS).first()


class SedeSelector:
    @staticmethod
    def get_list(search=None):
        qs = Sede.objects.only(*SEDE_LIST_FIELDS)
        if search:
            qs = qs.filter(
                Q(nombre__icontains=search)
                | Q(direccion__icontains=search)
                | Q(encargado_nombre__icontains=search)
            )
        return qs

    @staticmethod
    def get_by_uuid(uuid):
        return Sede.objects.filter(uuid=uuid).only(*SEDE_DETAIL_FIELDS).first()


class AreaSelector:
    @staticmethod
    def get_list(search=None):
        qs = Area.objects.select_related("sede").only(*AREA_LIST_FIELDS, *_SEDE_AREA_TRAVERSALS)
        if search:
            qs = qs.filter(
                Q(nombre__icontains=search)
                | Q(codigo_funcionamiento__icontains=search)
                | Q(sede__nombre__icontains=search)
            )
        return qs

    @staticmethod
    def get_by_uuid(uuid):
        return (
            Area.objects.filter(uuid=uuid)
            .select_related("sede")
            .only(*AREA_DETAIL_FIELDS, *_SEDE_AREA_TRAVERSALS)
            .first()
        )


# Nunca incluyen imap_password/smtp_password: los secretos solo los lee mailbox_provider.
MAILINBOX_LIST_FIELDS = (
    "id",
    "uuid",
    "nombre",
    "email_address",
    "provider",
    "imap_host",
    "imap_port",
    "imap_ssl",
    "is_active",
    "created_at",
    "updated_at",
)

MAILINBOX_DETAIL_FIELDS = (
    *MAILINBOX_LIST_FIELDS,
    "imap_starttls",
    "imap_username",
    "imap_mailbox",
    "imap_mark_as_seen",
    "imap_move_processed_to",
    "imap_max_attachment_mb",
    "smtp_host",
    "smtp_port",
    "smtp_ssl",
    "smtp_starttls",
    "smtp_username",
)


class MailInboxConfigSelector:
    @staticmethod
    def get_list(search=None, is_active=None, provider=None):
        qs = MailInboxConfig.objects.only(*MAILINBOX_LIST_FIELDS)
        if search:
            qs = qs.filter(
                Q(nombre__icontains=search)
                | Q(email_address__icontains=search)
                | Q(imap_host__icontains=search)
                | Q(provider__icontains=search)
            )
        if is_active is not None:
            qs = qs.filter(is_active=is_active)
        if provider:
            qs = qs.filter(provider=provider)
        return qs

    @staticmethod
    def get_by_uuid(uuid):
        return MailInboxConfig.objects.filter(uuid=uuid).only(*MAILINBOX_DETAIL_FIELDS).first()
