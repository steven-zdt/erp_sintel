"""
Cifrado simetrico (Fernet) de secretos guardados en BD: hoy, las contrasenas
IMAP/SMTP de `empresa.MailInboxConfig`.

Clave: `settings.MAILCFG_FERNET_KEY` (variable de entorno del mismo nombre).
- Produccion: obligatoria; sin ella cifrar/descifrar lanza ValueError.
- DEBUG sin clave: se genera una de desarrollo y se cachea en
  `.cache/fernet_dev_key.bin` (fuera de git). Sin esa cache cada reinicio
  generaba una clave nueva y dejaba indescifrable lo ya guardado.

Mismo contrato que crm_sintel (apps/services/security/crypto.py); a diferencia
del CRM, la clave se lee de settings y no directamente de os.environ.
"""

import logging
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

log = logging.getLogger(__name__)

# Clave de desarrollo ya leida/generada (solo rama DEBUG sin MAILCFG_FERNET_KEY).
_dev_key: bytes | None = None


def _dev_key_path() -> Path:
    return Path(settings.BASE_DIR) / ".cache" / "fernet_dev_key.bin"


def _get_dev_key() -> bytes:
    global _dev_key
    if _dev_key is not None:
        return _dev_key
    path = _dev_key_path()
    if path.exists():
        try:
            key = path.read_bytes().strip()
            Fernet(key)
            _dev_key = key
            return key
        except ValueError:
            log.warning("Cache de clave Fernet de desarrollo invalida (%s); se regenera.", path)
    key = Fernet.generate_key()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(key)
    except OSError as exc:
        log.warning("No se pudo persistir la clave Fernet de desarrollo: %s", exc)
    log.warning(
        "Clave Fernet de desarrollo generada en %s. En produccion configure MAILCFG_FERNET_KEY.",
        path,
    )
    _dev_key = key
    return key


def get_fernet() -> Fernet:
    key = getattr(settings, "MAILCFG_FERNET_KEY", "")
    if key:
        try:
            return Fernet(key.encode() if isinstance(key, str) else key)
        except ValueError as exc:
            raise ValueError("MAILCFG_FERNET_KEY no es una clave Fernet valida.") from exc
    if settings.DEBUG:
        return Fernet(_get_dev_key())
    raise ValueError(
        "MAILCFG_FERNET_KEY no configurada. Configure esta variable en produccion "
        "para cifrar las contrasenas de correo."
    )


def encrypt_password(password: str) -> str:
    """Cifra un secreto. Vacio/None se devuelve tal cual. ValueError si no hay clave."""
    if not password:
        return password
    return get_fernet().encrypt(password.encode()).decode()


def decrypt_password(encrypted_password: str) -> str:
    """Descifra un secreto. ValueError si la clave no corresponde o el valor no es un token."""
    if not encrypted_password:
        return encrypted_password
    try:
        return get_fernet().decrypt(encrypted_password.encode()).decode()
    except InvalidToken as exc:
        raise ValueError(
            "No se pudo descifrar la contrasena (clave incorrecta o dato no cifrado)."
        ) from exc
