"""
Mail Digester F1: inventario por archivo, exportacion a disco sin duplicar, memoria de escaneo, filtro por remitente
(p. ej. Siigo) y separacion entre buzones. Buzon IMAP falso (ver tests/mail_fakes.py).
"""

from pathlib import Path

import pytest
from django.conf import settings as dj_settings

from apps.empresa.services.business_service import MailInboxConfigService
from apps.facturas.models import (
    MailAttachmentRecord,
    MailIngestionCandidate,
    MailIngestionRun,
    MailMessageScan,
)
from apps.facturas.tests.test_mail_ingestion_bandeja import buscar, buzon, xml  # noqa: F401
from services.maildigester import almacen
from services.maildigester.archives import expand_archive
from tests.mail_fakes import FakeIMAPClient, adjunto, attached_document, cufe, ubl, zip_bytes

pytestmark = pytest.mark.django_db

BASE = "/api/v1/facturas/ingesta-correo/"
R = MailAttachmentRecord.Outcome


def _salidas(buzon_):
    return dict(
        MailAttachmentRecord.objects.filter(mailbox_config=buzon_)
        .values_list("filename", "outcome")
        .order_by("id")
    )


def _segundo_buzon():
    return MailInboxConfigService.crear(
        {
            "nombre": "Otro buzon",
            "imap_host": "imap.otro.test",
            "imap_username": "otro",
            "imap_password": "y",
        }
    )


# ------------------------------------------------------------------ cada archivo deja su registro
def test_cada_archivo_del_correo_queda_registrado_con_su_resultado(buzon):  # noqa: F811
    zip_mixto = zip_bytes(
        {
            "FST1.xml": attached_document(ubl("FST1", cufe("a1"))),
            "FST1.pdf": b"%PDF-1.4 representacion grafica",
            "interno.zip": zip_bytes({"x.xml": b"<a/>"}),
            "../fuera.xml": b"<a/>",  # ruta insegura: se omite, pero queda registrado
        }
    )
    run, _ = buscar(
        buzon,
        {
            1: [
                adjunto("logo.png", b"\x89PNG", "image/png"),
                adjunto("factura.xml", ubl("F2", cufe("b2"))),
                adjunto("soporte.pdf", b"%PDF-1.7 soporte", "application/pdf"),
                adjunto("acuse.xml", b"<ApplicationResponse xmlns='urn:x'/>"),
                adjunto("paquete.zip", zip_mixto, "application/zip"),
                adjunto("roto.zip", b"PK\x03\x04 esto no es un zip", "application/zip"),
                adjunto("datos.rar", b"Rar!\x1a\x07\x00 contenido", "application/x-rar-compressed"),
            ]
        },
        "t1",
    )
    por_nombre = _salidas(buzon)
    assert por_nombre["logo.png"] == R.IRRELEVANTE
    assert por_nombre["factura.xml"] == R.UBL
    assert por_nombre["soporte.pdf"] == R.PDF_ILEGIBLE
    assert por_nombre["acuse.xml"] == R.XML_NO_FACTURA
    assert por_nombre["paquete.zip"] == R.ARCHIVO_EXPANDIDO
    assert por_nombre["FST1.xml"] == R.UBL and por_nombre["FST1.pdf"] == R.PDF_ILEGIBLE
    assert por_nombre["interno.zip"] == R.ARCHIVO_EXPANDIDO  # F2: los ZIP anidados se abren
    assert por_nombre["x.xml"] == R.XML_NO_FACTURA
    assert por_nombre["roto.zip"] == R.ARCHIVO_CORRUPTO
    assert por_nombre["datos.rar"] == R.FORMATO_NO_SOPORTADO
    omitido = MailAttachmentRecord.objects.get(outcome=R.MIEMBRO_OMITIDO)
    assert "path traversal" in omitido.reason
    # Nada se pierde: el resumen del run coincide con las filas del inventario.
    resumen = run.summary["attachments"]
    assert resumen["seen"] == MailAttachmentRecord.objects.count() == run.counts["attachments_seen"]
    assert sum(resumen["por_resultado"].values()) == resumen["seen"]


def test_el_motivo_de_un_xml_sin_factura_dice_que_contiene(buzon):  # noqa: F811
    acuse = (
        b"<AttachedDocument xmlns='urn:oasis:names:specification:ubl:schema:xsd:AttachedDocument-2'>"
        b"<ApplicationResponse/></AttachedDocument>"
    )
    buscar(buzon, {1: [adjunto("ad.xml", acuse)]}, "t1")
    rec = MailAttachmentRecord.objects.get()
    assert rec.outcome == R.XML_NO_FACTURA
    assert "ApplicationResponse" in rec.reason


