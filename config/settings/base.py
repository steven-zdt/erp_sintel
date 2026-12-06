"""
Settings base de ERP SINTEL (single-tenant).

Una sola base de datos PostgreSQL, un solo esquema, una sola lista
INSTALLED_APPS y un solo ROOT_URLCONF. Los valores sensibles o dependientes
del entorno se leen de variables de entorno (.env en desarrollo).

Referencia: https://docs.djangoproject.com/en/6.1/ref/settings/
"""

import os
from datetime import timedelta
from pathlib import Path

from celery.schedules import crontab
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


# ============================================================================
# Nucleo
# ============================================================================
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", "")

# ============================================================================
# Aplicaciones (lista UNICA - sin SHARED_APPS / TENANT_APPS)
# ============================================================================
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
]

THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "django_tables2",
    "drf_spectacular",
]

# Se habilitan progresivamente segun PLAN_ACCION_ERP_SINTEL.md (Fase 1 y 2).
# El orden respeta dependencias de FK.
LOCAL_APPS = [
    "apps.core",
    "apps.usuarios",
    "apps.empresa",
    "apps.perfil",
    "apps.clientes",
    "apps.proveedores",
    "apps.inventario",
    "apps.empleados",
    "apps.contabilidad",  # adelantada: gastos depende de ella (ver PLAN 2.1)
    "apps.gastos",
    "apps.cotizaciones",
    "apps.facturas",  # paso 8 adelantado (reorden 2026-10-16)
    "apps.proyectos",  # paso 10 adelantado (reorden 2026-10-16)
    "apps.compras",
    "apps.compras.requisiciones",
    "apps.ventas",
    "apps.bancos",
    "apps.approvals",
    "apps.dashboard",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# Usuario propio desde la primera migracion (recomendacion oficial Django):
# https://docs.djangoproject.com/en/6.1/topics/auth/customizing/#using-a-custom-user-model-when-starting-a-project
AUTH_USER_MODEL = "usuarios.User"

# ============================================================================
# Middleware (estandar Django, sin resolucion de tenant)
# ============================================================================
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.EjercicioMiddleware",
    "apps.core.middleware.SintelExceptionMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.erp",
            ],
        },
    },
]

