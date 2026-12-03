"""MailInboxConfig (Fase 6, paso 6.1): API, cifrado de contrasenas, presets Gmail y UI."""

from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet

from apps.empresa.models import MailInboxConfig
from apps.empresa.services import MailboxCredentialsError, get_mailbox_config
from apps.empresa.services.business_service import MailInboxConfigService
from services.security.crypto import decrypt_password

pytestmark = pytest.mark.django_db

URL = "/api/v1/empresas/mail-inbox-config/"
URL_TABLA = "/ui/empresa/mailinboxconfig/tabla/"
PROBAR = "apps.empresa.services.business_service.maildigester_test_connection"
SECRETO = "app-password-de-prueba"


# pytest-django corre con DEBUG=False: la escritura exige HTTPS (RequiresHTTPSForWrites).
# Los clientes de este modulo llegan "por HTTPS" como detras del proxy que termina TLS
# (SECURE_PROXY_SSL_HEADER); un test puede forzar HTTP con HTTP_X_FORWARDED_PROTO="http".
_HTTPS = {"HTTP_X_FORWARDED_PROTO": "https"}


@pytest.fixture(autouse=True)
def _proxy_tls(settings):
    settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")


@pytest.fixture
def api_admin(api_admin):
    api_admin.defaults.update(_HTTPS)
    return api_admin


@pytest.fixture
def api_operador(api_operador):
    api_operador.defaults.update(_HTTPS)
    return api_operador


@pytest.fixture
def api_visor(api_visor):
    api_visor.defaults.update(_HTTPS)
    return api_visor


def _payload(**extra):
    return {
        "nombre": "Buzon facturas",
        "email_address": "facturas@example.com",
        "provider": "custom",
        "imap_host": "imap.example.com",
        "imap_port": 993,
        "imap_username": "facturas@example.com",
        "imap_password": SECRETO,
        **extra,
    }


def _crear(**extra) -> MailInboxConfig:
    return MailInboxConfigService.crear(_payload(**extra))


def _sin_secretos(data: dict):
    assert "imap_password" not in data
    assert "smtp_password" not in data
    assert SECRETO not in str(data)


# --- API: CRUD y permisos ---


def test_anonimo_recibe_401(client):
    assert client.get(URL).status_code == 401


def test_crud_completo_admin(api_admin):
    resp = api_admin.post(URL, _payload(), format="json")
    assert resp.status_code == 201, resp.json()
    creado = resp.json()
    _sin_secretos(creado)
    assert "id" not in creado
    uuid = creado["uuid"]

    config = MailInboxConfig.objects.get(uuid=uuid)
    assert config.imap_password != SECRETO
    assert decrypt_password(config.imap_password) == SECRETO

    resp = api_admin.get(f"{URL}{uuid}/")
    assert resp.status_code == 200
    _sin_secretos(resp.json())
    assert resp.json()["username_display"] == "***@example.com"

    resp = api_admin.patch(f"{URL}{uuid}/", {"nombre": "Renombrado"}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["nombre"] == "Renombrado"

    lista = api_admin.get(URL).json()
    assert lista["count"] == 1
    _sin_secretos(lista["results"][0])

    assert api_admin.delete(f"{URL}{uuid}/").status_code == 200
    assert not MailInboxConfig.objects.exists()


def test_patch_con_contrasena_vacia_conserva_la_guardada(api_admin):
    config = _crear()
    cifrada = config.imap_password
    resp = api_admin.patch(
        f"{URL}{config.uuid}/", {"imap_password": "", "nombre": "X"}, format="json"
    )
    assert resp.status_code == 200, resp.json()
    config.refresh_from_db()
    assert config.imap_password == cifrada


def test_patch_con_contrasena_nueva_la_cifra(api_admin):
    config = _crear()
    resp = api_admin.patch(f"{URL}{config.uuid}/", {"imap_password": "nueva"}, format="json")
    assert resp.status_code == 200
    config.refresh_from_db()
    assert decrypt_password(config.imap_password) == "nueva"


def test_crear_sin_contrasena_es_rechazado(api_admin):
    payload = _payload()
    del payload["imap_password"]
    resp = api_admin.post(URL, payload, format="json")
    assert resp.status_code == 400
    assert "imap_password" in resp.json()
    assert not MailInboxConfig.objects.exists()


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("email_address", "no-es-un-email"),
        ("imap_port", 70000),
        ("imap_max_attachment_mb", 51),
        ("nombre", "   "),
    ],
)
def test_validaciones_de_entrada(api_admin, campo, valor):
    resp = api_admin.post(URL, _payload(**{campo: valor}), format="json")
    assert resp.status_code == 400
    assert campo in resp.json()


def test_uuid_inexistente_404(api_admin):
    assert api_admin.get(f"{URL}00000000-0000-0000-0000-000000000000/").status_code == 404


def test_visor_y_operador_solo_leen(api_visor, api_operador):
    config = _crear()
    for api in (api_visor, api_operador):
        assert api.get(URL).status_code == 200
        assert api.post(URL, _payload(), format="json").status_code == 403
        assert api.patch(f"{URL}{config.uuid}/", {"nombre": "X"}, format="json").status_code == 403
        assert api.delete(f"{URL}{config.uuid}/").status_code == 403
        assert api.post(f"{URL}{config.uuid}/test-connection/").status_code == 403