def test_un_adjunto_demasiado_grande_queda_registrado(buzon):  # noqa: F811
    buzon.imap_max_attachment_mb = 1
    buzon.save()
    grande = adjunto("enorme.pdf", b"%PDF-" + b"0" * (1024 * 1024 + 10), "application/pdf")
    buscar(buzon, {1: [grande, xml(1)]}, "t1")
    assert _salidas(buzon) == {"enorme.pdf": R.DEMASIADO_GRANDE, "f1.xml": R.UBL}


def test_un_correo_sin_adjuntos_se_cuenta_sin_crear_filas(buzon):  # noqa: F811
    run, _ = buscar(buzon, {1: [], 2: [xml(2)]}, "t1")
    assert run.counts["messages_without_attachments"] == 1
    assert MailAttachmentRecord.objects.count() == 1
    assert (
        MailMessageScan.objects.filter(complete=True).count() == 2
    )  # ambos correos quedan en la memoria


def test_las_partes_que_el_cliente_no_entrego_quedan_registradas(buzon):  # noqa: F811
    cliente = FakeIMAPClient(
        {1: [xml(1)]},
        partes_omitidas={
            1: [{"filename": "", "content_type": "application/xml", "size_bytes": 80,
                 "reason": "parte adjunta sin nombre de archivo"}]
        },
    )  # fmt: skip
    buscar(buzon, cliente, "t1")
    parte = MailAttachmentRecord.objects.get(outcome=R.PARTE_OMITIDA)
    assert parte.attachment_index < -1 and "sin nombre" in parte.reason


def test_un_fallo_en_un_correo_se_registra_y_no_detiene_a_los_demas(buzon):  # noqa: F811
    class Roto(FakeIMAPClient):
        def get_attachments(self, message):
            if message["uid"] == 2:
                raise RuntimeError("mime corrupto")
            return super().get_attachments(message)

    run, _ = buscar(buzon, Roto({1: [xml(1)], 2: [xml(2)], 3: [xml(3)]}), "t1")
    assert MailIngestionCandidate.objects.count() == 2
    error = MailAttachmentRecord.objects.get(outcome=R.ERROR)
    assert error.message_uid == 2 and "mime corrupto" in error.reason
    assert not MailMessageScan.objects.get(message_uid=2).complete  # se reintentara
    assert MailMessageScan.objects.get(message_uid=1).complete


def test_un_adjunto_que_falla_no_aborta_los_otros_del_mismo_correo(buzon, monkeypatch):  # noqa: F811
    from services.maildigester import pipeline

    original = pipeline._procesar_hoja

    def falla_en_el_pdf(file, **kw):
        if file.get("filename") == "malo.pdf":
            raise ValueError("boom")
        return original(file, **kw)

    monkeypatch.setattr(pipeline, "_procesar_hoja", falla_en_el_pdf)
    buscar(buzon, {1: [adjunto("malo.pdf", b"%PDF-1", "application/pdf"), xml(1)]}, "t1")
    assert _salidas(buzon) == {"malo.pdf": R.ERROR, "f1.xml": R.UBL}
    assert MailIngestionCandidate.objects.count() == 1


def test_el_archivo_queda_vinculado_al_candidato_que_produjo(buzon):  # noqa: F811
    buscar(buzon, {1: [xml(1)]}, "t1")
    rec = MailAttachmentRecord.objects.get()
    assert rec.candidate == MailIngestionCandidate.objects.get()


# ------------------------------------------------------------------ exportacion a disco
def test_los_originales_se_exportan_a_disco_dentro_de_la_carpeta_de_su_buzon(buzon):  # noqa: F811
    buscar(buzon, {1: [xml(1), adjunto("soporte.pdf", b"%PDF-1 hola", "application/pdf")]}, "t1")
    for rec in MailAttachmentRecord.objects.all():
        destino = Path(dj_settings.PRIVATE_MEDIA_ROOT) / rec.stored_path
        assert destino.is_file()
        assert rec.stored_path.startswith(f"maildigester/{buzon.uuid}/")
        assert almacen.leer_original(rec.stored_path)
    assert MailAttachmentRecord.objects.get(filename="soporte.pdf").stored_path.endswith(".pdf")


def test_el_mismo_contenido_se_guarda_una_sola_vez_pero_conserva_sus_registros(buzon):  # noqa: F811
    mismo = ubl("F9", cufe("z9"))
    buscar(buzon, {1: [adjunto("a.xml", mismo)], 2: [adjunto("copia.xml", mismo)]}, "t1")
    registros = list(MailAttachmentRecord.objects.order_by("message_uid"))
    assert len(registros) == 2 and registros[0].stored_path == registros[1].stored_path
    carpeta = Path(dj_settings.PRIVATE_MEDIA_ROOT) / "maildigester" / str(buzon.uuid)
    assert len([p for p in carpeta.rglob("*") if p.is_file()]) == 1