# ============================================================================
# Base de datos (PostgreSQL estandar, psycopg 3)
# ============================================================================
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DATABASE_NAME", "erp_sintel"),
        "USER": os.getenv("DATABASE_USER", "erp_sintel"),
        "PASSWORD": os.getenv("DATABASE_PASSWORD", ""),
        "HOST": os.getenv("DATABASE_HOST", "localhost"),
        "PORT": os.getenv("DATABASE_PORT", "5432"),
        "CONN_MAX_AGE": int(os.getenv("DATABASE_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ============================================================================
# Autenticacion
# ============================================================================
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

AUTHENTICATION_BACKENDS = ["apps.usuarios.backends.EmailOrUsernameBackend"]

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

# ============================================================================
# Internacionalizacion
# ============================================================================
LANGUAGE_CODE = "es-co"
TIME_ZONE = os.getenv("TIME_ZONE", "America/Bogota")
USE_I18N = True
USE_TZ = True

# ============================================================================
# Estaticos y media
# ============================================================================
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
# Documentos sensibles: fuera de MEDIA_ROOT, servidos solo por endpoint autenticado.
PRIVATE_MEDIA_ROOT = BASE_DIR / "media_private"

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024  # XML UBL con adjuntos
FILE_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024

DJANGO_TABLES2_TEMPLATE = "django_tables2/bootstrap5.html"

# ============================================================================
# Django REST Framework
# https://www.django-rest-framework.org/api-guide/settings/
# ============================================================================
REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "apps.core.api.pagination.StandardResultsSetPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    # La UI (workspace con ~35 tablas/paneles) hace decenas de peticiones por pantalla: un tope diario
    # de 5000 se agotaba en pocas horas de uso normal (429 en todas las tablas). Se limita por minuto.
    "DEFAULT_THROTTLE_RATES": {"anon": "500/day", "user": "1500/min"},
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    "EXCEPTION_HANDLER": "apps.core.api.exceptions.exception_handler",
    "DATETIME_FORMAT": "%Y-%m-%dT%H:%M:%S",
    "DATE_FORMAT": "%Y-%m-%d",
    "TIME_FORMAT": "%H:%M:%S",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "ERP SINTEL API",
    "DESCRIPTION": (
        "API REST del ERP SINTEL: contabilidad, facturacion, nomina, inventario y comercial."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": "/api/v1/",
    # Campos homonimos (estado, tipo, tipo_documento, ...) con choices distintos
    # entre modelos: nombre explicito por modelo. Regenerar al migrar cada app
    # (script scratch de la sesion: introspeccion de choices por nombre de campo).
    "ENUM_NAME_OVERRIDES": {
        "EstadoFondoCajaMenorEnum": "apps.proveedores.models.FondoCajaMenor.ESTADOS",
        "EstadoEgresoCajaMenorEnum": "apps.proveedores.models.EgresoCajaMenor.ESTADOS",
        "EstadoActivoFijoEnum": "apps.inventario.models.ActivoFijo.Estado",
        "EstadoCorrelacionPropuestaEnum": "apps.bancos.models.CorrelacionPropuesta.Estado",
        "EstadoCorrelacionLoteEnum": "apps.bancos.models.CorrelacionLote.Estado",
        "EstadoTrasladoInventarioEnum": "apps.inventario.models.TrasladoInventario.Estado",
        "EstadoCotizacionEnum": "apps.cotizaciones.models.Cotizacion.Estado",
        "TipoSoporteAprobacionEnum": "apps.cotizaciones.models.CotizacionSoporteAprobacion.Tipo",
        "EstadoFacturaEnum": "apps.facturas.models.Factura.Estado",
        "EstadoPagoFacturaEnum": "apps.facturas.models.Factura.EstadoPago",
        "NaturalezaFacturaEnum": "apps.facturas.models.Factura.Naturaleza",
        "TipoFacturaEnum": "apps.facturas.models.Factura.TipoFactura",
        "CategoriaFacturaEnum": "apps.facturas.models.Factura.Categoria",
        "EstadoPropuestaCorreccionDianEnum": "apps.facturas.models.PropuestaCorreccion.Estado",
        "EstadoRevisionManualFacturaEnum": "apps.facturas.models.FacturaRevisionManual.Estado",
        "OrigenRevisionManualFacturaEnum": "apps.facturas.models.FacturaRevisionManual.Origen",
        "TipoPropuestaCorreccionDianEnum": "apps.facturas.models.PropuestaCorreccion.Tipo",
        "EstadoConciliacionDianLineaEnum": "apps.facturas.models.ConciliacionDianLinea.Estado",
        "EstadoConciliacionDianEnum": "apps.facturas.models.ConciliacionDian.Estado",
        "StatusMailIngestionRunEnum": "apps.facturas.models.MailIngestionRun.Status",
        "StatusMailIngestionCandidateEnum": "apps.facturas.models.MailIngestionCandidate.Status",
        "StatusDocumentProcessingEnum": "apps.facturas.models.DocumentProcessing.Status",
        # TareaDiariaProyecto.Estado y TareaCorta.Estado comparten valores y labels.
        "EstadoTareaProyectoEnum": "apps.proyectos.models.TareaDiariaProyecto.Estado",
        "CategoriaRecursoProyectoEnum": "apps.proyectos.models.ItemPresupuestoProyecto.Categoria",
        "PrioridadTareaProyectoEnum": "apps.proyectos.models.TareaDiariaProyecto.Prioridad",
        "EstadoOrdenCompraEnum": "apps.compras.models.OrdenCompra.ESTADO_CHOICES",
        "EstadoRecepcionCompraEnum": "apps.compras.models.RecepcionCompra.Estado",
        "EstadoRequisicionCompraEnum": "apps.compras.requisiciones.models.RequisicionCompra.Estado",
        "TipoRequisicionCompraEnum": "apps.compras.requisiciones.models.RequisicionCompra.Tipo",
        "PrioridadRequisicionCompraEnum": "apps.compras.requisiciones.models.RequisicionCompra.Prioridad",
        "EstadoVentaEnum": "apps.ventas.models.Venta.Estado",
        "EstadoSolicitudAprobacionEnum": "apps.approvals.models.SolicitudAprobacion.Estado",
        "TipoDocumentoSolicitudAprobacionEnum": "apps.approvals.models.SolicitudAprobacion.TipoDocumento",
        "PrioridadSolicitudAprobacionEnum": "apps.approvals.models.SolicitudAprobacion.Prioridad",
        "TipoResolucionFacturacionEnum": "apps.ventas.models.ResolucionFacturacion.TipoDocumento",
        "TipoItemCotizacionEnum": "apps.cotizaciones.models.CotizacionItem.TipoItem",
        "TipoItemRequisicionEnum": "apps.compras.requisiciones.models.RequisicionCompraItem.TipoItem",
        "EstadoEmpleadoEnum": "apps.empleados.models.Empleado.ESTADOS",
        "EstadoContratoEnum": "apps.empleados.models.Contrato.ESTADOS",
        "EstadoLiquidacionPrestacionEnum": "apps.empleados.models.LiquidacionPrestacion.ESTADOS",
        "EstadoPeriodoNominaEnum": "apps.empleados.models.PeriodoNomina.ESTADOS",
        "EstadoPagoProveedorEnum": "apps.proveedores.models.PagoProveedor.ESTADOS",
        "EstadoAplicacionCorrelacionEnum": "apps.bancos.models.CorrelacionPropuesta.EstadoAplicacion",
        "EstadoAplicacionPagoProveedorEnum": "apps.bancos.models.PropuestaPagoProveedor.EstadoAplicacion",
        "EstadoPagoCarteraEnum": "apps.clientes.models.Cartera.ESTADO_PAGO",
        "EstadoPagoDevengoEnum": "apps.empleados.models.Devengo.ESTADOS_PAGO",
        "StatusProveedorImportBatchEnum": "apps.proveedores.models.ProveedorImportBatch.Status",
        "StatusImportRowEnum": "apps.proveedores.models.ProveedorImportRow.Status",
        "TipoCarteraNotaEnum": "apps.clientes.models.CarteraNota.TIPO",
        "TipoMovimientoInventarioEnum": "apps.inventario.models.MovimientoInventario.TipoMovimiento",
        "TipoContratoEnum": "apps.empleados.models.Contrato.TIPOS",
        "TipoDocumentoTerceroEnum": "apps.clientes.models.Cliente.TIPO_DOCUMENTO",
        "TipoDocumentoEmpleadoEnum": "apps.empleados.models.Empleado.TIPO_DOC",
        "EstadoAsientoContableEnum": "apps.contabilidad.models.AsientoContable.ESTADO_CHOICES",
        "EstadoPeriodoContableEnum": "apps.contabilidad.models.PeriodoContable.ESTADO_CHOICES",
        "NaturalezaCuentaEnum": "apps.contabilidad.models.CatalogoMaestroNIIF.NATURALEZA_CHOICES",
        "NaturalezaRetencionEnum": "apps.contabilidad.models.ConfiguracionRetenciones.NATURALEZA_CHOICES",
        # Retencion.naturaleza: mismos valores, labels propios (choices inline).
        "NaturalezaDocumentoRetencionEnum": [("VENTA", "Venta"), ("COMPRA", "Compra")],
        "TipoRetencionEnum": "apps.contabilidad.models.ConfiguracionRetenciones.TIPO_RETENCION_CHOICES",
        "TipoTerceroEnum": "apps.contabilidad.models.TIPO_TERCERO_CHOICES",
        "TipoTerceroRetencionEnum": "apps.contabilidad.models.ConfiguracionRetenciones.TIPO_TERCERO_CHOICES",
        "TipoImpuestoEnum": "apps.contabilidad.models.TarifaImpuesto.TIPO_CHOICES",
        "TipoCuentaContableEnum": "apps.contabilidad.models.CuentaContable.TIPO_CUENTA_CHOICES",
    },
}

# ============================================================================
# JWT (djangorestframework-simplejwt)
# https://django-rest-framework-simplejwt.readthedocs.io/en/latest/settings.html
# ============================================================================
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": os.getenv("JWT_SECRET_KEY") or SECRET_KEY,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# ============================================================================
# Email
# ============================================================================
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "20"))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL") or EMAIL_HOST_USER or "no-reply@sintel.local"
SERVER_EMAIL = os.getenv("SERVER_EMAIL", DEFAULT_FROM_EMAIL)

