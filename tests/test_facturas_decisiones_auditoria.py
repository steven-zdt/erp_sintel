"""Decisiones de la auditoria de facturas (2026-10-24): OPERADOR carga e ingesta; un solo bloqueo fiscal."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.dian import MockTransportAdapter, NullTransportAdapter
from apps.facturas.services.electronic_invoice_service import _exigir_emision_autorizada


def _xml():
    return SimpleUploadedFile("x.xml", b"<no-es-ubl/>", content_type="application/xml")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "ruta",
    [
        "/api/v1/facturas/upload-ubl/",
        "/api/v1/facturas/import-list/preview/",
    ],
)
def test_operador_puede_cargar_facturas_y_visor_no(api_operador, api_visor, ruta):
    campo = "files" if "upload-ubl" in ruta else "file"
    sin_permiso = api_visor.post(ruta, {campo: _xml()}, format="multipart")
    assert sin_permiso.status_code == 403
    r = api_operador.post(ruta, {campo: _xml()}, format="multipart")
    assert r.status_code != 403, r.content  # pasa el permiso (puede rechazar el archivo, no el rol)


@pytest.mark.django_db
def test_operador_puede_lanzar_la_ingesta_del_correo_y_visor_no(api_operador, api_visor):
    cuerpo = {
        "mailbox_uuid": "00000000-0000-0000-0000-000000000000",
        "desde": "2026-01-01",
        "hasta": "2026-01-02",
    }
    assert (
        api_visor.post("/api/v1/facturas/ingesta-correo/run/", cuerpo, format="json").status_code
        == 403
    )
    r = api_operador.post("/api/v1/facturas/ingesta-correo/run/", cuerpo, format="json")
    assert r.status_code != 403, (
        r.content
    )  # sin buzon valido responde 4xx de negocio, no de permisos


class _TransporteReal:
    """Cualquier adaptador que no sea el nulo ni el simulado cuenta como transporte real hacia la DIAN."""


def test_un_transporte_real_exige_la_emision_autorizada(monkeypatch):
    from apps.ventas.services import business_service as ventas

    monkeypatch.setattr(ventas, "EMISION_FISCAL_VENTA_AUTORIZADA", False)
    _exigir_emision_autorizada(NullTransportAdapter())  # honesto: nunca emite
    _exigir_emision_autorizada(
        MockTransportAdapter(scenario="TEST_ACCEPTED")
    )  # solo con su flag de QA
    with pytest.raises(ValueError, match="emision fiscal esta bloqueada"):
        _exigir_emision_autorizada(_TransporteReal())

    monkeypatch.setattr(ventas, "EMISION_FISCAL_VENTA_AUTORIZADA", True)
    _exigir_emision_autorizada(_TransporteReal())  # autorizada por codigo revisado: se permite