def test_dos_buzones_no_comparten_carpeta_ni_registros(buzon):  # noqa: F811
    otro = _segundo_buzon()
    mismo = adjunto("a.xml", ubl("F8", cufe("y8")))
    buscar(buzon, {1: [mismo]}, "t1")
    buscar(otro, {1: [mismo]}, "t2")
    a = MailAttachmentRecord.objects.get(mailbox_config=buzon)
    b = MailAttachmentRecord.objects.get(mailbox_config=otro)
    assert a.stored_path != b.stored_path
    assert str(buzon.uuid) in a.stored_path and str(otro.uuid) in b.stored_path
    # El mismo uid de correo en dos cuentas distintas son dos correos distintos.
    assert MailMessageScan.objects.filter(message_uid=1).count() == 2


def test_almacen_valida_huella_extension_y_rutas():
    with pytest.raises(ValueError):
        almacen.ruta_relativa("b", "no-es-una-huella", "x.xml")
    sha = "a" * 64
    assert almacen.ruta_relativa("b", sha, "../../etc/passwd").endswith(f"{sha}.bin")
    assert almacen.ruta_relativa("b", sha, "FACTURA.XML").endswith(f"{sha}.xml")
    with pytest.raises(ValueError):
        almacen.leer_original("../../../etc/passwd")


def test_expandir_un_comprimido_informa_los_miembros_omitidos():
    omitidos = []
    miembros = expand_archive(
        {
            "filename": "z.zip",
            "guessed_type": "zip",
            "size_bytes": 0,
            "content": zip_bytes({"ok.xml": b"<a/>", "../mal.xml": b"<a/>", "carpeta/": b""}),
        },
        omitidos,
    )
    assert [m["filename"] for m in miembros] == ["ok.xml"]
    assert omitidos == [("../mal.xml", "ruta insegura (path traversal)")]


# ------------------------------------------------------------------ memoria de escaneo
def test_un_correo_ya_escaneado_completo_no_se_vuelve_a_descargar(buzon):  # noqa: F811
    cliente = FakeIMAPClient({u: [xml(u)] for u in range(1, 4)})
    run1, _ = buscar(buzon, cliente, "t1")
    assert cliente.descargados == [1, 2, 3]
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(buzon, cliente, "t2")
    assert cliente.descargados == [1, 2, 3]  # no se pidio ninguno otra vez
    assert run2.counts["skipped_already_scanned"] == 3 and run2.counts["processed"] == 0
    assert MailIngestionCandidate.objects.count() == 3 and MailAttachmentRecord.objects.count() == 3


def test_rescan_ignora_la_memoria_sin_duplicar_nada(buzon):  # noqa: F811
    cliente = FakeIMAPClient({1: [xml(1)]})
    run1, _ = buscar(buzon, cliente, "t1")
    run1.status = "SUCCESS"
    run1.save()
    run2, _ = buscar(buzon, cliente, "t2", rescan=True)
    assert cliente.descargados == [1, 1]
    assert run2.counts["skipped_already_scanned"] == 0
    # La fila del archivo se actualiza (times_seen), no se duplica; la huella evita otro candidato.
    assert MailAttachmentRecord.objects.count() == 1 == MailIngestionCandidate.objects.count()
    assert MailAttachmentRecord.objects.get().times_seen == 2
    assert MailMessageScan.objects.get().times_scanned == 2


def test_un_correo_cortado_por_el_tope_del_lote_no_queda_como_completo(buzon):  # noqa: F811
    cliente = FakeIMAPClient({1: [xml(i) for i in range(21)]})  # 21 XML: el lote registra 20
    buscar(buzon, cliente, "t1")
    assert MailMessageScan.objects.get(message_uid=1).complete is False


def test_si_cambia_la_version_del_motor_se_vuelve_a_escanear(buzon, monkeypatch):  # noqa: F811
    cliente = FakeIMAPClient({1: [xml(1)]})
    run1, _ = buscar(buzon, cliente, "t1")
    run1.status = "SUCCESS"
    run1.save()
    from apps.facturas.services import mail_inventory_service as inv

    monkeypatch.setattr(inv, "VERSION_ESCANEO", inv.VERSION_ESCANEO + 1)
    buscar(buzon, cliente, "t2")
    assert cliente.descargados == [1, 1]