# ============================================================================
# Cache y sesiones en Redis (django-redis)
# ============================================================================
# Base 1 (Celery usa la 0). IGNORE_EXCEPTIONS: si Redis cae, la cache da miss
# (dashboard, throttling de DRF) y las sesiones cached_db siguen desde la BD:
# ninguna peticion responde 500 por Redis.
# Solo se activa si REDIS_CACHE_URL esta definida (docker-compose la define):
# sin Redis, en Windows cada conexion espera el timeout en vez de ser rechazada
# y cada peticion tardaria segundos; ahi se usa cache local y sesiones en BD.
REDIS_CACHE_URL = os.getenv("REDIS_CACHE_URL", "")
if REDIS_CACHE_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_CACHE_URL,
            "KEY_PREFIX": "erp",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "SOCKET_CONNECT_TIMEOUT": 2,
                "SOCKET_TIMEOUT": 2,
                "IGNORE_EXCEPTIONS": True,
            },
        }
    }
    DJANGO_REDIS_LOG_IGNORED_EXCEPTIONS = True
    SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    SESSION_ENGINE = "django.contrib.sessions.backends.db"

# ============================================================================
# Celery / Redis
# https://docs.celeryq.dev/en/stable/django/first-steps-with-django.html
# ============================================================================
REDIS_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
# Sin Redis, el result backend reintentaba 20 veces con espera y cada .delay()
# bloqueaba la peticion 1-2 min: se acota para fallar en segundos.
CELERY_BROKER_CONNECTION_TIMEOUT = 3
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 3, "socket_timeout": 5}
CELERY_TASK_PUBLISH_RETRY_POLICY = {
    "max_retries": 2,
    "interval_start": 0,
    "interval_step": 0.5,
    "interval_max": 1,
}
CELERY_REDIS_SOCKET_CONNECT_TIMEOUT = 3
CELERY_REDIS_SOCKET_TIMEOUT = 5
CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {
    "retry_policy": {"max_retries": 2, "interval_start": 0, "interval_step": 0.5, "interval_max": 1}
}
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 30 * 60
CELERY_TASK_SOFT_TIME_LIMIT = 25 * 60
CELERY_TASK_DEFAULT_QUEUE = "default"
# autodiscover_tasks() solo recorre INSTALLED_APPS: las tareas de services/ se
# importan explicito o el worker las rechaza como "unregistered task" (le pasaba
# a send_webhook_event de integration_events antes de la Fase 6).
CELERY_IMPORTS = (
    "services.document_ingest.tasks",
    "services.integration_events.tasks",
    "services.maildigester.tasks",
    "services.rut_digest.trabajos",
)
CELERY_BEAT_SCHEDULE: dict = {
    # Contabilidad: recoge lo que no paso por la senal al guardar (cargas masivas, sin broker).
    "contabilidad-integracion-periodica": {
        "task": "apps.contabilidad.tasks.ejecutar_integracion_contable_task",
        "schedule": crontab(minute="*/10"),
        "options": {"expires": 540},
    },
    # Facturas: limpieza del staging de candidatos de la ingesta por correo.
    "facturas-limpiar-candidatos-ingesta-antiguos": {
        "task": "apps.facturas.tasks.limpiar_candidatos_ingesta_antiguos",
        "schedule": crontab(hour=4, minute=0),
        # En el CRM "kwargs" estaba dentro de "options" (Celery lo ignoraba).
        "kwargs": {"dias": 7},
        "options": {"expires": 3600},
    },
    # Clientes: registra en Cartera las facturas de venta que ya pasaron su plazo de pago.
    "clientes-sincronizar-cartera-vencida": {
        "task": "apps.clientes.tasks.sincronizar_cartera_vencida",
        "schedule": crontab(hour=5, minute=0),
        "options": {"expires": 3600},
    },
    # Bancos: actualiza la bandeja de propuestas de correlacion de pagos (solo propone; una persona confirma
    # y aplica). Despues de la sincronizacion de Cartera de las 05:00 (decision del usuario 2026-11-12).
    "bancos-proponer-correlaciones-diario": {
        "task": "apps.bancos.tasks.proponer_correlaciones_diario",
        "schedule": crontab(hour=6, minute=0),
        "options": {"expires": 3600},
    },
    # Bancos: actualiza la bandeja de propuestas de EGRESOS (debitos -> pago a proveedores). Solo propone;
    # una persona confirma y aplica (decision del usuario 2026-11-13).
    "bancos-proponer-egresos-diario": {
        "task": "apps.bancos.tasks.proponer_egresos_diario",
        "schedule": crontab(hour=6, minute=15),
        "options": {"expires": 3600},
    },
    # Dashboard: snapshot diario de metricas y retencion de 90 dias.
    "dashboard-crear-snapshots-diarios": {
        "task": "apps.dashboard.tasks.crear_snapshot_metricas_diarias",
        "schedule": crontab(hour=2, minute=0),
        "options": {"expires": 3600},
    },
    "dashboard-limpiar-snapshots-antiguos": {
        "task": "apps.dashboard.tasks.limpiar_snapshots_antiguos",
        "schedule": crontab(hour=3, minute=0, day_of_month=1),
        # En el CRM "kwargs" estaba dentro de "options" (Celery lo ignoraba).
        "kwargs": {"dias": 90},
        "options": {"expires": 3600},
    },
}

