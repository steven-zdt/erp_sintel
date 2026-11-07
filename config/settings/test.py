"""Settings para pytest (BD PostgreSQL estandar, sin TenantTestCase)."""

from .dev import *  # noqa: F401,F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
# Tests sin Redis aunque el entorno defina REDIS_CACHE_URL.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
SESSION_ENGINE = "django.contrib.sessions.backends.db"
# Clave Fernet fija solo para tests (no escribe .cache/).
MAILCFG_FERNET_KEY = "GXXQueyNDH8phdxUaL0cjBTX95dOrKlDMY324u9gfCg="
REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"] = []  # noqa: F405
LOGGING["root"]["level"] = "WARNING"  # noqa: F405
EJERCICIO_SELECCION_OBLIGATORIA = False  # los tests de UI no pasan por la pantalla de seleccion
EJERCICIO_FILTRAR_LISTADOS = False  # los tests de filtrado lo activan con override_settings
EMPRESA_SYNC_PARALELO = False  # los tests corren dentro de una transaccion: un hilo aparte no veria sus datos
