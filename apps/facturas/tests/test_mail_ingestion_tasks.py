"""
Tareas de ingesta por correo (Fase 6, paso 6.3) con un buzon IMAP falso:
services/maildigester/tasks.py + MailIngestionRun/DocumentProcessing/
MailIngestionCandidate/MailInboxState + limpieza de candidatos.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

from apps.empresa.services.business_service import MailInboxConfigService
from apps.facturas.models import (
    DocumentProcessing,
    Factura,
    MailInboxState,
    MailIngestionCandidate,
    MailIngestionRun,
)
from apps.facturas.services.inbox_state import update_inbox_state
from apps.facturas.tasks import limpiar_candidatos_ingesta_antiguos
from services.maildigester.tasks import (
    fetch_and_process_billing_mail,
    search_billing_mail_candidates,
)
from tests.mail_fakes import NIT_CLIENTE, FakeIMAPClient, adjunto, cufe, ubl

pytestmark = pytest.mark.django_db

AJENO = "800111222"


@pytest.fixture
def buzon(empresa):
    return MailInboxConfigService.crear(
        {
            "nombre": "Buzon test",
            "imap_host": "imap.test",
            "imap_password": "x",
            "imap_username": "u",
        }
    )


def _correr(tarea, buzon, cliente, task_id="t-1", **kwargs):
    """Crea el run (como hara el servicio de encolado) y ejecuta la tarea con el buzon falso."""
    MailIngestionRun.objects.get_or_create(task_id=task_id, defaults={"mailbox_config": buzon})
    with patch("services.maildigester.pipeline.RealIMAPClient", cliente):
        resultado = tarea.apply(kwargs={"config_uuid": str(buzon.uuid), **kwargs}, task_id=task_id)
    return resultado.get(), MailIngestionRun.objects.get(task_id=task_id)


# --- fetch_and_process_billing_mail (Procesar Bandeja Completa) ---


def test_recorre_todo_el_buzon_aunque_los_lotes_traigan_pocas_facturas(buzon):
    """
    Regresion del CRM: con lotes de 3 correos y solo 1 factura en el primero, el CRM
    cortaba tras el primer lote (comparaba XML encontrados contra mensajes por lote).
    """
    mensajes = {uid: [] for uid in range(1, 8)}
    mensajes[1] = [adjunto("f1.xml", ubl("F1", cufe("1")))]
    mensajes[6] = [adjunto("f6.xml", ubl("F6", cufe("6")))]

    res, run = _correr(
        fetch_and_process_billing_mail, buzon, FakeIMAPClient(mensajes), limit_messages=3
    )

    assert res["status"] == "SUCCESS", res
    assert run.status == "SUCCESS" and run.finished_at
    assert run.counts["imported"] == 2 and run.counts["errors"] == 0
    assert set(Factura.objects.values_list("cufe", flat=True)) == {cufe("1"), cufe("6")}
    assert MailInboxState.objects.get(mailbox_config=buzon).last_seen_uid == 7
    docs = DocumentProcessing.objects.filter(run=run)
    assert docs.count() == 2
    assert set(docs.values_list("status", flat=True)) == {"SUCCESS"}
    assert {d.handler for d in docs} == {"InvoiceHandler"}


def test_incremental_solo_procesa_correos_nuevos_y_detecta_duplicados(buzon):
    mensajes = {1: [adjunto("f1.xml", ubl("F1", cufe("1")))]}
    cliente = FakeIMAPClient(mensajes)
    _correr(fetch_and_process_billing_mail, buzon, cliente, task_id="t-1")

    # Sin correos nuevos: no reprocesa el UID 1.
    res, run = _correr(fetch_and_process_billing_mail, buzon, cliente, task_id="t-2")
    assert run.counts["processed"] == 0 and res["status"] == "SUCCESS"

    # Llega el mismo XML reenviado en un correo nuevo: DUPLICATE, no una segunda factura.
    mensajes[2] = [adjunto("reenvio.xml", ubl("F1", cufe("1")))]
    res, run = _correr(fetch_and_process_billing_mail, buzon, cliente, task_id="t-3")
    assert run.counts["duplicates"] == 1 and run.counts["imported"] == 0
    assert Factura.objects.count() == 1
    assert MailInboxState.objects.get(mailbox_config=buzon).last_seen_uid == 2


def test_documento_ajeno_e_invalido_quedan_como_error_con_motivo(buzon):
    cliente = FakeIMAPClient(
        {
            1: [adjunto("ok.xml", ubl("F1", cufe("1")))],
            2: [adjunto("ajeno.xml", ubl("X1", cufe("X"), emisor=AJENO, receptor="811000111"))],
        }
    )
    res, run = _correr(fetch_and_process_billing_mail, buzon, cliente)

    assert run.status == "PARTIAL_SUCCESS"
    assert run.counts["imported"] == 1 and run.counts["errors"] == 1
    ajeno = DocumentProcessing.objects.get(run=run, filename="ajeno.xml")
    assert ajeno.status == "INVALID"
    assert "no coincide con el emisor ni con el receptor" in ajeno.error_message


def test_sin_ninguna_importacion_el_run_es_failed(buzon):
    cliente = FakeIMAPClient(
        {1: [adjunto("ajeno.xml", ubl("X1", cufe("X"), emisor=AJENO, receptor="811000111"))]}
    )
    res, run = _correr(fetch_and_process_billing_mail, buzon, cliente)
    assert run.status == "FAILED" and res["ok"] is False


def test_compra_recibida_se_importa_como_compra(buzon):
    cliente = FakeIMAPClient(
        {1: [adjunto("compra.xml", ubl("C1", cufe("C"), emisor=NIT_CLIENTE, receptor="900123456"))]}
    )
    _correr(fetch_and_process_billing_mail, buzon, cliente)
    assert Factura.objects.get().naturaleza == Factura.Naturaleza.COMPRA


def test_rango_de_fechas_no_mueve_el_cursor(buzon):
    cliente = FakeIMAPClient({5: [adjunto("f5.xml", ubl("F5", cufe("5")))]})
    res, run = _correr(
        fetch_and_process_billing_mail, buzon, cliente, date_from="2024-01-01", date_to="2024-01-31"
    )
    assert run.counts["imported"] == 1
    assert not MailInboxState.objects.filter(
        mailbox_config=buzon, last_seen_uid__isnull=False
    ).exists()


def test_cancelacion_cooperativa(buzon):
    MailIngestionRun.objects.create(
        task_id="t-1", mailbox_config=buzon, status=MailIngestionRun.Status.CANCEL_REQUESTED
    )
    cliente = FakeIMAPClient({1: [adjunto("f1.xml", ubl("F1", cufe("1")))]})
    res, run = _correr(fetch_and_process_billing_mail, buzon, cliente)
    assert res["canceled"] is True
    assert cliente.conexiones == 0  # se detiene antes de tocar el buzon
    assert run.status == "CANCELED"
    assert not Factura.objects.exists()


def test_buzon_inactivo_falla_y_deja_el_run_en_failed(buzon):
    MailInboxConfigService.actualizar(buzon.uuid, {"is_active": False})
    with pytest.raises(type(buzon).DoesNotExist):
        _correr(fetch_and_process_billing_mail, buzon, FakeIMAPClient({}))
    run = MailIngestionRun.objects.get(task_id="t-1")
    assert run.status == "FAILED" and run.summary.get("error")


# --- search_billing_mail_candidates (staging por rango de fechas) ---


def test_busqueda_deja_candidatos_sin_crear_facturas(buzon):
    Factura.objects.create(
        numero="YA1",
        cufe=cufe("YA"),
        fecha_emision=timezone.now(),
        emisor_nit="900123456",
        receptor_nit=NIT_CLIENTE,
        naturaleza=Factura.Naturaleza.VENTA,
        total=10,
    )
    cliente = FakeIMAPClient(
        {
            1: [adjunto("nueva.xml", ubl("N1", cufe("N1")))],
            2: [adjunto("ajena.xml", ubl("A1", cufe("A1"), emisor=AJENO, receptor="811000111"))],
            3: [adjunto("ya.xml", ubl("YA1", cufe("YA")))],
            4: [adjunto("viejo.rar", b"Rar!\x1a\x07\x00", "application/x-rar-compressed")],
        }
    )
    res, run = _correr(
        search_billing_mail_candidates,
        buzon,
        cliente,
        date_from="2024-01-01",
        date_to="2024-01-31",
        limit_messages=2,
    )

    assert run.status == "READY_FOR_REVIEW", run.summary
    assert run.counts["new_candidates"] == 2
    assert run.counts["already_imported"] == 1
    assert run.counts["unsupported"] == 1
    assert run.counts["processed"] == 4
    estados = dict(MailIngestionCandidate.objects.filter(run=run).values_list("numero", "status"))
    assert estados == {"N1": "READY", "A1": "REQUIRES_REVIEW", "YA1": "ALREADY_IMPORTED"}
    nueva = MailIngestionCandidate.objects.get(numero="N1")
    assert nueva.belongs_to_tenant is True and nueva.dto and nueva.total == 119000
    assert nueva.message_uid == 1 and nueva.asunto == "Factura 1"
    assert MailIngestionCandidate.objects.get(numero="A1").belongs_to_tenant is False
    # Ni facturas nuevas ni cursor movido.
    assert Factura.objects.count() == 1
    assert not MailInboxState.objects.filter(last_seen_uid__isnull=False).exists()


def test_busqueda_no_marca_ni_mueve_correos_y_la_importacion_si(buzon):
    """Regresion del CRM: la busqueda (no persiste nada) finalizaba los correos igual que importar."""
    MailInboxConfigService.actualizar(buzon.uuid, {"imap_move_processed_to": "Procesados"})
    buscar = FakeIMAPClient({1: [adjunto("f1.xml", ubl("F1", cufe("1")))]})
    _correr(
        search_billing_mail_candidates,
        buzon,
        buscar,
        task_id="s",
        date_from="2024-01-01",
        date_to=None,
    )
    assert buscar.finalizados == []

    importar = FakeIMAPClient({1: [adjunto("f1.xml", ubl("F1", cufe("1")))]})
    _correr(fetch_and_process_billing_mail, buzon, importar, task_id="f")
    assert importar.finalizados == [1]


def test_busqueda_con_mas_mensajes_que_el_tope_lo_reporta(buzon, settings):
    settings.MAILDIGESTER_SEARCH_MAX_MESSAGES = 2
    cliente = FakeIMAPClient(
        {u: [adjunto(f"f{u}.xml", ubl(f"F{u}", cufe(str(u))))] for u in range(1, 5)}
    )
    res, run = _correr(
        search_billing_mail_candidates, buzon, cliente, date_from="2024-01-01", date_to=None
    )
    assert run.counts["truncated"] is True
    assert run.counts["new_candidates"] == 2
    assert "rango de fechas mas corto" in run.summary["truncation_notice"]


def test_busqueda_repetida_no_duplica_candidatos(buzon):
    cliente = FakeIMAPClient({1: [adjunto("f1.xml", ubl("F1", cufe("1")))]})
    _correr(search_billing_mail_candidates, buzon, cliente, date_from="2024-01-01", date_to=None)
    with patch("services.maildigester.pipeline.RealIMAPClient", cliente):
        search_billing_mail_candidates.apply(
            kwargs={"config_uuid": str(buzon.uuid), "date_from": "2024-01-01", "date_to": None},
            task_id="t-1",
        )
    assert MailIngestionCandidate.objects.count() == 1


# --- Cursor y limpieza ---


def test_cursor_nunca_retrocede(buzon):
    update_inbox_state(buzon.uuid, 10, 3)
    update_inbox_state(buzon.uuid, 4, 1)
    state = MailInboxState.objects.get(mailbox_config=buzon)
    assert (state.last_seen_uid, state.total_processed) == (10, 3)


def test_limpieza_vacia_el_contenido_de_lo_resuelto_pero_nunca_borra_la_huella(buzon):
    """El registro es la memoria de deduplicacion: se libera el XML pesado de lo resuelto y viejo; la fila queda."""
    run = MailIngestionRun.objects.create(task_id="a", status="READY_FOR_REVIEW")
    viejo = timezone.now() - timedelta(days=10)
    filas = {}
    for sha, estado in (
        ("s-importado", "IMPORTED"),
        ("s-ignorado", "IGNORED"),
        ("s-pendiente", "READY"),
        ("s-revision", "REQUIRES_REVIEW"),
    ):
        filas[sha] = MailIngestionCandidate.objects.create(
            run=run, sha256=sha, status=estado, xml_text="<Invoice/>", dto={"x": 1}
        )
    MailIngestionCandidate.objects.filter(sha256="s-importado").update(updated_at=viejo)
    MailIngestionCandidate.objects.filter(sha256="s-ignorado").update(updated_at=viejo)
    MailIngestionCandidate.objects.filter(sha256="s-pendiente").update(updated_at=viejo)

    assert limpiar_candidatos_ingesta_antiguos.apply(kwargs={"dias": 7}).get() == {"purgados": 2}

    def contenido(sha):
        c = MailIngestionCandidate.objects.get(sha256=sha)
        return bool(c.xml_text), c.dto

    assert contenido("s-importado") == (False, {}) and contenido("s-ignorado") == (False, {})
    assert contenido("s-pendiente") == (True, {"x": 1})  # un pendiente no se toca por viejo que sea
    assert contenido("s-revision") == (True, {"x": 1})  # reciente
    assert MailIngestionCandidate.objects.count() == 4  # ninguna fila se borra
    assert MailIngestionRun.objects.count() == 1
