"""Buzon Gmail: un usuario truncado se rechaza al guardar, la contrasena de aplicacion se guarda sin espacios y el
mensaje de rechazo de Gmail dice con que usuario se intento (caso real: 'nombre@gmail' sin .com)."""

import pytest

from apps.empresa.models import MailInboxConfig
from apps.empresa.services.mailbox_provider import build_mailbox_config
from services.maildigester.inbox_client import RealIMAPClient
from services.security.crypto import decrypt_password

URL = "/api/v1/empresas/mail-inbox-config/"
_HTTPS = {"HTTP_X_FORWARDED_PROTO": "https"}
CLAVE_CON_ESPACIOS = "abcd efgh ijkl mnop"  # asi la muestra Google


@pytest.fixture(autouse=True)
def _proxy_tls(settings):
    settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")


def _post(api, **extra):
    datos = {
        "nombre": "Gmail",
        "provider": "gmail",
        "email_address": "empresa@gmail.com",
        "imap_username": "empresa@gmail.com",
        "imap_password": CLAVE_CON_ESPACIOS,
        **extra,
    }
    return api.post(URL, datos, format="json", **_HTTPS)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "usuario", ["empresa@gmail", "empresa", "empresa@", "@gmail.com", "empresa gmail.com"]
)
def test_un_usuario_gmail_truncado_o_mal_escrito_se_rechaza_al_guardar(api_admin, usuario):
    r = _post(api_admin, imap_username=usuario)
    assert r.status_code in (400, 422), r.content
    assert "imap_username" in str(r.json()) and "no es una direccion de correo valida" in str(
        r.json()
    )
    assert not MailInboxConfig.objects.exists()


@pytest.mark.django_db
def test_un_correo_principal_invalido_tambien_se_rechaza(api_admin):
    r = _post(api_admin, email_address="empresa@gmail", imap_username="")
    assert r.status_code in (400, 422) and "email_address" in str(r.json())


@pytest.mark.django_db
def test_un_usuario_de_otro_proveedor_que_no_es_correo_se_acepta(api_admin):
    r = api_admin.post(
        URL,
        {
            "nombre": "Servidor propio",
            "provider": "custom",
            "imap_host": "mail.empresa.test",
            "imap_username": "facturas",  # usuario simple, sin @: valido en servidores propios
            "imap_password": "x",
        },
        format="json",
        **_HTTPS,
    )
    assert r.status_code == 201, r.content


@pytest.mark.django_db
def test_otro_proveedor_con_arroba_si_valida_el_correo(api_admin):
    r = api_admin.post(
        URL,
        {
            "nombre": "X",
            "provider": "custom",
            "imap_host": "mail.test",
            "imap_username": "facturas@empresa",
            "imap_password": "x",
        },
        format="json",
        **_HTTPS,
    )
    assert r.status_code in (400, 422) and "imap_username" in str(r.json())


@pytest.mark.django_db
def test_la_contrasena_de_aplicacion_de_gmail_se_guarda_sin_espacios(api_admin):
    r = _post(api_admin)
    assert r.status_code == 201, r.content
    cfg = MailInboxConfig.objects.get()
    assert decrypt_password(cfg.imap_password) == "abcdefghijklmnop"
    assert "imap_password" not in r.json()


@pytest.mark.django_db
def test_una_contrasena_ya_guardada_con_espacios_se_usa_sin_ellos_al_conectar(empresa):
    from apps.empresa.services.business_service import MailInboxConfigService
    from services.security.crypto import encrypt_password

    cfg = MailInboxConfigService.crear(
        {
            "nombre": "G",
            "provider": "gmail",
            "email_address": "e@gmail.com",
            "imap_username": "e@gmail.com",
            "imap_password": "x",
        }
    )
    MailInboxConfig.objects.filter(pk=cfg.pk).update(
        imap_password=encrypt_password(CLAVE_CON_ESPACIOS)
    )  # dato antiguo
    cfg.refresh_from_db()
    assert build_mailbox_config(cfg)["password"] == "abcdefghijklmnop"


def test_el_rechazo_de_gmail_dice_con_que_usuario_se_intento():
    msg = RealIMAPClient._mensaje_autenticacion(
        "imap.gmail.com",
        Exception("[AUTHENTICATIONFAILED] Invalid credentials (Failure)"),
        "sintel.technology@gmail",
    )
    assert "«sintel.technology@gmail»" in msg and "dirección completa" in msg
    assert "apppasswords" in msg and "Invalid credentials" in msg
    # sin usuario (llamadas antiguas) sigue funcionando
    assert "Usuario con el que se intentó" not in RealIMAPClient._mensaje_autenticacion(
        "imap.gmail.com", Exception("[AUTHENTICATIONFAILED]")
    )
    # otro servidor: tambien se informa el usuario
    assert "«u»" in RealIMAPClient._mensaje_autenticacion(
        "imap.otro.test", Exception("Invalid credentials"), "u"
    )