# ============================================================================
# Negocio (valores consumidos por el codigo migrado desde crm_sintel)
# ============================================================================
# Nomina: actualizar cada enero (umbral 10 SMLMV de indemnizacion, CST art. 64).
SMLMV_VIGENTE = os.getenv("SMLMV_VIGENTE", "1750905")
# SMLMV_VIGENTE (hallazgo Etapa 7, CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md
# 2026-11-06): un unico valor "vigente", sin tabla versionada por año y sin alerta si
# queda desactualizado -- mitigado para plantillas YA creadas (leen su
# `plantilla_snapshot` congelado, nunca el setting en vivo), el riesgo es solo para
# plantillas NUEVAS si el 1 de enero nadie lo actualiza. Companion: la fecha (AAAA-MM-DD)
# en que se confirmo/actualizo este valor -- parametros_defecto() (empleados) compara su
# año contra el año actual y deja un WARNING en el log (nunca bloquea) si no coinciden o
# si queda vacio. No se inventa una tabla de valores historicos reales por año: confirmar
# esa fuente normativa es trabajo del contador (sección 19.1 del plan maestro), no de este
# codigo.
SMLMV_VIGENTE_ACTUALIZADO = os.getenv("SMLMV_VIGENTE_ACTUALIZADO", "")

# Contabilidad: los documentos emitidos hasta esta fecha (inclusive) ya estan en el asiento de saldos
# iniciales; el Pull contable no los contabiliza de nuevo (formato AAAA-MM-DD).
# Fase 2 de ejercicios: los listados se filtran por el periodo de trabajo de la peticion.
EJERCICIO_FILTRAR_LISTADOS = True
EJERCICIO_SELECCION_OBLIGATORIA = True
CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES = os.getenv(
    "CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES", "2025-12-31"
)

