"""Facturas reales del correo que no se podian guardar: consecutivos de 10 digitos y emisores con varios CIIU."""

import pytest

from apps.facturas.models import Factura, MailIngestionCandidate
from apps.facturas.services import mail_ingestion_service as svc
from apps.facturas.tests.test_mail_ingestion_bandeja import buscar, buzon  # noqa: F401
from tests.mail_fakes import adjunto, cufe, ubl

pytestmark = pytest.mark.django_db


def test_un_numero_de_10_digitos_se_importa(buzon):  # noqa: F811
    """TV4310310207 (consecutivo 4310310207 > 2^31) daba 'integer out of range' y quedaba FAILED."""
    run, _ = buscar(buzon, {1: [adjunto("tv.xml", ubl("TV4310310207", cufe("tv0001")))]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    resultado = svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])
    assert resultado["imported"] == 1 and resultado["errors"] == 0, resultado
    factura = Factura.objects.get()
    assert (factura.numero, factura.consecutivo) == ("TV4310310207", 4310310207)


def test_un_emisor_con_varios_ciiu_se_guarda(buzon):  # noqa: F811
    """'3091;4541;4542;4649' (19 caracteres) superaba varchar(10) y la factura no se guardaba."""
    run, _ = buscar(buzon, {1: [adjunto("f.xml", ubl("F1", cufe("f0001")))]}, "t1")
    svc.import_selected_candidates(
        run=run, candidate_uuids=[MailIngestionCandidate.objects.get().uuid]
    )
    factura = Factura.objects.get()
    factura.emisor_actividad_ciiu = "3091;4541;4542;4649"
    factura.autorizacion_rango_desde, factura.autorizacion_rango_hasta = 4310000000, 4310999999
    factura.save()
    factura.refresh_from_db()
    assert factura.emisor_actividad_ciiu == "3091;4541;4542;4649"
    assert (factura.autorizacion_rango_desde, factura.autorizacion_rango_hasta) == (
        4310000000,
        4310999999,
    )
