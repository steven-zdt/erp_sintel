"""
Mail Digester: registro duradero de archivos, bandeja de pendientes, limite de 20 archivos por lote y exclusion por
buzon (PLAN_ACCION_MAILDIGESTER_ACTUALIZADO.md). Buzon IMAP falso; compra y venta se prueban por separado.
"""

import email.message
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

from apps.empresa.services.business_service import MailInboxConfigService
from apps.facturas.models import Factura, MailIngestionCandidate, MailIngestionRun
from apps.facturas.services import mail_ingestion_service as svc
from services.maildigester import pipeline
from services.maildigester.inbox_client import RealIMAPClient
from services.maildigester.tasks import search_billing_mail_candidates
from tests.mail_fakes import NIT_CLIENTE, FakeIMAPClient, adjunto, cufe, ubl

pytestmark = pytest.mark.django_db

BASE = "/api/v1/facturas/ingesta-correo/"
AJENO = "800111222"
FECHAS = {"date_from": "2026-01-01", "date_to": "2026-01-31"}


@pytest.fixture
def buzon(empresa):
    return MailInboxConfigService.crear(
        {"nombre": "Buzon", "imap_host": "imap.test", "imap_username": "u", "imap_password": "x"}
    )


def buscar(buzon, mensajes, task_id, **kw):
    """Una busqueda real (tarea Celery eager) contra un buzon falso; devuelve (run, cliente)."""
    cliente = mensajes if isinstance(mensajes, FakeIMAPClient) else FakeIMAPClient(mensajes)
    MailIngestionRun.objects.get_or_create(task_id=task_id, defaults={"mailbox_config": buzon})
    with patch("services.maildigester.pipeline.RealIMAPClient", cliente):
        search_billing_mail_candidates.apply(
            kwargs={"config_uuid": str(buzon.uuid), **FECHAS, **kw}, task_id=task_id
        ).get()
    return MailIngestionRun.objects.get(task_id=task_id), cliente


def xml(n, **kw):
    return adjunto(f"f{n}.xml", ubl(f"F{n}", cufe(f"u{n:04d}"), **kw))


# ------------------------------------------------------------------ limite de 20 archivos por lote
@pytest.mark.parametrize("n", [0, 1, 19, 20, 21, 45])
def test_un_lote_registra_como_maximo_20_archivos_nuevos(buzon, n):
    """0, 1, 20 y 21 archivos (y mas): nunca mas de 20 por lote; el resto queda para el siguiente."""
    run, _ = buscar(buzon, {u: [xml(u)] for u in range(1, n + 1)}, "t1")
    assert MailIngestionCandidate.objects.count() == min(n, 20)
    assert run.counts["files_registered"] == min(n, 20)
    assert run.summary["max_files_per_batch"] == 20
    assert run.summary["has_more"] is (n > 20)
    assert run.status == "READY_FOR_REVIEW"


def test_un_correo_con_21_xml_deja_el_21_para_el_lote_siguiente(buzon):
    """Cada XML de un correo cuenta por separado. El lote 2 salta los 20 ya registrados (huella) y toma el 21."""
    cliente = FakeIMAPClient({1: [xml(i) for i in range(21)]})
    run1, _ = buscar(buzon, cliente, "t1")
    assert (MailIngestionCandidate.objects.count(), run1.summary["has_more"]) == (20, True)
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(buzon, cliente, "t2")
    assert MailIngestionCandidate.objects.count() == 21
    assert run2.counts["files_registered"] == 1 and run2.summary["has_more"] is False
    assert len(set(MailIngestionCandidate.objects.values_list("sha256", flat=True))) == 21


def test_el_siguiente_lote_continua_despues_del_ultimo_correo_completo(buzon):
    """30 correos de 1 XML: lote 1 = correos 1-20 (resume_after_uid=20); lote 2 con after_uid arranca en el 21."""
    cliente = FakeIMAPClient({u: [xml(u)] for u in range(1, 31)})
    run1, c1 = buscar(buzon, cliente, "t1")
    assert run1.summary["has_more"] and run1.summary["resume_after_uid"] == 20
    assert "siguiente lote" in run1.summary["batch_notice"]
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(buzon, cliente, "t2", after_uid=20)
    assert run2.counts["processed"] == 10 and run2.counts["files_registered"] == 10
    assert not run2.summary["has_more"] and MailIngestionCandidate.objects.count() == 30


