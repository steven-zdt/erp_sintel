"""
Endpoints de ingesta por correo (Fase 6, paso 6.4): /api/v1/facturas/ingesta-correo/*.

Encolado (on_commit + task_id propio), permisos, lookups por uuid, staging de
candidatos, importacion selectiva y el flujo completo API -> Celery (eager) con
un buzon IMAP falso.
"""

from unittest.mock import patch

import pytest

from apps.empresa.services.business_service import MailInboxConfigService
from apps.facturas.models import (
    DocumentProcessing,
    Factura,
    MailIngestionCandidate,
    MailIngestionRun,
)
from tests.mail_fakes import FakeIMAPClient, adjunto, cufe, ubl

pytestmark = pytest.mark.django_db

BASE = "/api/v1/facturas/ingesta-correo/"
APPLY_FETCH = "services.maildigester.tasks.fetch_and_process_billing_mail.apply_async"
APPLY_SEARCH = "services.maildigester.tasks.search_billing_mail_candidates.apply_async"
FAKE_IMAP = "services.maildigester.pipeline.RealIMAPClient"
NIL = "00000000-0000-0000-0000-000000000000"


@pytest.fixture(autouse=True)
def _importacion_directa_encendida(settings):
    """`run/` (Procesar bandeja completa) esta apagado por defecto; estas pruebas ejercen su camino tecnico.
    Que por defecto este apagado (403) y no importe nada se prueba en test_mail_ingestion_bandeja.py."""
    settings.MAILDIGESTER_ALLOW_DIRECT_IMPORT = True


@pytest.fixture
def buzon(empresa):
    return MailInboxConfigService.crear(
        {"nombre": "Buzon", "imap_host": "imap.test", "imap_username": "u", "imap_password": "x"}
    )


def _run_de_busqueda(buzon, mensajes, api_admin, capture):
    """Busqueda real (Celery eager) contra un buzon falso; devuelve el run."""
    with patch(FAKE_IMAP, FakeIMAPClient(mensajes)), capture(execute=True):
        resp = api_admin.post(
            f"{BASE}search/",
            {"config_uuid": str(buzon.uuid), "date_from": "2024-01-01", "date_to": "2024-01-31"},
            format="json",
        )
    assert resp.status_code == 202, resp.json()
    return MailIngestionRun.objects.get(uuid=resp.json()["run_uuid"])


# --- Encolado ---


def test_run_encola_en_commit_con_task_id_propio(
    api_admin, buzon, django_capture_on_commit_callbacks
):
    with patch(APPLY_FETCH) as apply_async, django_capture_on_commit_callbacks(execute=True):
        resp = api_admin.post(
            f"{BASE}run/",
            {"config_uuid": str(buzon.uuid), "date_from": "2026-09-01", "date_to": "2026-09-30"},
            format="json",
        )
    assert resp.status_code == 202, resp.json()
    assert set(resp.json()) == {"run_uuid", "status"}
    run = MailIngestionRun.objects.get(uuid=resp.json()["run_uuid"])
    assert run.mailbox_config == buzon and run.status == "PENDING"

    kwargs = apply_async.call_args.kwargs
    assert kwargs["task_id"] == run.task_id
    assert kwargs["kwargs"] == {
        "config_uuid": str(buzon.uuid),
        "limit_messages": 50,
        "date_from": "2026-09-01",  # str ISO: el payload de Celery es JSON
        "date_to": "2026-09-30",
    }


def test_dos_encolados_seguidos_no_chocan(api_admin, buzon, django_capture_on_commit_callbacks):
    """Regresion del CRM: los runs nacian con task_id='PENDING' (columna unica). Ahora, ademas, un buzon admite
    un solo run activo: el segundo encolado seguido se rechaza (409) y, terminado el primero, se acepta otro."""
    with patch(APPLY_FETCH), django_capture_on_commit_callbacks(execute=True):
        primero = api_admin.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
        segundo = api_admin.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
        assert primero.status_code == 202 and segundo.status_code == 409
        assert segundo.json()["error"] == "ingesta_en_curso"
        assert segundo.json()["run_uuid"] == primero.json()["run_uuid"]
        MailIngestionRun.objects.update(status="SUCCESS")  # el primero termino
        assert (
            api_admin.post(
                f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json"
            ).status_code
            == 202
        )
    assert MailIngestionRun.objects.values("task_id").distinct().count() == 2