def test_filtros_del_listado(api_admin):
    _crear(nombre="Activo custom")
    _crear(nombre="Inactivo gmail", provider="gmail", is_active=False)

    def nombres(qs):
        return {r["nombre"] for r in api_admin.get(f"{URL}{qs}").json()["results"]}

    assert nombres("?is_active=true") == {"Activo custom"}
    assert nombres("?is_active=false") == {"Inactivo gmail"}
    assert nombres("?provider=gmail") == {"Inactivo gmail"}
    assert nombres("?search=activo") == {"Activo custom", "Inactivo gmail"}
    assert nombres("?is_active=true&page_size=100") == {"Activo custom"}


# --- Seguridad: cifrado y HTTPS ---


def test_fallo_de_cifrado_no_persiste_texto_plano(api_admin):
    with patch(
        "apps.empresa.services.business_service.encrypt_password",
        side_effect=ValueError("sin clave"),
    ):
        resp = api_admin.post(URL, _payload(), format="json")
    assert resp.status_code == 400
    assert "MAILCFG_FERNET_KEY" in resp.json()["error"]
    assert not MailInboxConfig.objects.exists()


def test_fallo_de_cifrado_en_update_conserva_la_anterior(api_admin):
    config = _crear()
    cifrada = config.imap_password
    with patch(
        "apps.empresa.services.business_service.encrypt_password",
        side_effect=ValueError("clave invalida"),
    ):
        resp = api_admin.patch(
            f"{URL}{config.uuid}/", {"imap_password": "en-texto-plano"}, format="json"
        )
    assert resp.status_code == 400
    config.refresh_from_db()
    assert config.imap_password == cifrada


def test_fuera_de_debug_la_escritura_exige_https(api_admin, settings):
    settings.DEBUG = False
    http = {"HTTP_X_FORWARDED_PROTO": "http"}
    resp = api_admin.post(URL, _payload(), format="json", **http)
    assert resp.wsgi_request.scheme == "http"
    assert resp.status_code == 403
    assert "HTTPS" in str(resp.json())
    assert not MailInboxConfig.objects.exists()

    assert api_admin.get(URL, **http).status_code == 200
    assert api_admin.post(URL, _payload(), format="json").status_code == 201


def test_en_debug_se_permite_http(api_admin, settings):
    settings.DEBUG = True
    resp = api_admin.post(URL, _payload(), format="json", HTTP_X_FORWARDED_PROTO="http")
    assert resp.status_code == 201


def test_sin_clave_en_produccion_no_se_puede_crear(api_admin, settings):
    settings.DEBUG = False
    settings.MAILCFG_FERNET_KEY = ""
    resp = api_admin.post(URL, _payload(), format="json")
    assert resp.status_code == 400
    assert not MailInboxConfig.objects.exists()


# --- Presets de Gmail ---


def test_gmail_fuerza_imap_y_smtp(api_admin):
    resp = api_admin.post(
        URL, _payload(provider="gmail", imap_host="otro.host", imap_port=143), format="json"
    )
    assert resp.status_code == 201, resp.json()
    config = MailInboxConfig.objects.get()
    assert (config.imap_host, config.imap_port, config.imap_ssl, config.imap_starttls) == (
        "imap.gmail.com",
        993,
        True,
        False,
    )
    assert (config.smtp_host, config.smtp_port, config.smtp_starttls) == (
        "smtp.gmail.com",
        587,
        True,
    )


def test_gmail_patch_parcial_no_repone_smtp_por_defecto(api_admin):
    """Regresion del CRM: un PATCH de solo `nombre` reponia smtp_port 587 sobre un 465."""
    config = _crear(provider="gmail", smtp_port=465)
    assert (config.smtp_port, config.smtp_ssl, config.smtp_starttls) == (465, True, False)

    resp = api_admin.patch(f"{URL}{config.uuid}/", {"nombre": "Otro"}, format="json")
    assert resp.status_code == 200
    config.refresh_from_db()
    assert (config.smtp_port, config.smtp_ssl, config.smtp_starttls) == (465, True, False)


# --- Proveedor de credenciales (unico punto que descifra) ---


def test_provider_descifra_y_completa_usuario():
    config = _crear(imap_username="", smtp_password="smtp-secreto")
    dto = get_mailbox_config(config.uuid)
    assert dto["password"] == SECRETO
    assert dto["username"] == "facturas@example.com"
    assert dto["host"] == "imap.example.com"
    assert dto["smtp"]["password"] == "smtp-secreto"


def test_provider_smtp_usa_la_contrasena_imap_por_defecto():
    dto = get_mailbox_config(_crear().uuid)
    assert dto["smtp"]["password"] == SECRETO


def test_provider_gmail_presets():
    config = _crear(provider="gmail")
    dto = get_mailbox_config(config.uuid)
    assert (dto["host"], dto["port"], dto["ssl"], dto["starttls"]) == (
        "imap.gmail.com",
        993,
        True,
        False,
    )
    assert (dto["smtp"]["port"], dto["smtp"]["starttls"]) == (587, True)