def test_los_correos_se_recorren_de_uno_en_uno_y_en_orden(buzon):
    """Una sola conexion, un mensaje a la vez, orden de UID; parar a tiempo no baja los correos de mas."""
    cliente = FakeIMAPClient({u: [xml(u)] for u in range(1, 41)})
    pedidos = []
    original = cliente.fetch_messages_by_uid_list
    cliente.fetch_messages_by_uid_list = lambda uids: pedidos.append(list(uids)) or original(uids)
    buscar(buzon, cliente, "t1")
    assert pedidos == [
        [u] for u in range(1, 21)
    ]  # 20 correos de 1 XML: no se pidio el 21 en adelante
    assert (
        cliente.conexiones == 2
    )  # una para buscar los UID del rango y una para recorrer los correos


def test_un_adjunto_que_no_es_xml_no_detiene_el_resto_del_correo(buzon):
    run, _ = buscar(
        buzon,
        {
            1: [
                adjunto("logo.png", b"\x89PNG", "image/png"),
                xml(1),
                adjunto("nota.txt", b"hola", "text/plain"),
                xml(2),
            ]
        },
        "t1",
    )
    assert MailIngestionCandidate.objects.count() == 2 and run.counts["xml_detected"] == 2


# ------------------------------------------------------------------ registro duradero y deduplicacion entre runs
def test_repetir_el_mismo_rango_no_duplica_ni_cambia_los_estados(buzon):
    mensajes = {1: [xml(1)], 2: [xml(2)]}
    run1, cliente = buscar(buzon, mensajes, "t1")
    run1.status = "SUCCESS"
    run1.save()
    antes = sorted(MailIngestionCandidate.objects.values_list("sha256", "status"))
    for i in (2, 3):
        run, _ = buscar(buzon, cliente, f"t{i}", rescan=True)  # sin memoria: ejerce la huella
        run.status = "SUCCESS"
        run.save()
        assert run.counts["files_registered"] == 0 and run.counts["still_pending"] == 2
    assert sorted(MailIngestionCandidate.objects.values_list("sha256", "status")) == antes
    # y el resultado de la ultima busqueda sigue mostrando los dos archivos que volvio a ver
    assert svc.list_candidates(run).count() == 2


def test_el_mismo_archivo_en_dos_correos_y_con_otro_nombre_es_un_solo_registro(buzon):
    contenido = ubl("F1", cufe("u0001"))
    run, _ = buscar(
        buzon,
        {
            1: [adjunto("original.xml", contenido)],
            2: [adjunto("reenviado_con_otro_nombre.xml", contenido)],
        },
        "t1",
    )
    assert MailIngestionCandidate.objects.count() == 1
    assert run.counts["xml_detected"] == 2 and run.counts["files_registered"] == 1
    assert (
        MailIngestionCandidate.objects.get().message_uid == 1
    )  # conserva el correo donde se vio primero


def test_la_misma_factura_con_xml_reformateado_es_duplicada_y_no_pendiente(buzon):
    original = ubl("F1", cufe("u0001"))
    reformateado = original.replace(b"><", b">\n  <")  # otro contenido (otra huella), mismo CUFE
    assert reformateado != original
    run, _ = buscar(
        buzon, {1: [adjunto("a.xml", original)], 2: [adjunto("b.xml", reformateado)]}, "t1"
    )
    estados = sorted(MailIngestionCandidate.objects.values_list("status", flat=True))
    assert estados == ["DUPLICATE", "READY"]
    assert (
        MailIngestionCandidate.objects.filter(status__in=MailIngestionCandidate.PENDIENTES).count()
        == 1
    )
    assert run.counts["duplicates"] == 1