def test_la_memoria_es_por_buzon(buzon):  # noqa: F811
    otro = _segundo_buzon()
    c1 = FakeIMAPClient({1: [xml(1)]})
    r1, _ = buscar(buzon, c1, "t1")
    r1.status = "SUCCESS"
    r1.save()
    c2 = FakeIMAPClient({1: [adjunto("otra.xml", ubl("Z1", cufe("w1")))]})
    buscar(otro, c2, "t2")
    assert c2.descargados == [1]  # que el uid 1 ya estuviera escaneado en OTRA cuenta no lo salta
    assert MailMessageScan.objects.count() == 2


# ------------------------------------------------------------------ filtro por remitente (Siigo)
def test_el_filtro_de_remitente_solo_baja_los_correos_que_lo_mencionan(buzon):  # noqa: F811
    cliente = FakeIMAPClient(
        {1: [xml(1)], 2: [xml(2)], 3: [xml(3)]},
        remitentes={1: "factura@transaccionesco.siigo.net", 3: "Siigo SAS <x@y.co>"},
    )
    run, _ = buscar(buzon, cliente, "t1", sender_filter="siigo")
    assert cliente.filtros_pedidos == ["siigo"]
    assert cliente.descargados == [1, 3]
    assert run.summary["sender_filter"] == "siigo"
    assert MailIngestionCandidate.objects.count() == 2


def test_el_filtro_por_defecto_sale_de_la_configuracion(buzon, settings):  # noqa: F811
    settings.MAILDIGESTER_SENDER_FILTER = "siigo"
    cliente = FakeIMAPClient({1: [xml(1)], 2: [xml(2)]}, remitentes={2: "info@siigo.com"})
    buscar(buzon, cliente, "t1")
    assert cliente.descargados == [2]


def test_el_filtro_de_remitente_rechaza_texto_peligroso():
    from services.maildigester.inbox_client import RealIMAPClient

    assert RealIMAPClient._criterio_remitente("siigo")[:3] == ["OR", "FROM", '"siigo"']
    for malo in ('x" UNDELETED', "a\r\nb", "", "x" * 101):
        with pytest.raises(ValueError):
            RealIMAPClient._criterio_remitente(malo)


# ------------------------------------------------------------------ API
def test_la_api_lista_el_inventario_filtrado_por_buzon(api_admin, buzon):  # noqa: F811
    otro = _segundo_buzon()
    buscar(buzon, {1: [xml(1), adjunto("a.png", b"\x89PNG", "image/png")]}, "t1")
    buscar(otro, {1: [adjunto("z.xml", ubl("Z2", cufe("v2")))]}, "t2")

    r = api_admin.get(f"{BASE}attachments/?config_uuid={buzon.uuid}")
    assert r.status_code == 200
    filas = r.json()["results"] if "results" in r.json() else r.json()
    assert {f["filename"] for f in filas} == {"f1.xml", "a.png"}
    assert all(f["buzon_uuid"] == str(buzon.uuid) and "stored_path" not in f for f in filas)
    assert all(f["exportado"] for f in filas if f["outcome"] == "UBL")

    r = api_admin.get(f"{BASE}attachments/?config_uuid={otro.uuid}&outcome=UBL")
    filas = r.json()["results"] if "results" in r.json() else r.json()
    assert [f["filename"] for f in filas] == ["z.xml"]


def test_la_api_de_memoria_resume_el_historial_de_un_buzon(api_admin, buzon):  # noqa: F811
    buscar(buzon, {1: [xml(1)], 2: []}, "t1")
    r = api_admin.get(f"{BASE}memoria/?config_uuid={buzon.uuid}")
    assert r.status_code == 200
    data = r.json()
    assert data["buzon"]["uuid"] == str(buzon.uuid)
    assert data["correos"]["total"] == 2 and data["correos"]["completos"] == 2
    assert data["archivos"]["por_resultado"] == {"UBL": 1}
    assert data["archivos"]["exportados"] == 1 and len(data["ultimas_ejecuciones"]) == 1
    assert api_admin.get(f"{BASE}memoria/").status_code == 404
    assert api_admin.get(f"{BASE}memoria/?config_uuid=no-es-uuid").status_code == 404


def test_visor_no_ve_el_inventario_ni_la_memoria(api_visor, buzon):  # noqa: F811
    assert api_visor.get(f"{BASE}attachments/").status_code == 403
    assert api_visor.get(f"{BASE}memoria/?config_uuid={buzon.uuid}").status_code == 403


