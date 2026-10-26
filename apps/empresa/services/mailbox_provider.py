"""
Unico punto desde donde maildigester obtiene credenciales de correo.

Arma el MailboxConfigDTO de un MailInboxConfig: aplica los presets de Gmail y
descifra las contrasenas. Ningun otro modulo lee imap_password/smtp_password.

Diferencia con crm_sintel: si el descifrado falla, el CRM caia al valor crudo
(para filas legacy en texto plano) y terminaba enviando el token cifrado como
contrasena. Aqui no hay filas legacy: se lanza MailboxCredentialsError con un
mensaje accionable.
"""

from apps.empresa.models import MailInboxConfig
from services.maildigester.schemas import MailboxConfigDTO
from services.security.crypto import decrypt_password


class MailboxCredentialsError(ValueError):
    """La contrasena guardada no se puede descifrar con la clave actual."""


def _descifrar(valor: str | None, campo: str) -> str:
    if not valor:
        return ""
    try:
        return decrypt_password(valor)
    except ValueError as exc:
        raise MailboxCredentialsError(
            f"No se pudo descifrar la contrasena {campo} guardada (MAILCFG_FERNET_KEY cambio?). "
            "Vuelva a ingresarla en la configuracion del buzon."
        ) from exc


def build_mailbox_config(cfg: MailInboxConfig) -> MailboxConfigDTO:
    """DTO de conexion de una configuracion ya cargada (con sus campos de contrasena)."""
    if cfg.provider == MailInboxConfig.PROVIDER_GMAIL:
        imap_host, imap_port, imap_ssl, imap_starttls = "imap.gmail.com", 993, True, False
        # Gmail: 587 STARTTLS por defecto; 465 SSL si se desmarco STARTTLS.
        smtp_starttls = cfg.smtp_starttls
        smtp_host = "smtp.gmail.com"
        smtp_port = 587 if smtp_starttls else (cfg.smtp_port or 465)
        smtp_ssl = not smtp_starttls
    else:
        imap_host = cfg.imap_host or ""
        imap_port = cfg.imap_port or 993
        imap_ssl = cfg.imap_ssl
        imap_starttls = cfg.imap_starttls
        smtp_host = cfg.smtp_host or ""
        smtp_port = cfg.smtp_port or 587
        smtp_ssl = cfg.smtp_ssl
        smtp_starttls = cfg.smtp_starttls

    username = cfg.imap_username or cfg.email_address or ""
    password = _descifrar(cfg.imap_password, "IMAP")
    smtp_password = _descifrar(cfg.smtp_password, "SMTP") or password
    if cfg.provider == MailInboxConfig.PROVIDER_GMAIL:
        # Google muestra la contrasena de aplicacion en 4 grupos separados por espacios; no los lleva.
        password = "".join(password.split())
        smtp_password = "".join(smtp_password.split())

    return {
        "provider": cfg.provider,
        "host": imap_host,
        "port": imap_port,
        "protocol": "imap",
        "ssl": imap_ssl,
        "starttls": imap_starttls,
        "username": username,
        "password": password,
        "mailbox": cfg.imap_mailbox or "INBOX",
        "mark_as_seen": cfg.imap_mark_as_seen,
        "move_processed_to": cfg.imap_move_processed_to or None,
        "max_attachment_mb": cfg.imap_max_attachment_mb or 50,
        "smtp": {
            "host": smtp_host,
            "port": smtp_port,
            "ssl": smtp_ssl,
            "starttls": smtp_starttls,
            "username": cfg.smtp_username or cfg.email_address or username,
            "password": smtp_password,
        },
    }


def get_mailbox_config(config_uuid) -> MailboxConfigDTO:
    """
    DTO listo para el pipeline de maildigester.

    Raises:
        MailInboxConfig.DoesNotExist: no existe o esta inactiva.
        MailboxCredentialsError: la contrasena no se puede descifrar.
    """
    cfg = MailInboxConfig.objects.get(uuid=config_uuid, is_active=True)
    return build_mailbox_config(cfg)
