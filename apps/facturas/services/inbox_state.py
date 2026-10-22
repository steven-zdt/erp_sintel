"""
Cursor incremental IMAP por buzon (MailInboxState) para no reprocesar correos.

Solo depende de modelos (sin Celery ni maildigester): lo importan las tareas
de services/maildigester y el servicio de ingesta sin crear ciclos.

Diferencias con crm_sintel: recibe el uuid del buzon (no el PK) y
update_inbox_state() bloquea la fila (select_for_update): el CRM leia,
comparaba y escribia sin lock, y dos ejecuciones concurrentes podian hacer
retroceder el cursor.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.empresa.models import MailInboxConfig
from apps.facturas.models import MailInboxState


def _config_activa(config_uuid) -> MailInboxConfig | None:
    return MailInboxConfig.objects.filter(uuid=config_uuid, is_active=True).first()


def get_or_create_inbox_state(config_uuid) -> MailInboxState:
    """Estado del buzon (last_seen_uid=None en la primera ejecucion = historico completo).

    Raises:
        ValueError: si el buzon no existe o esta inactivo.
    """
    config = _config_activa(config_uuid)
    if config is None:
        raise ValueError(f"La configuracion de buzon {config_uuid} no existe o no esta activa.")
    state, _ = MailInboxState.objects.get_or_create(mailbox_config=config)
    return state


@transaction.atomic
def update_inbox_state(config_uuid, last_uid: int | None, messages_processed: int) -> None:
    """Avanza el cursor tras un lote. Solo avanza (nunca retrocede); buzon borrado/inactivo = no-op."""
    config = _config_activa(config_uuid)
    if config is None or last_uid is None:
        return
    MailInboxState.objects.get_or_create(mailbox_config=config)
    state = MailInboxState.objects.select_for_update().get(mailbox_config=config)
    if state.last_seen_uid is None or last_uid > state.last_seen_uid:
        state.last_seen_uid = last_uid
        state.total_processed += messages_processed
        state.last_run_at = timezone.now()
        state.save(update_fields=["last_seen_uid", "total_processed", "last_run_at", "updated_at"])