def test_la_api_de_busqueda_acepta_el_filtro_y_lo_valida(
    api_admin,
    buzon,  # noqa: F811
    django_capture_on_commit_callbacks,
):
    from unittest.mock import patch

    cuerpo = {"config_uuid": str(buzon.uuid), "date_from": "2026-01-01", "date_to": "2026-01-31"}
    malo = api_admin.post(
        f"{BASE}search/", {**cuerpo, "sender_filter": 'x" UNDELETED'}, format="json"
    )
    assert malo.status_code in (400, 422)
    with (
        patch("services.maildigester.tasks.search_billing_mail_candidates.apply_async") as enc,
        django_capture_on_commit_callbacks(execute=True),
    ):
        ok = api_admin.post(f"{BASE}search/", {**cuerpo, "sender_filter": "siigo"}, format="json")
    assert ok.status_code == 202
    criterios = enc.call_args.kwargs["kwargs"]
    assert criterios["sender_filter"] == "siigo" and "rescan" not in criterios


# ------------------------------------------------------------------ notas debito
def _nota_debito(numero, tag):
    return (
        ubl(numero, cufe(tag))
        .replace(b"<Invoice ", b"<DebitNote ")
        .replace(b"</Invoice>", b"</DebitNote>")
        .replace(b"xsd:Invoice-2", b"xsd:DebitNote-2")
    )


def test_una_nota_debito_se_detecta_suelta_y_dentro_de_un_attached_document(buzon):  # noqa: F811
    from services.maildigester.detectors import is_ubl_invoice, tipo_documento_ubl

    nd = _nota_debito("ND1", "d1")
    assert is_ubl_invoice(nd.decode()) and tipo_documento_ubl(nd.decode()) == "debitnote"
    buscar(
        buzon,
        {
            1: [
                adjunto("nd.xml", nd),
                adjunto("ad.xml", attached_document(_nota_debito("ND2", "d2"))),
            ]
        },
        "t1",
    )
    assert _salidas(buzon) == {"nd.xml": R.UBL, "ad.xml": R.UBL}  # detectadas: ya no se descartan
    # LIMITE CONOCIDO: el parser de fondo (document_parser/xml_parser) aun solo entiende Invoice y CreditNote, asi que
    # la nota debito queda visible en la bandeja como FAILED en vez de perderse. Cuando el parser la soporte, este
    # assert pasa a ser READY (pendiente: soporte de DebitNote en document_parser, validators y la persistencia).
    assert set(MailIngestionCandidate.objects.values_list("status", flat=True)) == {"FAILED"}


# ------------------------------------------------------------------ etapa 4: reproceso desde disco
def _reprocesar(buzon_, task_id):
    from services.maildigester.tasks import reprocess_exported_files

    MailIngestionRun.objects.get_or_create(task_id=task_id, defaults={"mailbox_config": buzon_})
    reprocess_exported_files.apply(kwargs={"config_uuid": str(buzon_.uuid)}, task_id=task_id).get()
    return MailIngestionRun.objects.get(task_id=task_id)


def test_reprocesar_desde_disco_recupera_lo_que_falta_sin_tocar_el_correo(buzon):  # noqa: F811
    buscar(buzon, {1: [xml(1)], 2: [xml(2)]}, "t1")
    MailIngestionCandidate.objects.filter(message_uid=2).delete()  # simula un candidato perdido
    run = _reprocesar(buzon, "r1")
    assert MailIngestionCandidate.objects.count() == 2
    assert run.counts["new_candidates"] == 1 and run.counts["already_registered"] == 1
    assert MailAttachmentRecord.objects.get(message_uid=2).candidate is not None


def test_reprocesar_dos_veces_no_duplica(buzon):  # noqa: F811
    buscar(buzon, {1: [xml(1)]}, "t1")
    _reprocesar(buzon, "r1")
    run = _reprocesar(buzon, "r2")
    assert MailIngestionCandidate.objects.count() == 1
    assert run.counts["new_candidates"] == 0 and run.counts["errors"] == 0


def test_reprocesar_revalida_los_fallidos_y_cuenta_los_originales_faltantes(buzon):  # noqa: F811
    buscar(buzon, {1: [xml(1)], 2: [xml(2)]}, "t1")
    cand = MailIngestionCandidate.objects.get(message_uid=1)
    cand.status = MailIngestionCandidate.Status.FAILED
    cand.save()
    rec2 = MailAttachmentRecord.objects.get(message_uid=2)
    (Path(dj_settings.PRIVATE_MEDIA_ROOT) / rec2.stored_path).unlink()
    run = _reprocesar(buzon, "r1")
    cand.refresh_from_db()
    assert cand.status != MailIngestionCandidate.Status.FAILED
    assert run.counts["revalidated"] == 1 and run.counts["missing_files"] == 1