# Contabilidad: la contabilizacion es manual (el usuario aplica una plantilla y revisa las cuentas).
# Con False la tarea Celery del Pull no genera asientos sola; ponerlo en True la reactiva.
CONTABILIDAD_CONTABILIZACION_AUTOMATICA = env_bool("CONTABILIDAD_CONTABILIZACION_AUTOMATICA", False)
# Aprueba los asientos que crea la integracion (no los manuales) para que los reportes esten al dia.
CONTABILIDAD_APROBACION_AUTOMATICA = env_bool("CONTABILIDAD_APROBACION_AUTOMATICA", False)

# Pipeline de documentos (document_ingest + document_parser).
FEATURE_DOCUMENT_PIPELINE = env_bool("FEATURE_DOCUMENT_PIPELINE", True)
FEATURE_UPLOAD_DOCUMENT_ENDPOINT = env_bool("FEATURE_UPLOAD_DOCUMENT_ENDPOINT", False)

# Importadores masivos.
FACTURA_IMPORT_LIST_MAX_ROWS = int(os.getenv("FACTURA_IMPORT_LIST_MAX_ROWS", "50000"))
FACTURA_IMPORT_LIST_MAX_SIZE_MB = int(os.getenv("FACTURA_IMPORT_LIST_MAX_SIZE_MB", "15"))
FACTURA_IMPORT_LIST_ASYNC_THRESHOLD = int(os.getenv("FACTURA_IMPORT_LIST_ASYNC_THRESHOLD", "500"))
PROVEEDOR_IMPORT_MAX_SIZE_MB = int(os.getenv("PROVEEDOR_IMPORT_MAX_SIZE_MB", "10"))
GASTO_IMPORT_MAX_SIZE_MB = int(os.getenv("GASTO_IMPORT_MAX_SIZE_MB", "10"))
EMPLEADO_IMPORT_MAX_SIZE_MB = int(os.getenv("EMPLEADO_IMPORT_MAX_SIZE_MB", "10"))

