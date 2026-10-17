"""Settings de desarrollo local."""

from .base import *  # noqa: F401,F403
from .base import env_list

DEBUG = True

if not SECRET_KEY:  # noqa: F405
    SECRET_KEY = "django-insecure-dev-only-change-me"
    SIMPLE_JWT["SIGNING_KEY"] = SECRET_KEY  # noqa: F405

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# En desarrollo WhiteNoise sirve desde los finders, sin collectstatic.
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = True
STORAGES["staticfiles"] = {  # noqa: F405
    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
}

REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = [  # noqa: F405
    "rest_framework.renderers.JSONRenderer",
    "rest_framework.renderers.BrowsableAPIRenderer",
]