def test_reprocesar_solo_mira_el_inventario_de_su_buzon(buzon):  # noqa: F811
    otro = _segundo_buzon()
    buscar(otro, {1: [xml(5)]}, "t1")
    MailIngestionCandidate.objects.all().delete()
    run = _reprocesar(buzon, "r1")
    assert run.counts["processed"] == 0 and MailIngestionCandidate.objects.count() == 0


def test_la_api_reprocesar_valida_buzon_y_permisos(api_admin, api_visor, buzon):  # noqa: F811
    from unittest.mock import patch

    assert (
        api_visor.post(
            f"{BASE}reprocesar/", {"config_uuid": str(buzon.uuid)}, format="json"
        ).status_code
        == 403
    )
    with patch("services.maildigester.tasks.reprocess_exported_files.apply_async"):
        ok = api_admin.post(f"{BASE}reprocesar/", {"config_uuid": str(buzon.uuid)}, format="json")
    assert ok.status_code == 202
    sin = api_admin.post(
        f"{BASE}reprocesar/", {"config_uuid": "00000000-0000-0000-0000-000000000000"}, format="json"
    )
    assert sin.status_code == 404


# ------------------------------------------------------------------ F2: ZIP anidados
def test_una_factura_dentro_de_zip_dentro_de_zip_se_extrae_con_su_ruta(buzon):  # noqa: F811
    interno = zip_bytes({"FSTN.xml": attached_document(ubl("FSTN", cufe("n1")))})
    externo = zip_bytes({"carpeta/interno.zip": interno})
    buscar(buzon, {1: [adjunto("todo.zip", externo, "application/zip")]}, "t1")
    rec = MailAttachmentRecord.objects.get(outcome=R.UBL)
    assert rec.member_path == "carpeta/interno.zip/FSTN.xml"
    assert rec.candidate is not None and MailIngestionCandidate.objects.count() == 1
    assert not MailAttachmentRecord.objects.filter(outcome=R.ARCHIVO_ANIDADO).exists()


def test_un_zip_mas_alla_del_tope_de_profundidad_queda_registrado_sin_abrirse(buzon):  # noqa: F811
    contenido = zip_bytes({"FSTP.xml": ubl("FSTP", cufe("p1"))})
    for n in range(3):  # envolver 3 veces: adjunto + 3 niveles supera el tope
        contenido = zip_bytes({f"nivel{n}.zip": contenido})
    buscar(buzon, {1: [adjunto("profundo.zip", contenido, "application/zip")]}, "t1")
    assert MailAttachmentRecord.objects.filter(outcome=R.ARCHIVO_ANIDADO).count() == 1
    assert not MailAttachmentRecord.objects.filter(outcome=R.UBL).exists()


# ------------------------------------------------------------------ F3: clasificacion de PDF
CUFE_96 = "ab12" * 24


def pdf_con_texto(*lineas: str) -> bytes:
    """PDF minimo de una pagina con las lineas de texto dadas (suficiente para que pdfminer lo lea)."""
    flujo = (
        "BT /F1 12 Tf 50 750 Td 14 TL " + " ".join(f"({linea}) Tj T*" for linea in lineas) + " ET"
    )
    objetos = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(flujo)} >>\nstream\n{flujo}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    cuerpo, offsets = "%PDF-1.4\n", []
    for n, obj in enumerate(objetos, start=1):
        offsets.append(len(cuerpo))
        cuerpo += f"{n} 0 obj\n{obj}\nendobj\n"
    xref = len(cuerpo)
    cuerpo += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n"
    cuerpo += "".join(f"{o:010d} 00000 n \n" for o in offsets)
    cuerpo += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    return cuerpo.encode("latin-1")


def test_el_clasificador_distingue_factura_nota_soporte_e_ilegible():
    from services.maildigester.clasificador_pdf import clasificar_texto

    f = clasificar_texto(f"SINTEL\nFactura Electronica de Venta No. FST391\nCUFE: {CUFE_96}")
    assert (f["tipo"], f["numero"], f["cufe"]) == ("FACTURA", "FST391", CUFE_96)
    # El CUFE partido en dos lineas por el PDF se reconstruye.
    partido = f"{CUFE_96[:40]}\n{CUFE_96[40:]}"
    assert clasificar_texto(f"Factura de venta No: FST1\nCUFE {partido}")["cufe"] == CUFE_96
    # Una nota credito cita la factura que corrige: gana la nota.
    nc = clasificar_texto(
        "Nota Credito Electronica No. NC139 corrige la Factura Electronica de Venta FST379"
    )
    assert (nc["tipo"], nc["numero"]) == ("NOTA_CREDITO", "NC139")
    assert (
        clasificar_texto("Nota Debito Electronica No. ND5 por intereses")["tipo"] == "NOTA_DEBITO"
    )
    assert (
        clasificar_texto("Comprobante de egreso y soporte de pago de nomina de octubre")["tipo"]
        == "OTRO"
    )
    assert (
        clasificar_texto("")["tipo"] == "ILEGIBLE"
        and clasificar_texto("   x ")["tipo"] == "ILEGIBLE"
    )