# Mail Digest (Fase 6 del plan). MAILDIGESTER_ENABLED muestra en Facturas los
# botones de ingesta por correo (agrega "maildigester" a `modulos`).
MAILDIGESTER_ENABLED = env_bool("MAILDIGESTER_ENABLED", True)
MAILDIGESTER_SEARCH_MAX_MESSAGES = int(os.getenv("MAILDIGESTER_SEARCH_MAX_MESSAGES", "2000"))
# Archivos nuevos que registra un lote de busqueda (nunca mas, aunque haya mas en el buzon: el resto queda para el
# siguiente lote). Un correo puede traer varios XML y cada uno cuenta.
MAILDIGESTER_MAX_FILES_PER_BATCH = int(os.getenv("MAILDIGESTER_MAX_FILES_PER_BATCH", "20"))
# Presupuesto de tiempo de un lote (segundos): al agotarlo se detiene y deja el punto de reanudacion, para no
# chocar con el limite de la tarea Celery (25 min) en rangos con muchos correos sin XML.
MAILDIGESTER_BATCH_MAX_SECONDS = int(os.getenv("MAILDIGESTER_BATCH_MAX_SECONDS", "1200"))
# Tope de lotes encadenados de un escaneo por periodos (seguridad: un buzon enorme no encadena sin fin).
MAILDIGESTER_SCAN_MAX_BATCHES = int(os.getenv("MAILDIGESTER_SCAN_MAX_BATCHES", "500"))
# Un run PENDING/RUNNING/SEARCHING mas viejo que esto se da por muerto (worker caido) y ya no bloquea otra busqueda.
MAILDIGESTER_RUN_STALE_MINUTES = int(os.getenv("MAILDIGESTER_RUN_STALE_MINUTES", "30"))
# "Procesar bandeja completa" importa facturas SIN que el usuario las seleccione: apagado por defecto (el flujo es
# buscar -> revisar -> seleccionar -> Cargar). Solo para uso excepcional y consciente.
# Solo se escanean los correos cuyo remitente o asunto mencionan este texto (p. ej. "siigo"). Vacio = todos.
# Una busqueda puede pedir su propio filtro (`sender_filter`).
MAILDIGESTER_SENDER_FILTER = os.getenv("MAILDIGESTER_SENDER_FILTER", "").strip()
MAILDIGESTER_ALLOW_DIRECT_IMPORT = env_bool("MAILDIGESTER_ALLOW_DIRECT_IMPORT", False)
# Clave Fernet de las contrasenas IMAP/SMTP (services/security/crypto.py).
# Obligatoria en produccion; en DEBUG sin ella se usa una clave local en .cache/.
MAILCFG_FERNET_KEY = os.getenv("MAILCFG_FERNET_KEY", "")
# Timeout (s) de conexion IMAP: evita que "Probar conexion" bloquee la peticion.
MAILDIGESTER_IMAP_TIMEOUT = int(os.getenv("MAILDIGESTER_IMAP_TIMEOUT", "30"))

