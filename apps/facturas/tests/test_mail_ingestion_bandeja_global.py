"""Mail Digester: la bandeja es global (pendientes de cualquier busqueda) y se carga desde ella."""

import pytest

from apps.facturas.models import Factura, MailIngestionCandidate
from apps.facturas.services import mail_ingestion_service as svc
from apps.facturas.tests.test_mail_ingestion_bandeja import AJENO, BASE, buscar, buzon, xml  # noqa: F401
from tests.mail_fakes import adjunto, cufe, ubl

pytestmark = pytest.mark.django_db


def test_se_carga_desde_la_bandeja_lo_pendiente_de_cualquier_busqueda(buzon, api_admin):  # noqa: F811
    run1, cliente = buscar(buzon, {1: [xml(1)]}, "t1")
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(
        buzon, {**cliente.mensajes, 2: [xml(2)]}, "t2", rescan=True
    )  # el F1 ya estaba (de la busqueda 1); sin memoria, se vuelve a leer y se reconoce por huella
    por = {c.numero: c for c in MailIngestionCandidate.objects.all()}
    assert por["F1"].run == run1 and por["F1"].last_seen_run == run2
    resp = api_admin.post(
        f"{BASE}pending/import-selected/",
        {"candidate_uuids": [str(por["F1"].uuid), str(por["F2"].uuid)]},
        format="json",
    )
    data = resp.json()
    assert resp.status_code == 200 and (data["imported"], data["skipped"]) == (2, 0)
    assert Factura.objects.count() == 2 and api_admin.get(f"{BASE}pending/").json()["results"] == []


def test_la_bandeja_se_filtra_por_estado_pero_solo_entre_pendientes(buzon, api_admin):  # noqa: F811
    ajeno = adjunto("ajeno.xml", ubl("X1", cufe("x0001"), emisor=AJENO, receptor="811000111"))
    run, _ = buscar(buzon, {1: [xml(1)], 2: [ajeno]}, "t1")
    listos = api_admin.get(f"{BASE}pending/?status=READY").json()["results"]
    assert [c["numero"] for c in listos] == ["F1"]
    svc.import_selected_candidates(run=run, candidate_uuids=[listos[0]["uuid"]])
    assert (
        api_admin.get(f"{BASE}pending/?status=IMPORTED").json()["results"] == []
    )  # lo resuelto no es bandeja
    pendientes = api_admin.get(f"{BASE}pending/?status=REQUIRES_REVIEW").json()["results"]
    assert [c["numero"] for c in pendientes] == ["X1"]


def test_cargar_desde_la_bandeja_exige_operador_o_admin(buzon, api_visor, api_operador):  # noqa: F811
    buscar(buzon, {1: [xml(1)]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    cuerpo = {"candidate_uuids": [str(cand.uuid)]}
    assert (
        api_visor.post(f"{BASE}pending/import-selected/", cuerpo, format="json").status_code == 403
    )
    assert (
        api_operador.post(f"{BASE}pending/import-selected/", cuerpo, format="json").status_code
        == 200
    )
    assert Factura.objects.count() == 1
