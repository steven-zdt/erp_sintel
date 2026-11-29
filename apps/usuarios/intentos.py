"""
Limite de intentos fallidos de inicio de sesion, por identificador (email o usuario).

Cubre el login web, /admin/ y el endpoint JWT, porque lo aplica el backend de autenticacion. Se cuenta por
identificador y no por IP: detras del proxy TLS todas las peticiones llegan con la IP del proxy y la cabecera
X-Forwarded-For la puede falsear quien ataca. A cambio, alguien puede bloquear 15 minutos una cuenta ajena;
es el costo asumido de la medida. Un login correcto reinicia el contador.

Se guarda en la BD (`AccesoFallido`) para que bloquee tambien sin Redis (decision del usuario 2026-11-29).
El bloqueo vence solo y un administrador puede quitarlo antes con `manage.py desbloquear_acceso` o en /admin/.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.usuarios.models import AccesoFallido

logger = logging.getLogger(__name__)

MAX_INTENTOS = getattr(settings, "LOGIN_MAX_INTENTOS_FALLIDOS", 5)
VENTANA_SEGUNDOS = getattr(settings, "LOGIN_BLOQUEO_SEGUNDOS", 15 * 60)
_LARGO = AccesoFallido._meta.get_field("identificador").max_length


def _normalizar(identificador: str) -> str:
    return identificador.strip().lower()[:_LARGO]


def bloqueados():
    """Identificadores bloqueados en este momento."""
    return AccesoFallido.objects.filter(bloqueado_hasta__gt=timezone.now())


def segundos_restantes(identificador: str) -> int:
    """Cuanto le falta al bloqueo (0 si no esta bloqueado)."""
    hasta = (
        bloqueados()
        .filter(identificador=_normalizar(identificador))
        .values_list("bloqueado_hasta", flat=True)
        .first()
    )
    return max(1, int((hasta - timezone.now()).total_seconds())) if hasta else 0


def bloqueado(identificador: str) -> bool:
    return segundos_restantes(identificador) > 0


@transaction.atomic
def registrar_fallo(identificador: str) -> None:
    clave = _normalizar(identificador)
    ahora = timezone.now()
    inicio_ventana = ahora - timedelta(seconds=VENTANA_SEGUNDOS)
    # Lo vencido no se acumula (ni deja crecer la tabla con identificadores inventados).
    AccesoFallido.objects.filter(primer_fallo__lte=inicio_ventana).exclude(
        bloqueado_hasta__gt=ahora
    ).delete()
    fila, _ = AccesoFallido.objects.select_for_update().get_or_create(
        identificador=clave, defaults={"primer_fallo": ahora}
    )
    fila.fallos += 1
    if fila.fallos == MAX_INTENTOS:
        fila.bloqueado_hasta = ahora + timedelta(seconds=VENTANA_SEGUNDOS)
        logger.warning("login_bloqueado", extra={"identificador": clave})
    fila.save(update_fields=["fallos", "bloqueado_hasta", "updated_at"])


def reiniciar(identificador: str) -> None:
    """Borra los fallos del identificador (login correcto o desbloqueo manual)."""
    AccesoFallido.objects.filter(identificador=_normalizar(identificador)).delete()