def test_el_clasificador_lee_un_pdf_real_y_no_se_cae_con_basura():
    from services.maildigester.clasificador_pdf import clasificar_pdf

    clase = clasificar_pdf(
        pdf_con_texto("Factura Electronica de Venta No. FST391", f"CUFE: {CUFE_96}")
    )
    assert (clase["tipo"], clase["numero"], clase["cufe"]) == ("FACTURA", "FST391", CUFE_96)
    assert clasificar_pdf(b"%PDF-1.4 esto no es un pdf")["tipo"] == "ILEGIBLE"
    assert clasificar_pdf(b"")["tipo"] == "ILEGIBLE"


def test_los_pdf_se_registran_clasificados_sin_crear_facturas(buzon):  # noqa: F811
    buscar(
        buzon,
        {
            1: [
                adjunto(
                    "FST391.pdf",
                    pdf_con_texto("Factura Electronica de Venta No. FST391", f"CUFE: {CUFE_96}"),
                    "application/pdf",
                ),
                adjunto(
                    "pago.pdf",
                    pdf_con_texto("Comprobante de pago bancario transferencia"),
                    "application/pdf",
                ),
                adjunto("escaneo.pdf", b"%PDF-1.4 imagen sin texto", "application/pdf"),
            ]
        },
        "t1",
    )
    por = {r.filename: r for r in MailAttachmentRecord.objects.all()}
    assert por["FST391.pdf"].outcome == R.PDF_FACTURA
    assert (por["FST391.pdf"].detected_type, por["FST391.pdf"].detected_number) == (
        "FACTURA",
        "FST391",
    )
    assert por["FST391.pdf"].detected_cufe == CUFE_96
    assert por["pago.pdf"].outcome == R.PDF_OTRO
    assert por["escaneo.pdf"].outcome == R.PDF_ILEGIBLE
    assert MailIngestionCandidate.objects.count() == 0  # un PDF nunca crea nada en la bandeja


def test_pdf_factura_sin_xml_lista_solo_lo_que_no_llego_en_xml(buzon):  # noqa: F811
    solo_pdf = pdf_con_texto("Factura Electronica de Venta No. FST500", f"CUFE: {CUFE_96}")
    con_xml = pdf_con_texto("Factura Electronica de Venta No. FST501")
    buscar(
        buzon,
        {
            1: [adjunto("FST500.pdf", solo_pdf, "application/pdf")],
            2: [adjunto("FST501.pdf", con_xml, "application/pdf"), xml(7)],
        },
        "t1",
    )
    from apps.facturas.services import mail_inventory_service as inventario

    pendientes = list(inventario.pdfs_sin_xml(buzon))
    assert [p.filename for p in pendientes] == ["FST500.pdf"]
    assert inventario.resumen_memoria(buzon)["archivos"]["pdf_factura_sin_xml"] == 1
    # Otro buzon no ve ni mezcla estos pendientes.
    assert inventario.pdfs_sin_xml(_segundo_buzon()).count() == 0


def test_la_api_de_pdf_sin_xml_valida_buzon_y_permisos(api_admin, api_visor, buzon):  # noqa: F811
    buscar(
        buzon,
        {
            1: [
                adjunto(
                    "FST500.pdf",
                    pdf_con_texto("Factura Electronica de Venta No. FST500"),
                    "application/pdf",
                )
            ]
        },
        "t1",
    )
    ok = api_admin.get(f"{BASE}pdf-sin-xml/?config_uuid={buzon.uuid}")
    assert ok.status_code == 200
    filas = ok.json()["results"] if isinstance(ok.json(), dict) else ok.json()
    assert [f["detected_number"] for f in filas] == ["FST500"]
    assert api_admin.get(f"{BASE}pdf-sin-xml/").status_code == 404
    assert api_visor.get(f"{BASE}pdf-sin-xml/?config_uuid={buzon.uuid}").status_code == 403


def test_reprocesar_reclasifica_los_pdf_registrados_antes_de_f3(buzon):  # noqa: F811
    buscar(
        buzon,
        {
            1: [
                adjunto(
                    "FST391.pdf",
                    pdf_con_texto("Factura Electronica de Venta No. FST391"),
                    "application/pdf",
                )
            ]
        },
        "t1",
    )
    MailAttachmentRecord.objects.update(
        outcome=R.PDF_SIN_PROCESAR, detected_type="", detected_number=""
    )
    run = _reprocesar(buzon, "r1")
    rec = MailAttachmentRecord.objects.get()
    assert rec.outcome == R.PDF_FACTURA and rec.detected_number == "FST391"
    assert run.counts["pdf_reviewed"] == 1 and run.counts["pdf_reclassified"] == 1


