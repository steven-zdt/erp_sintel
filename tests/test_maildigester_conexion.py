"""services/maildigester: cliente IMAP real y prueba de conexion (imaplib simulado)."""

import imaplib
from unittest.mock import MagicMock, patch

import pytest

from services.maildigester import MailboxConnectionError, maildigester_test_connection
from services.maildigester.inbox_client import RealIMAPClient

CONFIG = {
    "host": "imap.example.com",
    "port": 993,
    "protocol": "imap",
    "username": "u@example.com",
    "password": "p",
    "use_ssl": True,
}


def test_conecta_con_timeout_de_settings(settings):
    settings.MAILDIGESTER_IMAP_TIMEOUT = 7
    with patch("services.maildigester.inbox_client.imaplib.IMAP4_SSL") as ssl_cls:
        ok, msg = maildigester_test_connection(CONFIG)
    assert ok, msg
    assert ssl_cls.call_args.kwargs["timeout"] == 7
    ssl_cls.return_value.login.assert_called_once_with("u@example.com", "p")
    ssl_cls.return_value.logout.assert_called()


def test_starttls_usa_imap4_plano(settings):
    with patch("services.maildigester.inbox_client.imaplib.IMAP4") as plano:
        ok, _ = maildigester_test_connection(
            {**CONFIG, "port": 143, "use_ssl": False, "use_starttls": True}
        )
    assert ok
    plano.return_value.starttls.assert_called_once()


def test_gmail_con_credenciales_invalidas_explica_app_password():
    conexion = MagicMock()
    conexion.login.side_effect = imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials")
    with patch("services.maildigester.inbox_client.imaplib.IMAP4_SSL", return_value=conexion):
        ok, msg = maildigester_test_connection({**CONFIG, "host": "imap.gmail.com"})
    assert not ok
    assert "Contraseña de aplicación" in msg


def test_host_inalcanzable():
    with patch(
        "services.maildigester.inbox_client.imaplib.IMAP4_SSL",
        side_effect=TimeoutError("timed out"),
    ):
        ok, msg = maildigester_test_connection(CONFIG)
    assert not ok
    assert "imap.example.com:993" in msg


def test_campos_faltantes_y_pop3():
    ok, msg = maildigester_test_connection({"host": "h"})
    assert not ok and "Faltan campos" in msg
    ok, msg = maildigester_test_connection({**CONFIG, "protocol": "pop3"})
    assert not ok and "IMAP" in msg


def test_cliente_sin_password_lanza_error():
    with pytest.raises(MailboxConnectionError, match="password"):
        RealIMAPClient().connect({"host": "h", "username": "u"})
