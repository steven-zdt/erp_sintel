"""services/security/crypto.py: cifrado Fernet de contrasenas de buzones (Fase 6)."""

import pytest
from cryptography.fernet import Fernet

from services.security import crypto
from services.security.crypto import decrypt_password, encrypt_password


def test_roundtrip_y_vacios():
    token = encrypt_password("secreto")
    assert token != "secreto"
    assert decrypt_password(token) == "secreto"
    assert encrypt_password("") == ""
    assert decrypt_password(None) is None


def test_descifrar_con_otra_clave_o_texto_plano_lanza_valueerror(settings):
    token = encrypt_password("secreto")
    with pytest.raises(ValueError):
        decrypt_password("no-es-un-token")
    settings.MAILCFG_FERNET_KEY = Fernet.generate_key().decode()
    with pytest.raises(ValueError):
        decrypt_password(token)


def test_produccion_sin_clave_lanza_valueerror(settings):
    settings.DEBUG = False
    settings.MAILCFG_FERNET_KEY = ""
    with pytest.raises(ValueError, match="MAILCFG_FERNET_KEY"):
        encrypt_password("secreto")


def test_clave_invalida_lanza_valueerror(settings):
    settings.MAILCFG_FERNET_KEY = "no-es-base64"
    with pytest.raises(ValueError, match="no es una clave Fernet valida"):
        encrypt_password("secreto")


def test_debug_sin_clave_persiste_clave_de_desarrollo(settings, tmp_path, monkeypatch):
    settings.DEBUG = True
    settings.MAILCFG_FERNET_KEY = ""
    settings.BASE_DIR = tmp_path
    monkeypatch.setattr(crypto, "_dev_key", None)

    token = encrypt_password("secreto")
    cache = tmp_path / ".cache" / "fernet_dev_key.bin"
    assert cache.exists()

    # Un "reinicio" del proceso (sin la clave en memoria) sigue descifrando.
    monkeypatch.setattr(crypto, "_dev_key", None)
    assert decrypt_password(token) == "secreto"
