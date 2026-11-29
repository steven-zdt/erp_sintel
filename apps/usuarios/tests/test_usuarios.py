"""Usuarios: email unico sin distinguir mayusculas, login por email/usuario y bloqueo por intentos fallidos."""

from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth import authenticate, get_user_model
from django.core.management import call_command
from django.db import IntegrityError, transaction

from apps.usuarios import intentos
from apps.usuarios.models import AccesoFallido

User = get_user_model()
CLAVE = "Clave-Segura-2026!"


def bloquear(identificador):
    for _ in range(intentos.MAX_INTENTOS):
        authenticate(username=identificador, password="mala")


def pasa_el_tiempo(segundos=intentos.VENTANA_SEGUNDOS + 1):
    delta = timedelta(seconds=segundos)
    for fila in AccesoFallido.objects.all():
        fila.primer_fallo -= delta
        if fila.bloqueado_hasta:
            fila.bloqueado_hasta -= delta
        fila.save()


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
    pasa_el_tiempo()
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


@pytest.mark.django_db
def test_el_bloqueo_no_depende_de_la_cache(settings):
    """Sin Redis la cache no guarda nada (IGNORE_EXCEPTIONS): el bloqueo vive en la BD."""
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}}
    User.objects.create_user(email="ana@sintel.co", password=CLAVE)
    bloquear("ana@sintel.co")
    assert authenticate(username="ana@sintel.co", password=CLAVE) is None


@pytest.mark.django_db
def test_los_fallos_viejos_no_se_acumulan_ni_se_guardan():
    for _ in range(intentos.MAX_INTENTOS - 1):
        authenticate(username="ana@sintel.co", password="mala")
    pasa_el_tiempo()
    authenticate(username="otro@sintel.co", password="mala")
    assert [f.identificador for f in AccesoFallido.objects.all()] == ["otro@sintel.co"]
    authenticate(username="ana@sintel.co", password="mala")
    assert AccesoFallido.objects.get(identificador="ana@sintel.co").fallos == 1


@pytest.mark.django_db
def test_el_bloqueo_dura_la_ventana_desde_el_fallo_que_bloquea():
    for _ in range(intentos.MAX_INTENTOS - 1):
        authenticate(username="ana@sintel.co", password="mala")
    pasa_el_tiempo(intentos.VENTANA_SEGUNDOS - 60)
    authenticate(username="ana@sintel.co", password="mala")
    assert intentos.segundos_restantes("ana@sintel.co") > intentos.VENTANA_SEGUNDOS - 60
    pasa_el_tiempo(120)  # la ventana de conteo vencio, el bloqueo no
    authenticate(username="otro@sintel.co", password="mala")
    assert intentos.bloqueado("ana@sintel.co")


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/login/", "/admin/login/"])
def test_la_pantalla_avisa_que_el_acceso_esta_bloqueado(client, url):
    datos = {"username": "ana@sintel.co", "password": "mala"}
    for _ in range(intentos.MAX_INTENTOS - 1):
        assert "Acceso bloqueado" not in client.post(url, datos).content.decode()
    pagina = client.post(url, datos).content.decode()
    assert "Acceso bloqueado por 5 intentos fallidos" in pagina and "15 minutos" in pagina


@pytest.mark.django_db
def test_el_comando_lista_y_desbloquea_por_email_y_usuario():
    u = User.objects.create_user(username="ana", email="ana@sintel.co", password=CLAVE)
    bloquear("ana")
    bloquear("ana@sintel.co")
    salida = StringIO()
    call_command("desbloquear_acceso", stdout=salida)
    assert "ana@sintel.co: 5 fallos" in salida.getvalue()
    assert "ana: 5 fallos" in salida.getvalue()
    salida = StringIO()
    call_command("desbloquear_acceso", "ANA@sintel.co", stdout=salida)
    assert "desbloqueado" in salida.getvalue()
    assert authenticate(username="ana", password=CLAVE) == u
    salida = StringIO()
    call_command("desbloquear_acceso", stdout=salida)
    assert "No hay accesos bloqueados" in salida.getvalue()


@pytest.mark.django_db
def test_el_comando_desbloquea_todos():
    bloquear("uno@sintel.co")
    bloquear("dos@sintel.co")
    call_command("desbloquear_acceso", "--todos", stdout=StringIO())
    assert not intentos.bloqueados().exists()


@pytest.mark.django_db
def test_un_admin_desbloquea_desde_admin(client):
    jefe = User.objects.create_superuser(email="jefe@sintel.co", password=CLAVE)
    bloquear("ana@sintel.co")
    client.force_login(jefe)
    pagina = client.get("/admin/usuarios/accesofallido/")
    assert pagina.status_code == 200 and "ana@sintel.co" in pagina.content.decode()
    client.post(
        "/admin/usuarios/accesofallido/",
        {"action": "desbloquear", "_selected_action": [AccesoFallido.objects.get().pk]},
    )
    assert not intentos.bloqueado("ana@sintel.co")