def test_el_clasificador_lee_el_formato_real_de_las_notas_y_facturas_de_siigo_y_de_terceros():
    from services.maildigester.clasificador_pdf import clasificar_texto

    nc = clasificar_texto(
        "SINTEL TECNOLOGY SAS\nNIT 901.123.299-1\nNota Cr\u00e9dito\nNo. 1- 39\nFecha Nota Cr\u00e9dito\n"
        "2026-08-13\nFactura de Venta\nFST-379\nGeneraci\u00f3n"
    )
    assert (nc["tipo"], nc["numero"]) == ("NOTA_CREDITO", "NC139")
    assert "corrige FST379" in nc["motivo"]
    tercero = clasificar_texto(
        "USA VIRTUAL MARKET\nFACTURA ELECTRONICA DE VENTA No.\nNo. GS07-000005258\nRES DIAN"
    )
    assert (tercero["tipo"], tercero["numero"]) == ("FACTURA", "GS07-000005258")
    propia = clasificar_texto(
        "SINTEL\nFactura electr\u00f3nica de venta\nNo. FST 393\nFecha y hora Factura"
    )
    assert (propia["tipo"], propia["numero"]) == ("FACTURA", "FST393")
    # "nota credito" al pie (condiciones de una cotizacion) no la convierte en nota.
    cotizacion = (
        "PRE-COTIZACION 749138\n" + "x" * 1500 + "\nlas devoluciones se hacen con nota credito"
    )
    assert clasificar_texto(cotizacion)["tipo"] == "OTRO"


def test_el_clasificador_con_textos_reales_de_siigo_y_de_terceros():
    from services.maildigester.clasificador_pdf import clasificar_texto

    # Factura vieja de Siigo: tildes daniadas, numero solo con digitos y la direccion de la empresa con "No D 23".
    vieja = clasificar_texto(
        "Factura - iSiigo\nSINTEL TECNOLOGY SAS\nNIT 901.123.299-\ncalle 30 SUR No D 23\nTel: (601) 4490957\n"
        "Factura electr\u00c3\u00b3nica de venta\nNo. 117\nFecha y hora Factura\n01/08/2023"
    )
    assert (vieja["tipo"], vieja["numero"]) == ("FACTURA", "117")
    # Cotizacion de Siigo: aclara que se emite "a traves de una factura de venta electronica", pero no es una factura.
    cotizacion = clasificar_texto(
        "Cotizaci\u00f3n - iSiigo\nGRUPO EMPRESARIAL MULTIMARCAS SAS\nNo. C-1-1298\nPara\nSINTEL TECNOLOGY SAS\n"
        "Este documento se emite unicamente con fines informativos. Cualquier solicitud de compra debe formalizarse a\n"
        "traves de una factura de venta electronica.\nItem\nDescripcion\nCantidad"
    )
    assert cotizacion["tipo"] == "OTRO"
    # Factura de un tercero con rotulos y valores separados: sin numero fiable, queda vacio (no inventa uno).
    tercero = clasificar_texto(
        "JERONIMO MARTINS COLOMBIA S.A.S.\nResoluci\u00f3n No.18764102221654 de 2025-11-28\n"
        "FACTURA ELECTR\u00d3NICA DE VENTA N:\nFECHA Y HORA DOCUMENTO:\n395A162702\n08/01/2026 19:42"
    )
    assert tercero["tipo"] == "FACTURA" and tercero["numero"] == ""


def test_un_pdf_con_numero_solo_de_digitos_no_se_da_por_cubierto_por_ese_numero(buzon):  # noqa: F811
    from apps.facturas.models import Factura
    from apps.facturas.services import mail_inventory_service as inventario

    buscar(
        buzon,
        {
            1: [
                adjunto(
                    "117.pdf",
                    pdf_con_texto("Factura electronica de venta", "No. 117"),
                    "application/pdf",
                )
            ]
        },
        "t1",
    )
    pdf = MailAttachmentRecord.objects.get()
    assert (pdf.outcome, pdf.detected_number) == (R.PDF_FACTURA, "117")
    # Aunque exista una factura numero "117" (de otro emisor), el PDF sigue pendiente: falta su XML.
    assert Factura.objects.filter(numero="117").count() == 0
    assert list(inventario.pdfs_sin_xml(buzon)) == [pdf]
