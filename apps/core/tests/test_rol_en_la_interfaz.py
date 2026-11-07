"""G1-02 / G6-06: la interfaz expone el rol en el <body> y oculta con CSS las acciones de escritura
(`.solo-admin`) a OPERADOR y VISOR; el permiso real lo sigue decidiendo el backend (403)."""

from pathlib import Path

import pytest
from django.conf import settings
from django.template.loader import render_to_string
from django.test import RequestFactory

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("fixture,rol", [("usuario_admin", "ADMIN"), ("usuario_visor", "VISOR")])
def test_el_body_lleva_el_rol_del_usuario(request, fixture, rol):
    req = RequestFactory().get("/")
    req.user = request.getfixturevalue(fixture)
    html = render_to_string("base.html", {}, request=req)
    assert f'data-rol="{rol}"' in html


def test_el_css_oculta_solo_admin_a_quien_no_es_admin():
    css = (Path(settings.BASE_DIR) / "apps/core/static/core/css/erp-ui.css").read_text(
        encoding="utf-8"
    )
    assert 'body[data-rol]:not([data-rol="ADMIN"]) .solo-admin' in css


def test_el_css_oculta_solo_escritura_unicamente_al_visor():
    """El OPERADOR escribe en compras, bancos y facturas: `.solo-escritura` solo se oculta al VISOR."""
    css = (Path(settings.BASE_DIR) / "apps/core/static/core/css/erp-ui.css").read_text(
        encoding="utf-8"
    )
    assert 'body[data-rol="VISOR"] .solo-escritura' in css