# Eventos de integracion hacia n8n (vacio = deshabilitado).
N8N_WEBHOOK_URL = os.getenv("N8N_WEBHOOK_URL", "")
N8N_WEBHOOK_SECRET = os.getenv("N8N_WEBHOOK_SECRET", "")

# DIAN. La emision fiscal sigue bloqueada en codigo
# (ventas: EMISION_FISCAL_VENTA_AUTORIZADA = False); estos valores solo
# configuran el pipeline cuando se habilite.
DIAN_API_KEY = os.getenv("DIAN_API_KEY", "")
DIAN_AMBIENTE = os.getenv("DIAN_AMBIENTE", "pruebas")
DIAN_CERT_P12 = os.getenv("DIAN_CERT_P12", "")
DIAN_CERT_PASSWORD = os.getenv("DIAN_CERT_PASSWORD", "")
DIAN_TIP_AMB = os.getenv("DIAN_TIP_AMB", "2")
DIAN_PROVIDER_ID = os.getenv("DIAN_PROVIDER_ID", "")
DIAN_SOFTWARE_ID = os.getenv("DIAN_SOFTWARE_ID", "")
DIAN_SOFTWARE_PIN = os.getenv("DIAN_SOFTWARE_PIN", "")
DIAN_CL_TECN = os.getenv("DIAN_CL_TECN", "")
DIAN_AUTHORIZATION_ID = os.getenv("DIAN_AUTHORIZATION_ID", "800197268")
DIAN_CUSTOMIZATION_ID = os.getenv("DIAN_CUSTOMIZATION_ID", "10")
DIAN_PROFILE_ID = os.getenv("DIAN_PROFILE_ID", "DIAN 2.1")
DIAN_WSDL_URL_HABILITACION = os.getenv("DIAN_WSDL_URL_HABILITACION", "")
DIAN_WSDL_URL_PRODUCCION = os.getenv("DIAN_WSDL_URL_PRODUCCION", "")
FISCAL_ALLOW_MOCK_TRANSPORT = env_bool("FISCAL_ALLOW_MOCK_TRANSPORT", False)

# ============================================================================
# Logging
# ============================================================================
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "brief": {"format": "[{levelname}] {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "brief"},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
