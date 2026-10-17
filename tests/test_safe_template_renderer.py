"""
SafeTemplateHTMLRenderer: las acciones HTML (offcanvas/HTMX) que responden un
dict de error sin `template_name` devuelven su 4xx con un partial de error,
no un 500 por ImproperlyConfigured (bug heredado del CRM).
"""

import pytest


@pytest.mark.django_db
def test_offcanvas_sin_parametros_responde_400_html(client, usuario_admin):
    client.force_login(usuario_admin)
    resp = client.get("/api/v1/contabilidad/pendientes/render-offcanvas/")
    assert resp.status_code == 400
    assert "text/html" in resp["content-type"]
    assert "Parametros app, modelo e id son requeridos." in resp.content.decode()


@pytest.mark.django_db
def test_offcanvas_documento_inexistente_responde_404_html(client, usuario_admin):
    client.force_login(usuario_admin)
    resp = client.get(
        "/api/v1/contabilidad/pendientes/render-offcanvas/",
        {"app": "inventario", "modelo": "MovimientoInventario", "id": "999999"},
    )
    assert resp.status_code == 404
    assert "text/html" in resp["content-type"]
