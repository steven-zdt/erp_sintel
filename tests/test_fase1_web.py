"""Flujo web de la Fase 1: login por sesion, workspace, logout y reset de contrasena."""

import re
from collections import Counter

import pytest
from django.core import mail

pytestmark = pytest.mark.django_db


def test_workspace_exige_login(client):
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp["Location"].startswith("/login/")


def test_login_por_email_y_username(client, usuario_operador):
    for identificador in ("operador@sintel.co", usuario_operador.username):
        resp = client.post("/login/", {"username": identificador, "password": "x-Clave-123"})
        assert resp.status_code == 302, identificador
        assert resp["Location"] == "/"
        client.logout()


def test_login_invalido(client, usuario_operador):
    resp = client.post("/login/", {"username": "operador@sintel.co", "password": "mala"})
    assert resp.status_code == 200
    assert resp.context["form"].errors


def test_workspace_muestra_solo_modulos_migrados(client, usuario_admin, empresa):
    client.force_login(usuario_admin)
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'id="tab-empresa"' in html
    assert 'id="tab-perfil"' in html
    assert 'id="tab-clientes"' in html
    assert 'id="tab-proveedores"' in html
    assert 'id="tab-inventario"' in html
    assert 'id="tab-empleados"' in html
    assert 'id="tab-contabilidad"' in html
    assert 'id="tab-gastos"' in html
    assert 'id="tab-cotizaciones"' in html
    assert 'id="tab-facturas"' in html
    assert 'id="tab-proyectos"' in html
    assert 'id="tab-compras"' in html
    assert 'id="tab-ventas"' in html
    assert 'id="tab-bancos"' in html
    assert 'id="tab-dashboard"' in html
    assert 'id="centro-aprobaciones-section"' in html
    assert "approvals/js/features/centro_aprobaciones.js" in html
    assert empresa.razon_social in html
    assert "csrftoken" in resp.cookies


def test_logout_post(client, usuario_admin):
    client.force_login(usuario_admin)
    resp = client.post("/logout/")
    assert resp.status_code == 302
    assert client.get("/").status_code == 302


def test_reset_password_flujo_completo(client, usuario_operador):
    resp = client.post("/reset-password/", {"email": "operador@sintel.co"})
    assert resp.status_code == 302
    assert len(mail.outbox) == 1

    enlace = re.search(r"http://[^/]+(/reset-password/\S+/)", mail.outbox[0].body).group(1)
    resp = client.get(enlace, follow=True)
    assert resp.status_code == 200
    confirm_url = resp.redirect_chain[-1][0]
    resp = client.post(
        confirm_url,
        {"new_password1": "Nueva-Clave-987", "new_password2": "Nueva-Clave-987"},
    )
    assert resp.status_code == 302
    usuario_operador.refresh_from_db()
    assert usuario_operador.check_password("Nueva-Clave-987")


def test_jwt_con_email(client, usuario_operador):
    resp = client.post(
        "/api/v1/auth/token/",
        {"username": "operador@sintel.co", "password": "x-Clave-123"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    token = resp.json()["access"]
    me = client.get("/api/v1/perfil/perfiles/me/", HTTP_AUTHORIZATION=f"Bearer {token}")
    assert me.status_code == 200
    assert me.json()["rol"] == "OPERADOR"


def test_paginas_error_renderizan(client, usuario_admin):
    client.force_login(usuario_admin)
    resp = client.get("/no-existe/")
    assert resp.status_code == 404


def test_workspace_carga_una_sola_vez_los_scripts_de_pantalla(client, usuario_admin, empresa):
    """Un script de pantalla cargado dos veces registra dos veces sus clics (doble consulta o doble guardado)."""
    client.force_login(usuario_admin)
    html = client.get("/").content.decode()

    rutas = re.findall(r'<script[^>]+src="([^"]+)"', html)
    de_pantalla = [r for r in rutas if "/features/" in r or r.endswith(".ui.js")]

    assert any(r.endswith("reporte.ui.js") for r in de_pantalla)
    assert any(r.endswith("proyectos_editor.js") for r in de_pantalla)
    assert sorted(r for r, veces in Counter(de_pantalla).items() if veces > 1) == []