def test_lo_ya_importado_reaparece_como_ya_importado_no_como_pendiente(buzon, api_admin):
    run1, cliente = buscar(buzon, {1: [xml(1)]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    resultado = svc.import_selected_candidates(run=run1, candidate_uuids=[cand.uuid])
    assert resultado["imported"] == 1
    cand.refresh_from_db()
    assert cand.status == "IMPORTED" and cand.factura == Factura.objects.get()
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(buzon, cliente, "t2", rescan=True)  # sin memoria: ejerce la huella
    cand.refresh_from_db()
    assert (
        cand.status == "IMPORTED" and run2.counts["already_registered"] == 1
    )  # no vuelve a ser pendiente
    assert MailIngestionCandidate.objects.count() == 1 and Factura.objects.count() == 1
    assert api_admin.get(f"{BASE}pending/").json()["results"] == []


def test_una_factura_que_ya_existia_en_facturas_no_es_pendiente(buzon):
    from apps.facturas.utils.ubl_parser import fast_get_cufe  # noqa: F401

    run1, cliente = buscar(buzon, {1: [xml(1)]}, "t1")
    svc.import_selected_candidates(
        run=run1, candidate_uuids=[MailIngestionCandidate.objects.get().uuid]
    )
    MailIngestionCandidate.objects.all().delete()  # como si el XML nunca se hubiera visto por correo
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(buzon, cliente, "t2", rescan=True)  # sin memoria: el correo se vuelve a leer
    cand = MailIngestionCandidate.objects.get()
    assert cand.status == "ALREADY_IMPORTED" and cand.factura == Factura.objects.get()
    assert run2.counts["already_imported"] == 1


# ------------------------------------------------------------------ eliminar de la bandeja (la huella se conserva)
def test_eliminar_de_la_bandeja_conserva_la_huella_y_no_reaparece(buzon, api_admin, usuario_admin):
    """Un tercero (REQUIRES_REVIEW) se retira; las busquedas futuras (otro run, otro rango) no lo vuelven pendiente."""
    ajeno = adjunto("ajeno.xml", ubl("X1", cufe("x0001"), emisor=AJENO, receptor="811000111"))
    run1, cliente = buscar(buzon, {1: [ajeno]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    assert cand.status == "REQUIRES_REVIEW"
    resp = api_admin.post(f"{BASE}candidates/{cand.uuid}/ignore/")
    assert resp.status_code == 200 and resp.json()["status"] == "IGNORED"
    cand.refresh_from_db()
    assert cand.acted_by is not None and cand.acted_at is not None and cand.sha256

    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(
        buzon, cliente, "t2", date_from="2026-02-01", date_to="2026-02-28", rescan=True
    )  # sin memoria: ejerce la huella
    assert MailIngestionCandidate.objects.count() == 1
    cand.refresh_from_db()
    assert cand.status == "IGNORED" and run2.counts["already_registered"] == 1
    assert api_admin.get(f"{BASE}pending/").json()["results"] == []
    # ni la limpieza (que vacia el XML de lo resuelto) borra la huella
    MailIngestionCandidate.objects.update(updated_at=timezone.now() - timedelta(days=30))
    from apps.facturas.tasks import limpiar_candidatos_ingesta_antiguos

    limpiar_candidatos_ingesta_antiguos(dias=7)
    run2.status = "SUCCESS"
    run2.save()
    buscar(buzon, cliente, "t3")
    assert MailIngestionCandidate.objects.get().status == "IGNORED"


def test_solo_se_retiran_los_pendientes(buzon, api_admin):
    run, _ = buscar(buzon, {1: [xml(1)]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])
    resp = api_admin.post(f"{BASE}candidates/{cand.uuid}/ignore/")
    assert resp.status_code == 409 and resp.json()["error"] == "not_eligible"
    cand.refresh_from_db()
    assert cand.status == "IMPORTED"


# ------------------------------------------------------------------ la bandeja
def test_la_bandeja_solo_muestra_pendientes_y_los_contadores_son_reales(buzon, api_admin):
    ajeno = adjunto("ajeno.xml", ubl("X1", cufe("x0001"), emisor=AJENO, receptor="811000111"))
    run, _ = buscar(buzon, {1: [xml(1)], 2: [xml(2)], 3: [xml(3)], 4: [ajeno]}, "t1")
    por_numero = {c.numero: c for c in MailIngestionCandidate.objects.all()}
    svc.import_selected_candidates(run=run, candidate_uuids=[por_numero["F1"].uuid])  # importado
    svc.ignorar_candidato(por_numero["F2"], None)  # retirado

    pend = api_admin.get(f"{BASE}pending/").json()
    assert {c["numero"] for c in pend["results"]} == {"F3", "X1"}  # ni importado ni retirado
    assert {c["status"] for c in pend["results"]} == {"READY", "REQUIRES_REVIEW"}
    resumen = api_admin.get(f"{BASE}pending/summary/").json()
    assert resumen["pendientes"] == 2 and resumen["total_registrados"] == 4
    assert resumen["por_estado"] == {"IMPORTED": 1, "IGNORED": 1, "READY": 1, "REQUIRES_REVIEW": 1}
    por_config = api_admin.get(f"{BASE}pending/?config_uuid={buzon.uuid}").json()["results"]
    assert len(por_config) == 2


def test_cada_fila_dice_si_se_puede_cargar_y_avisa_si_es_de_un_tercero(buzon, api_admin):
    ajeno = adjunto("ajeno.xml", ubl("X1", cufe("x0001"), emisor=AJENO, receptor="811000111"))
    buscar(buzon, {1: [xml(1)], 2: [ajeno]}, "t1")
    filas = {c["numero"]: c for c in api_admin.get(f"{BASE}pending/").json()["results"]}
    assert filas["F1"]["cargable"] is True and filas["F1"]["motivo_no_cargable"] is None
    assert filas["F1"]["aviso"] is None
    # Un tercero tambien se puede cargar (decide el usuario); solo se le avisa.
    assert filas["X1"]["cargable"] is True and filas["X1"]["motivo_no_cargable"] is None
    assert "Usted decide" in filas["X1"]["aviso"]
    assert filas["F1"]["message_uid"] == 1 and filas["F1"]["attachment_index"] == 0
    assert all("xml_text" not in f and "dto" not in f for f in filas.values())


def test_el_usuario_puede_cargar_un_tercero_de_la_bandeja(buzon, api_admin):
    """Un documento que no es de la empresa se carga si el usuario lo elige: queda sin naturaleza."""
    ajeno = adjunto("ajeno.xml", ubl("X1", cufe("x0001"), emisor=AJENO, receptor="811000111"))
    buscar(buzon, {1: [ajeno]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    assert cand.status == "REQUIRES_REVIEW"
    resp = api_admin.post(
        f"{BASE}pending/import-selected/", {"candidate_uuids": [str(cand.uuid)]}, format="json"
    )
    assert resp.status_code == 200, resp.json()
    assert resp.json()["imported"] == 1
    cand.refresh_from_db()
    assert cand.status == "IMPORTED" and cand.factura is not None
    assert not cand.factura.naturaleza
    assert api_admin.get(f"{BASE}pending/").json()["results"] == []


def test_validar_vuelve_a_analizar_el_xml_con_la_misma_logica(buzon, api_admin, empresa):
    """Un documento 'de tercero' pasa a READY cuando el NIT de la empresa coincide (p. ej. se corrigio la empresa)."""
    ajeno = adjunto("f.xml", ubl("F1", cufe("u0001"), emisor="900999000", receptor=NIT_CLIENTE))
    buscar(buzon, {1: [ajeno]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    assert cand.status == "REQUIRES_REVIEW" and cand.belongs_to_tenant is False
    empresa.nit = "900999000"
    empresa.save()
    resp = api_admin.post(f"{BASE}candidates/{cand.uuid}/revalidate/")
    assert (
        resp.status_code == 200
        and resp.json()["status"] == "READY"
        and resp.json()["cargable"] is True
    )
    cand.refresh_from_db()
    assert cand.belongs_to_tenant is True and cand.acted_at is not None


def test_validar_un_resuelto_o_sin_contenido_se_rechaza(buzon, api_admin):
    run, _ = buscar(buzon, {1: [xml(1)], 2: [xml(2)]}, "t1")
    a, b = MailIngestionCandidate.objects.order_by("id")
    svc.import_selected_candidates(run=run, candidate_uuids=[a.uuid])
    assert api_admin.post(f"{BASE}candidates/{a.uuid}/revalidate/").status_code == 409
    MailIngestionCandidate.objects.filter(pk=b.pk).update(xml_text="")
    resp = api_admin.post(f"{BASE}candidates/{b.uuid}/revalidate/")
    assert resp.status_code == 409 and "ya no esta guardado" in resp.json()["message"]
    assert api_admin.get(f"{BASE}candidates/{b.uuid}/xml/").status_code == 404  # contenido purgado


# ------------------------------------------------------------------ Cargar: elegibilidad, parciales, reintentos, vinculos
def test_cargar_informa_cada_documento_y_salta_lo_ya_resuelto(buzon, api_admin):
    ajeno = adjunto("ajeno.xml", ubl("X1", cufe("x0001"), emisor=AJENO, receptor="811000111"))
    run, _ = buscar(buzon, {1: [xml(1)], 2: [xml(2)], 3: [ajeno]}, "t1")
    por = {c.numero: c for c in MailIngestionCandidate.objects.all()}
    svc.ignorar_candidato(por["F2"], None)
    resp = api_admin.post(
        f"{BASE}runs/{run.uuid}/import-selected/",
        {"candidate_uuids": [str(por[n].uuid) for n in ("F1", "F2", "X1")]},
        format="json",
    )
    data = resp.json()
    assert (data["imported"], data["skipped"], data["errors"]) == (2, 1, 0)
    por_uuid = {r["candidate_uuid"]: r for r in data["results"]}
    assert (
        por_uuid[str(por["F1"].uuid)]["status"] == "IMPORTED"
        and por_uuid[str(por["F1"].uuid)]["factura_uuid"]
    )
    assert "estado IGNORED" in por_uuid[str(por["F2"].uuid)]["error"]
    assert por_uuid[str(por["X1"].uuid)]["status"] == "IMPORTED"  # tercero: lo decide el usuario
    assert Factura.objects.count() == 2


def test_un_fallo_entre_crear_la_factura_y_guardar_el_registro_se_revierte_y_se_reintenta_sin_duplicar(
    buzon,
):
    run, _ = buscar(buzon, {1: [xml(1)]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    with patch.object(
        MailIngestionCandidate, "save", side_effect=RuntimeError("se cayo la conexion")
    ):
        res = svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])
    assert res["errors"] == 1 and res["results"][0]["status"] == "FAILED"
    assert (
        Factura.objects.count() == 0
    )  # la factura se revirtio junto con el registro (misma transaccion)
    cand.refresh_from_db()
    assert cand.status == "READY" and cand.factura is None
    res = svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])  # reintento
    assert res["imported"] == 1 and Factura.objects.count() == 1


def test_dos_cargas_seguidas_del_mismo_documento_solo_crean_una_factura(buzon):
    run, _ = buscar(buzon, {1: [xml(1)]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    r1 = svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])
    r2 = svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])
    assert (r1["imported"], r2["imported"], r2["skipped"]) == (1, 0, 1)
    assert Factura.objects.count() == 1


# ------------------------------------------------------------------ compra y venta por separado, de punta a punta
def test_venta_emitida_por_la_empresa_de_busqueda_a_factura(buzon):
    run, _ = buscar(buzon, {1: [adjunto("venta.xml", ubl("V1", cufe("v0001")))]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    assert cand.status == "READY" and "VENTA" in cand.validation_message
    svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])
    assert Factura.objects.get().naturaleza == Factura.Naturaleza.VENTA


def test_compra_recibida_por_la_empresa_de_busqueda_a_factura(buzon):
    compra = adjunto(
        "compra.xml", ubl("C1", cufe("c0001"), emisor=NIT_CLIENTE, receptor="900123456")
    )
    run, _ = buscar(buzon, {1: [compra]}, "t1")
    cand = MailIngestionCandidate.objects.get()
    assert cand.status == "READY" and "COMPRA" in cand.validation_message
    svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])
    cand.refresh_from_db()
    assert Factura.objects.get().naturaleza == Factura.Naturaleza.COMPRA
    assert cand.status == "IMPORTED" and cand.factura.naturaleza == Factura.Naturaleza.COMPRA


def test_un_documento_de_un_tercero_se_carga_solo_si_el_usuario_lo_elige(buzon):
    run, _ = buscar(
        buzon,
        {1: [adjunto("t.xml", ubl("T1", cufe("t0001"), emisor=AJENO, receptor="811000111"))]},
        "t1",
    )
    cand = MailIngestionCandidate.objects.get()
    assert cand.status == "REQUIRES_REVIEW" and cand.belongs_to_tenant is False
    # Buscar no lo carga (queda en la bandeja); elegirlo si.
    assert not Factura.objects.exists()
    assert svc.import_selected_candidates(run=run, candidate_uuids=[cand.uuid])["imported"] == 1
    assert Factura.objects.get().naturaleza in (None, "")


# ------------------------------------------------------------------ exclusion por buzon
def test_un_buzon_admite_un_solo_run_activo(buzon):
    r1 = svc.enqueue_mail_search(config_uuid=buzon.uuid, **FECHAS)
    with pytest.raises(svc.IngestaEnCursoError) as exc:
        svc.enqueue_mail_search(config_uuid=buzon.uuid, **FECHAS)
    assert exc.value.run == r1
    assert MailIngestionRun.objects.filter(mailbox_config=buzon).count() == 1


@pytest.mark.parametrize("estado", ["PENDING", "RUNNING", "SEARCHING", "CANCEL_REQUESTED"])
def test_cualquier_estado_activo_bloquea_otro_encolado(buzon, estado):
    MailIngestionRun.objects.create(task_id="x", mailbox_config=buzon, status=estado)
    with pytest.raises(svc.IngestaEnCursoError):
        svc.enqueue_mail_search(config_uuid=buzon.uuid, **FECHAS)


@pytest.mark.parametrize(
    "estado", ["SUCCESS", "PARTIAL_SUCCESS", "FAILED", "CANCELED", "READY_FOR_REVIEW"]
)
def test_un_run_terminado_no_bloquea(buzon, estado):
    MailIngestionRun.objects.create(task_id="x", mailbox_config=buzon, status=estado)
    assert svc.enqueue_mail_search(config_uuid=buzon.uuid, **FECHAS).status == "PENDING"


def test_un_run_muerto_se_libera_para_no_bloquear_el_buzon_para_siempre(buzon, settings):
    settings.MAILDIGESTER_RUN_STALE_MINUTES = 30
    viejo = MailIngestionRun.objects.create(task_id="viejo", mailbox_config=buzon, status="RUNNING")
    MailIngestionRun.objects.filter(pk=viejo.pk).update(
        started_at=timezone.now() - timedelta(minutes=45)
    )
    nuevo = svc.enqueue_mail_search(config_uuid=buzon.uuid, **FECHAS)
    viejo.refresh_from_db()
    assert viejo.status == "FAILED" and "no respondio" in viejo.summary["error"]
    assert nuevo.status == "PENDING"


def test_el_bloqueo_es_por_buzon_no_global(buzon):
    otro = MailInboxConfigService.crear(
        {"nombre": "Otro", "imap_host": "imap.otro", "imap_username": "u2", "imap_password": "x"}
    )
    svc.enqueue_mail_search(config_uuid=buzon.uuid, **FECHAS)
    assert svc.enqueue_mail_search(config_uuid=otro.uuid, **FECHAS).mailbox_config == otro


# ------------------------------------------------------------------ importacion directa apagada, buzon de solo lectura
def test_procesar_bandeja_completa_esta_apagado_por_defecto(buzon, api_admin):
    resp = api_admin.post(f"{BASE}run/", {"config_uuid": str(buzon.uuid)}, format="json")
    assert resp.status_code == 403 and resp.json()["error"] == "direct_import_disabled"
    assert not MailIngestionRun.objects.exists() and not Factura.objects.exists()


def test_un_buzon_nuevo_no_marca_ni_mueve_correos_por_defecto(buzon):
    assert buzon.imap_mark_as_seen is False and not buzon.imap_move_processed_to


def test_la_busqueda_nunca_marca_como_leidos_ni_mueve_correos(buzon):
    buzon.imap_mark_as_seen = True
    buzon.imap_move_processed_to = "Procesados"
    buzon.save()
    _, cliente = buscar(buzon, {1: [xml(1)]}, "t1")
    assert cliente.finalizados == []


# ------------------------------------------------------------------ rango de fechas y datos del correo
def test_el_rango_de_fechas_imap_es_inclusivo_en_la_fecha_final():
    assert RealIMAPClient._fecha_imap("2026-01-01") == "01-Jan-2026"
    assert (
        RealIMAPClient._fecha_imap("2026-01-31", sumar_dias=1) == "01-Feb-2026"
    )  # BEFORE exclusivo = dia final incluido
    assert RealIMAPClient._fecha_imap("2026-12-31", sumar_dias=1) == "01-Jan-2027"


@pytest.mark.parametrize(
    "datos, ok",
    [
        ({"date_from": "2026-01-10", "date_to": "2026-01-10"}, True),  # mismo dia
        ({"date_from": "2026-01-01", "date_to": "2026-01-31"}, True),
        (
            {"date_from": "2026-02-01", "date_to": "2026-01-31"},
            False,
        ),  # inicial posterior a la final
        ({"date_from": "ayer", "date_to": "2026-01-31"}, False),
    ],
)
def test_validacion_del_rango_en_la_api(api_admin, buzon, datos, ok):
    with patch("services.maildigester.tasks.search_billing_mail_candidates.apply_async"):
        resp = api_admin.post(
            f"{BASE}search/", {"config_uuid": str(buzon.uuid), **datos}, format="json"
        )
    assert (resp.status_code == 202) is ok, resp.content


def test_se_guarda_el_message_id_real_y_la_posicion_del_adjunto():
    msg = email.message.EmailMessage()
    msg["Message-ID"] = "<abc123@proveedor.example>"
    cliente = FakeIMAPClient({7: [adjunto("logo.png", b"x", "image/png"), xml(1), xml(2)]})
    mensaje = {**cliente._msg(7), "_email_message": msg}
    config = {"max_attachment_mb": 50}
    items = pipeline._collect_from_messages(cliente, config, [mensaje], None)
    assert [i["metadata"]["message_id"] for i in items] == ["<abc123@proveedor.example>"] * 2
    assert [i["metadata"]["attachment_index"] for i in items] == [1, 2]  # el PNG fue el 0


def test_el_candidato_conserva_el_correo_de_origen_y_el_tamano(buzon):
    buscar(buzon, {5: [xml(1)]}, "t1")
    c = MailIngestionCandidate.objects.get()
    assert (c.message_uid, c.attachment_index, c.last_seen_run_id) == (5, 0, c.run_id)
    assert c.size_bytes == len(c.xml_text.encode("utf-8")) and c.asunto == "Factura 5"
    assert c.received_at is not None and len(c.sha256) == 64


# ------------------------------------------------------------------ migracion de datos (0003)
@pytest.mark.django_db(transaction=True)
def test_la_migracion_consolida_los_candidatos_repetidos_y_rellena_el_seguimiento():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    ejecutor = MigrationExecutor(connection)
    ejecutor.migrate([("facturas", "0002_ingesta_correo")])
    antiguas = ejecutor.loader.project_state([("facturas", "0002_ingesta_correo")]).apps
    Run = antiguas.get_model("facturas", "MailIngestionRun")
    Cand = antiguas.get_model("facturas", "MailIngestionCandidate")
    r1 = Run.objects.create(task_id="m1")
    r2 = Run.objects.create(task_id="m2")
    # El mismo archivo (sha "dup") en dos runs: uno pendiente y otro ya importado; mas otro distinto.
    Cand.objects.create(run=r1, sha256="dup", status="READY", xml_text="<a/>")
    Cand.objects.create(run=r2, sha256="dup", status="IMPORTED", xml_text="<a/>")
    Cand.objects.create(run=r2, sha256="otro", status="READY", xml_text="<bb/>")
    try:
        ejecutor = MigrationExecutor(connection)
        ejecutor.migrate([("facturas", "0003_ingesta_registro_duradero")])
        nuevas = ejecutor.loader.project_state(
            [("facturas", "0003_ingesta_registro_duradero")]
        ).apps
        Cand = nuevas.get_model("facturas", "MailIngestionCandidate")
        assert Cand.objects.count() == 2
        dup = Cand.objects.get(sha256="dup")
        assert dup.status == "IMPORTED"  # se conserva el resuelto, no el pendiente
        assert dup.last_seen_run_id == dup.run_id and dup.size_bytes == len("<a/>")
        assert Cand.objects.get(sha256="otro").last_seen_run_id is not None
    finally:
        ejecutor = MigrationExecutor(connection)
        ejecutor.migrate(ejecutor.loader.graph.leaf_nodes())
