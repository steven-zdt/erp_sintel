"""Mail Digester: rangos grandes. El tope de mensajes y el presupuesto de tiempo no pierden correos: dejan el punto de
reanudacion (`resume_after_uid`) para pedir el siguiente lote."""

import pytest

from apps.facturas.models import MailIngestionCandidate
from apps.facturas.tests.test_mail_ingestion_bandeja import buscar, buzon, xml  # noqa: F401

pytestmark = pytest.mark.django_db


def test_el_tope_de_mensajes_deja_continuar_en_vez_de_perder_el_resto(buzon, settings):  # noqa: F811
    settings.MAILDIGESTER_SEARCH_MAX_MESSAGES = 3
    cliente_mensajes = {u: [xml(u)] for u in range(1, 8)}  # 7 correos, tope de 3 por busqueda
    run1, cliente = buscar(buzon, cliente_mensajes, "t1")
    assert run1.counts["processed"] == 3 and run1.counts["truncated"] is True
    assert run1.summary["has_more"] is True and run1.summary["resume_after_uid"] == 3
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(buzon, cliente, "t2", after_uid=3)
    assert run2.counts["processed"] == 3 and run2.summary["resume_after_uid"] == 6
    run2.status = "SUCCESS"
    run2.save()
    run3, _ = buscar(buzon, cliente, "t3", after_uid=6)
    assert run3.counts["processed"] == 1 and run3.summary["has_more"] is False
    assert MailIngestionCandidate.objects.count() == 7


def test_el_presupuesto_de_tiempo_corta_el_lote_y_deja_el_punto_de_reanudacion(buzon, settings):  # noqa: F811
    settings.MAILDIGESTER_BATCH_MAX_SECONDS = -1  # agotado desde el primer correo
    run, _ = buscar(buzon, {u: [] for u in range(1, 6)}, "t1")  # correos sin XML
    assert run.counts["processed"] == 1 and run.counts["time_budget_hit"] is True
    assert run.summary["has_more"] is True and run.summary["resume_after_uid"] == 1


def test_sin_truncar_ni_agotar_el_tiempo_no_hay_otro_lote(buzon):  # noqa: F811
    run, _ = buscar(buzon, {u: [xml(u)] for u in range(1, 5)}, "t1")
    assert run.summary["has_more"] is False and run.summary["resume_after_uid"] is None
    assert "time_budget_hit" not in run.counts and "truncated" not in run.counts
