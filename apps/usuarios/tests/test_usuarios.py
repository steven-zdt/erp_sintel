"""Usuarios: email unico sin distinguir mayusculas, login por email/usuario y bloqueo por intentos fallidos."""

import pytest
from django.contrib.auth import authenticate, get_user_model
from django.core.cache import cache
from django.db import IntegrityError, transaction

from apps.usuarios import intentos

User = get_user_model()
CLAVE = "Clave-Segura-2026!"


@pytest.fixture(autouse=True)
def cache_limpia():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
def test_el_email_se_guarda_en_minusculas():
    u = User.objects.create_user(email="  Ana@Sintel.CO ", password=CLAVE)
    assert u.email == "ana@sintel.co"
    u.email = "ANA@Sintel.co"
    u.save(update_fields=["first_name"])
    u.refresh_from_db()
    assert u.email == "ana@sintel.co"


@pytest.mark.django_db
def test_no_hay_dos_usuarios_con_el_mismo_email_en_distinta_caja():
    User.objects.create_user(email="dup@sintel.co", password=CLAVE)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user(email="DUP@sintel.co", password=CLAVE)
    # Tambien frente a un UPDATE que se salte save() (el indice en minusculas es la ultima barrera).
    otro = User.objects.create_user(email="otro@sintel.co", password=CLAVE)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=otro.pk).update(email="DUP@sintel.co")


@pytest.mark.django_db
def test_login_por_email_o_usuario_sin_importar_la_caja():
    u = User.objects.create_user(username="ana", email="ana@sintel.co", password=CLAVE)
    assert authenticate(username="ANA@sintel.co", password=CLAVE) == u
    assert authenticate(username="Ana", password=CLAVE) == u
    assert authenticate(username="ana", password="otra") is None


@pytest.mark.django_db
def test_usuario_inactivo_no_entra():
    User.objects.create_user(email="off@sintel.co", password=CLAVE, is_active=False)
    assert authenticate(username="off@sintel.co", password=CLAVE) is None


@pytest.mark.django_db
def test_username_automatico_no_choca():
    a = User.objects.create_user(email="juan@uno.co", password=CLAVE)
    b = User.objects.create_user(email="juan@dos.co", password=CLAVE)
    assert a.username == "juan" and b.username == "juan2"


@pytest.mark.django_db
def test_bloqueo_tras_cinco_fallos_incluso_con_la_clave_correcta():
    u = User.objects.create_user(email="ana@sintel.co", password=CLAVE)
    for _ in range(intentos.MAX_INTENTOS):
        assert authenticate(username="ana@sintel.co", password="mala") is None
    assert intentos.bloqueado("ana@sintel.co")
    assert authenticate(username="ana@sintel.co", password=CLAVE) is None
    cache.clear()  # pasa la ventana de bloqueo
    assert authenticate(username="ana@sintel.co", password=CLAVE) == u


@pytest.mark.django_db
def test_un_login_correcto_reinicia_el_contador():
    u = User.objects.create_user(email="ana@sintel.co", password=CLAVE)
    for _ in range(intentos.MAX_INTENTOS - 1):
        authenticate(username="ana@sintel.co", password="mala")
    assert authenticate(username="ana@sintel.co", password=CLAVE) == u
    for _ in range(intentos.MAX_INTENTOS - 1):
        authenticate(username="ana@sintel.co", password="mala")
    assert not intentos.bloqueado("ana@sintel.co")


@pytest.mark.django_db
def test_identificador_inexistente_tambien_cuenta(client):
    for _ in range(intentos.MAX_INTENTOS):
        client.post("/login/", {"username": "nadie@sintel.co", "password": "x"})
    assert intentos.bloqueado("nadie@sintel.co")


@pytest.mark.django_db
def test_el_endpoint_jwt_tambien_se_bloquea(client):
    User.objects.create_user(email="ana@sintel.co", password=CLAVE)
    for _ in range(intentos.MAX_INTENTOS):
        r = client.post(
            "/api/v1/auth/token/",
            {"username": "ana@sintel.co", "password": "mala"},
            content_type="application/json",
        )
        assert r.status_code == 401
    r = client.post(
        "/api/v1/auth/token/",
        {"username": "ana@sintel.co", "password": CLAVE},
        content_type="application/json",
    )
    assert r.status_code == 401
