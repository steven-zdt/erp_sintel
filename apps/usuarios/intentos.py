"""
Limite de intentos fallidos de inicio de sesion, por identificador (email o usuario).

Cubre el login web, /admin/ y el endpoint JWT, porque lo aplica el backend de autenticacion. Se cuenta por
identificador y no por IP: detras del proxy TLS todas las peticiones llegan con la IP del proxy y la cabecera
X-Forwarded-For la puede falsear quien ataca. A cambio, alguien puede bloquear 15 minutos una cuenta ajena;
es el costo asumido de la medida. Un login correcto reinicia el contador. Usa la cache del proyecto (Redis en
Docker, local fuera de el).
"""

import logging

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

MAX_INTENTOS = getattr(settings, "LOGIN_MAX_INTENTOS_FALLIDOS", 5)
VENTANA_SEGUNDOS = getattr(settings, "LOGIN_BLOQUEO_SEGUNDOS", 15 * 60)


def _clave(identificador: str) -> str:
    return f"login-fallos:{identificador.strip().lower()}"


def bloqueado(identificador: str) -> bool:
    return cache.get(_clave(identificador), 0) >= MAX_INTENTOS


def registrar_fallo(identificador: str) -> None:
    clave = _clave(identificador)
    cache.add(clave, 0, VENTANA_SEGUNDOS)
    try:
        fallos = cache.incr(clave)
    except ValueError:  # expiro entre add e incr
        cache.set(clave, 1, VENTANA_SEGUNDOS)
        fallos = 1
    if fallos == MAX_INTENTOS:
        logger.warning("login_bloqueado", extra={"identificador": identificador.strip().lower()})


def reiniciar(identificador: str) -> None:
    cache.delete(_clave(identificador))