def test_provider_rechaza_inactiva():
    config = _crear(is_active=False)
    with pytest.raises(MailInboxConfig.DoesNotExist):
        get_mailbox_config(config.uuid)


def test_provider_con_clave_rotada_falla_con_mensaje_claro(settings):
    config = _crear()
    settings.MAILCFG_FERNET_KEY = Fernet.generate_key().decode()
    with pytest.raises(MailboxCredentialsError, match="Vuelva a ingresarla"):
        get_mailbox_config(config.uuid)


# --- Prueba de conexion ---


def test_test_connection_formulario(api_admin):
    datos = {
        "host": "imap.example.com",
        "port": 993,
        "username": "u@example.com",
        "password": "p",
        "use_ssl": True,
    }
    with patch(PROBAR, return_value=(True, "Conexion exitosa")) as probar:
        resp = api_admin.post(f"{URL}test-connection/", datos, format="json")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "message": "Conexion exitosa"}
    assert probar.call_args.args[0]["password"] == "p"

    with patch(PROBAR, return_value=(False, "Error de autenticacion IMAP")):
        resp = api_admin.post(f"{URL}test-connection/", datos, format="json")
    assert resp.status_code == 400
    assert resp.json()["ok"] is False


def test_test_connection_ssl_y_starttls_juntos_es_invalido(api_admin):
    resp = api_admin.post(
        f"{URL}test-connection/",
        {
            "host": "h",
            "port": 143,
            "username": "u",
            "password": "p",
            "use_ssl": True,
            "use_starttls": True,
        },
        format="json",
    )
    assert resp.status_code == 400
    assert "use_starttls" in resp.json()


def test_test_connection_guardada_usa_contrasena_descifrada(api_admin):
    config = _crear()
    with patch(PROBAR, return_value=(True, "ok")) as probar:
        resp = api_admin.post(f"{URL}{config.uuid}/test-connection/")
    assert resp.status_code == 200, resp.json()
    enviado = probar.call_args.args[0]
    assert enviado["password"] == SECRETO
    assert (enviado["host"], enviado["port"], enviado["use_ssl"]) == ("imap.example.com", 993, True)


def test_test_connection_guardada_con_clave_rotada(api_admin, settings):
    config = _crear()
    settings.MAILCFG_FERNET_KEY = Fernet.generate_key().decode()
    with patch(PROBAR) as probar:
        resp = api_admin.post(f"{URL}{config.uuid}/test-connection/")
    assert resp.status_code == 400
    assert "Vuelva a ingresarla" in resp.json()["message"]
    probar.assert_not_called()


# --- UI (offcanvas HTMX y tabla django-tables2) ---


def test_render_offcanvas_crear_y_editar(api_admin):
    resp = api_admin.get(f"{URL}render-offcanvas/")
    assert resp.status_code == 200
    assert "Nueva Configuracion de Correo" in resp.content.decode()

    config = _crear()
    html = api_admin.get(f"{URL}render-offcanvas/?uuid={config.uuid}").content.decode()
    assert f'data-config-uuid="{config.uuid}"' in html
    assert "Buzon facturas" in html
    assert config.imap_password not in html
    assert SECRETO not in html


def test_tabla_html(client, usuario_admin):
    config = _crear()
    assert client.get(URL_TABLA).status_code == 302  # anonimo -> login
    client.force_login(usuario_admin)
    html = client.get(URL_TABLA).content.decode()
    assert "Buzon facturas" in html
    assert f'data-uuid="{config.uuid}"' in html
    assert config.imap_password not in html
    html = client.get(f"{URL_TABLA}?q=no-existe").content.decode()
    assert "No hay configuraciones de buzon registradas" in html


# --- IMAP siempre cifrado ---


def test_buzon_sin_ssl_ni_starttls_se_rechaza(api_admin):
    resp = api_admin.post(
        URL, _payload(imap_port=143, imap_ssl=False, imap_starttls=False), format="json"
    )
    assert resp.status_code in (400, 422)
    assert "imap_ssl" in resp.json()
    assert MailInboxConfig.objects.count() == 0


def test_buzon_con_starttls_se_acepta(api_admin):
    resp = api_admin.post(
        URL, _payload(imap_port=143, imap_ssl=False, imap_starttls=True), format="json"
    )
    assert resp.status_code == 201


def test_editar_buzon_para_quitarle_el_cifrado_se_rechaza(api_admin):
    config = _crear()
    resp = api_admin.patch(f"{URL}{config.uuid}/", {"imap_ssl": False}, format="json")
    assert resp.status_code in (400, 422)
    config.refresh_from_db()
    assert config.imap_ssl is True


def test_test_connection_sin_cifrado_es_invalido(api_admin):
    resp = api_admin.post(
        f"{URL}test-connection/",
        {"host": "h", "port": 143, "username": "u", "password": "p", "use_ssl": False},
        format="json",
    )
    assert resp.status_code == 400
    assert "use_ssl" in resp.json()