def test_run_no_encola_si_la_transaccion_no_confirma(api_admin, buzon):
    with patch(APPLY_FETCH) as apply_async:
        api_admin.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
    apply_async.assert_not_called()  # en tests la transaccion nunca confirma


def test_broker_caido_responde_503_y_el_run_queda_failed(
    api_admin, buzon, django_capture_on_commit_callbacks
):
    """Antes: 500 y un run PENDING para siempre en el historial."""
    with (
        patch(APPLY_FETCH, side_effect=ConnectionRefusedError("redis")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        resp = api_admin.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
    # En tests el on_commit corre al salir del bloque: el run ya quedo FAILED aunque la
    # respuesta (calculada antes) fue 202. Con autocommit (runserver) la vista responde 503.
    run = MailIngestionRun.objects.get(uuid=resp.json()["run_uuid"])
    assert run.status == "FAILED" and "Celery/Redis" in run.summary["error"]


def test_run_started_by_es_el_perfil(
    api_admin, usuario_admin, buzon, django_capture_on_commit_callbacks
):
    from apps.perfil.services.business_service import PerfilBusinessService

    perfil = PerfilBusinessService().get_or_initialize_profile(usuario_admin)
    with patch(APPLY_FETCH), django_capture_on_commit_callbacks(execute=True):
        resp = api_admin.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
    assert MailIngestionRun.objects.get(uuid=resp.json()["run_uuid"]).started_by == perfil


@pytest.mark.parametrize("ruta", ["run/", "search/"])
def test_buzon_inactivo_o_inexistente_404(api_admin, buzon, ruta):
    fechas = {"date_from": "2024-01-01", "date_to": "2024-01-31"}
    MailInboxConfigService.actualizar(buzon.uuid, {"is_active": False})
    for config in (str(buzon.uuid), NIL):
        resp = api_admin.post(f"{BASE}{ruta}", {"config_uuid": config, **fechas}, format="json")
        assert resp.status_code == 404
        assert resp.json()["error"] == "config_not_found"
    assert not MailIngestionRun.objects.exists()


def test_validaciones_de_entrada(api_admin, buzon):
    config = str(buzon.uuid)
    casos = [
        (
            "run/",
            {"config_uuid": config, "date_from": "2026-09-30", "date_to": "2026-09-01"},
            "date_to",
        ),
        ("run/", {"config_uuid": "7"}, "config_uuid"),  # el PK ya no sirve
        ("run/", {"config_uuid": config, "limit_messages": 0}, "limit_messages"),
        ("search/", {"config_uuid": config}, "date_from"),  # fechas obligatorias
    ]
    for ruta, body, campo in casos:
        resp = api_admin.post(f"{BASE}{ruta}", body, format="json")
        assert resp.status_code == 400, (ruta, body)
        assert campo in resp.json()


def test_search_guarda_criterios(api_admin, buzon, django_capture_on_commit_callbacks):
    with patch(APPLY_SEARCH) as apply_async, django_capture_on_commit_callbacks(execute=True):
        resp = api_admin.post(
            f"{BASE}search/",
            {"config_uuid": str(buzon.uuid), "date_from": "2024-01-01", "date_to": "2024-01-31"},
            format="json",
        )
    run = MailIngestionRun.objects.get(uuid=resp.json()["run_uuid"])
    assert run.search_criteria == {
        "date_from": "2024-01-01",
        "date_to": "2024-01-31",
        "limit_messages": 50,
    }
    assert apply_async.call_args.kwargs["kwargs"]["config_uuid"] == str(buzon.uuid)


# --- Permisos ---


def test_anonimo_401(client):
    assert client.get(f"{BASE}runs/").status_code == 401


def test_visor_no_ve_ni_opera_y_operador_si_puede(api_visor, api_operador, buzon):
    """OPERADOR y ADMIN ingestan (decision 2026-10-24). VISOR ni lee: los candidatos traen asunto, remitente y XML
    de terceros (decision del plan del Mail Digester, 2026-10-26)."""
    run = MailIngestionRun.objects.create(task_id="t", mailbox_config=buzon, status="SUCCESS")
    for ruta in ("runs/", f"runs/{run.uuid}/", "pending/", "pending/summary/"):
        assert api_visor.get(f"{BASE}{ruta}").status_code == 403, ruta
        assert api_operador.get(f"{BASE}{ruta}").status_code == 200, ruta
    assert (
        api_visor.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json").status_code
        == 403
    )
    resp = api_visor.post(
        f"{BASE}runs/{run.uuid}/import-selected/", {"candidate_uuids": [NIL]}, format="json"
    )
    assert resp.status_code == 403
    # OPERADOR: pasa el permiso (encola el run; el import sin candidatos validos es un error de negocio, no de rol).
    encolado = api_operador.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
    assert encolado.status_code in (202, 503), encolado.content
    resp = api_operador.post(
        f"{BASE}runs/{run.uuid}/import-selected/", {"candidate_uuids": [NIL]}, format="json"
    )
    assert resp.status_code != 403, resp.content


# --- Lectura ---


def test_runs_lista_detalle_y_documentos_por_uuid(api_admin, buzon):
    run = MailIngestionRun.objects.create(
        task_id="t", mailbox_config=buzon, status="SUCCESS", counts={"imported": 1}
    )
    DocumentProcessing.objects.create(run=run, filename="a.xml", status="SUCCESS", numero="F1")

    lista = api_admin.get(f"{BASE}runs/").json()["results"]
    assert lista[0]["uuid"] == str(run.uuid) and "id" not in lista[0] and "task_id" not in lista[0]
    detalle = api_admin.get(f"{BASE}runs/{run.uuid}/").json()
    assert detalle["counts"] == {"imported": 1} and "summary" in detalle
    docs = api_admin.get(f"{BASE}runs/{run.uuid}/documents/").json()["results"]
    assert docs == [
        {
            "filename": "a.xml",
            "document_type": None,
            "handler": None,
            "domain": None,
            "status": "SUCCESS",
            "numero": "F1",
            "error_message": None,
            "created_at": docs[0]["created_at"],
        }
    ]
    for ruta in (f"runs/{NIL}/", f"runs/{NIL}/documents/", f"runs/{NIL}/candidates/", "runs/123/"):
        assert api_admin.get(f"{BASE}{ruta}").status_code == 404, ruta


def test_xml_de_candidato(api_admin, buzon, settings):
    run = MailIngestionRun.objects.create(task_id="t", mailbox_config=buzon)
    cand = MailIngestionCandidate.objects.create(
        run=run, sha256="x", xml_text="<Invoice/>", source_filename="f.xml"
    )
    resp = api_admin.get(f"{BASE}candidates/{cand.uuid}/xml/")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/xml"
    assert resp["X-Content-Type-Options"] == "nosniff"
    assert resp.content == b"<Invoice/>"
    assert api_admin.get(f"{BASE}candidates/{NIL}/xml/").status_code == 404

    with patch("apps.facturas.api.views_mail_ingestion.MAX_INLINE_BYTES", 5):
        resp = api_admin.get(f"{BASE}candidates/{cand.uuid}/xml/")
    assert resp["Content-Disposition"] == 'attachment; filename="f.xml"'


# --- Flujo completo: busqueda -> candidatos -> importacion selectiva ---


def test_busqueda_e_importacion_selectiva(api_admin, buzon, django_capture_on_commit_callbacks):
    mensajes = {
        1: [adjunto("nueva.xml", ubl("N1", cufe("N1")))],
        2: [adjunto("otra.xml", ubl("N2", cufe("N2")))],
        3: [adjunto("ajena.xml", ubl("A1", cufe("A1"), emisor="800111222", receptor="811000111"))],
    }
    run = _run_de_busqueda(buzon, mensajes, api_admin, django_capture_on_commit_callbacks)
    assert run.status == "READY_FOR_REVIEW"

    candidatos = api_admin.get(f"{BASE}runs/{run.uuid}/candidates/").json()["results"]
    assert {c["numero"] for c in candidatos} == {"N1", "N2", "A1"}
    assert all("xml_text" not in c and "dto" not in c and "id" not in c for c in candidatos)
    listos = api_admin.get(f"{BASE}runs/{run.uuid}/candidates/?status=READY").json()["results"]
    assert {c["numero"] for c in listos} == {"N1", "N2"}

    por_numero = {c["numero"]: c["uuid"] for c in candidatos}
    resp = api_admin.post(
        f"{BASE}runs/{run.uuid}/import-selected/",
        {"candidate_uuids": [por_numero["N1"], por_numero["A1"], NIL]},
        format="json",
    )
    assert resp.status_code == 200, resp.json()
    data = resp.json()
    # N1 se importa; A1 (tercero, REQUIRES_REVIEW) NO se carga: se informa omitido con su motivo; NIL no existe.
    assert (data["imported"], data["errors"], data["skipped"]) == (1, 0, 2)
    motivos = {r["candidate_uuid"]: r for r in data["results"]}
    assert motivos[por_numero["A1"]]["status"] == "SKIPPED"
    assert "Requiere revision" in motivos[por_numero["A1"]]["error"]
    assert Factura.objects.filter(numero="N1").exists()
    assert not Factura.objects.filter(numero__in=["N2", "A1"]).exists()

    n1 = MailIngestionCandidate.objects.get(uuid=por_numero["N1"])
    a1 = MailIngestionCandidate.objects.get(uuid=por_numero["A1"])
    assert n1.status == "IMPORTED" and n1.document_processing.status == "SUCCESS"
    assert (
        n1.factura == Factura.objects.get(numero="N1") and n1.acted_at is not None
    )  # vinculo archivo -> factura
    assert a1.status == "REQUIRES_REVIEW" and a1.document_processing is None

    # Doble clic: el ya importado se salta, no se duplica.
    resp = api_admin.post(
        f"{BASE}runs/{run.uuid}/import-selected/",
        {"candidate_uuids": [por_numero["N1"]]},
        format="json",
    )
    assert resp.json()["skipped"] == 1
    assert Factura.objects.filter(numero="N1").count() == 1


def test_importar_candidato_de_otro_run_se_salta(
    api_admin, buzon, django_capture_on_commit_callbacks
):
    run = _run_de_busqueda(
        buzon,
        {1: [adjunto("n.xml", ubl("N1", cufe("N1")))]},
        api_admin,
        django_capture_on_commit_callbacks,
    )
    otro = MailIngestionRun.objects.create(task_id="otro", mailbox_config=buzon)
    cand = MailIngestionCandidate.objects.get(run=run)
    resp = api_admin.post(
        f"{BASE}runs/{otro.uuid}/import-selected/",
        {"candidate_uuids": [str(cand.uuid)]},
        format="json",
    )
    assert resp.json()["skipped"] == 1 and not Factura.objects.exists()
    assert (
        api_admin.post(
            f"{BASE}runs/{run.uuid}/import-selected/", {"candidate_uuids": []}, format="json"
        ).status_code
        == 400
    )


def test_procesar_bandeja_completa_de_punta_a_punta(
    api_admin, buzon, django_capture_on_commit_callbacks
):
    cliente = FakeIMAPClient({1: [adjunto("f.xml", ubl("F1", cufe("F1")))], 2: []})
    with patch(FAKE_IMAP, cliente), django_capture_on_commit_callbacks(execute=True):
        resp = api_admin.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
    detalle = api_admin.get(f"{BASE}runs/{resp.json()['run_uuid']}/").json()
    assert detalle["status"] == "SUCCESS" and detalle["counts"]["imported"] == 1
    assert Factura.objects.filter(numero="F1").exists()


# --- UI ---


def test_modulo_maildigester_muestra_los_botones(client, usuario_admin, settings):
    client.force_login(usuario_admin)
    pagina = client.get("/").content.decode()
    assert 'id="btn-sync-mail"' in pagina and 'id="btn-bandeja-correo"' in pagina and 'id="btn-escanear-correo"' in pagina
    # "Procesar toda la bandeja" importaba sin seleccion del usuario: ya no esta en la pantalla.
    assert "btn-sync-mail-full" not in pagina
    settings.MAILDIGESTER_ENABLED = False
    pagina = client.get("/").content.decode()
    assert 'id="btn-sync-mail"' not in pagina and 'id="btn-bandeja-correo"' not in pagina
