"""Mail Digester: escaneo completo por periodos. El MOTOR parte el rango en meses, recorre cada uno en lotes (tope de
20 archivos nuevos) y encadena solo el siguiente lote/periodo; el resumen agrega todo el progreso."""

from datetime import date
from unittest.mock import patch

import pytest

from apps.empresa.services.business_service import MailInboxConfigService
from apps.facturas.models import MailIngestionCandidate, MailIngestionRun
from apps.facturas.services import mail_ingestion_service as svc
from services.maildigester.exceptions import MailboxConnectionError
from services.maildigester.tasks import search_billing_mail_candidates
from tests.mail_fakes import FakeIMAPClient, adjunto, cufe, ubl

pytestmark = pytest.mark.django_db

BASE = "/api/v1/facturas/ingesta-correo/"
APPLY = "services.maildigester.tasks.search_billing_mail_candidates.apply_async"


class BuzonConFechas(FakeIMAPClient):
    """Buzon falso donde cada UID tiene fecha: la busqueda por rango SI filtra (como el IMAP real)."""

    def __init__(self, mensajes, fechas):
        super().__init__(mensajes)
        self.fechas = fechas

    def search_uids_by_date_range(self, date_from=None, date_to=None):
        return sorted(u for u, f in self.fechas.items() if date_from <= f.isoformat() <= date_to)


@pytest.fixture
def buzon(empresa):
    return MailInboxConfigService.crear(
        {
            "nombre": "Buzon",
            "imap_host": "imap.test",
            "imap_username": "u@x.co",
            "imap_password": "x",
        }
    )


def _xml(n):
    return adjunto(f"f{n}.xml", ubl(f"F{n}", cufe(f"e{n:04d}")))


def _ejecutar_encadenado(callbacks, cliente):
    """El apply_async de cada lote corre la tarea en el acto (eager), como lo haria el worker."""

    def correr(kwargs, task_id):
        search_billing_mail_candidates.apply(kwargs=kwargs, task_id=task_id)

    return patch(APPLY, side_effect=correr), patch(
        "services.maildigester.pipeline.RealIMAPClient", cliente
    )


def _escanear(
    buzon, cliente, desde, hasta, django_capture_on_commit_callbacks, tipo="mes", rescan=False
):
    p1, p2 = _ejecutar_encadenado(None, cliente)
    with p1, p2, django_capture_on_commit_callbacks(execute=True):
        scan_id, _ = svc.iniciar_escaneo(
            config_uuid=buzon.uuid, date_from=desde, date_to=hasta, tipo=tipo, rescan=rescan
        )
    return scan_id


def test_el_motor_recorre_los_meses_y_encadena_los_lotes_solo(
    buzon, django_capture_on_commit_callbacks
):
    # enero: 2 correos; febrero: 25 correos (necesita 2 lotes por el tope de 20); marzo: sin correos
    mensajes, fechas = {}, {}
    for u in range(1, 3):
        mensajes[u], fechas[u] = [_xml(u)], date(2026, 1, 10)
    for u in range(10, 35):
        mensajes[u], fechas[u] = [_xml(u)], date(2026, 2, 12)
    cliente = BuzonConFechas(mensajes, fechas)
    scan_id = _escanear(
        buzon, cliente, date(2026, 1, 1), date(2026, 3, 31), django_capture_on_commit_callbacks
    )

    r = svc.resumen_escaneo(scan_id)
    assert r["estado"] == "TERMINADO" and r["terminado"] is True
    assert (r["periodos_total"], r["periodos_completados"], r["lotes"]) == (
        3,
        3,
        4,
    )  # ene 1, feb 2, mar 1
    assert r["totales"]["files_registered"] == 27 and r["totales"]["processed"] == 27
    assert MailIngestionCandidate.objects.count() == 27
    runs = MailIngestionRun.objects.filter(search_criteria__scan__scan_id=scan_id).order_by("id")
    assert [(x.search_criteria["date_from"], x.search_criteria.get("after_uid")) for x in runs][
        :3
    ] == [
        ("2026-01-01", None),
        ("2026-02-01", None),
        (
            "2026-02-01",
            29,
        ),  # el 2o lote de febrero sigue despues del ultimo correo completo (uids 10-29)
    ]
    assert all(x.status == "READY_FOR_REVIEW" for x in runs)
    assert not cliente.finalizados  # solo lectura: nunca marca ni mueve


def test_repetir_el_escaneo_no_duplica(buzon, django_capture_on_commit_callbacks):
    mensajes = {u: [_xml(u)] for u in range(1, 6)}
    cliente = BuzonConFechas(mensajes, {u: date(2026, 1, 5) for u in mensajes})
    _escanear(
        buzon, cliente, date(2026, 1, 1), date(2026, 1, 31), django_capture_on_commit_callbacks
    )
    scan2 = _escanear(
        buzon,
        cliente,
        date(2026, 1, 1),
        date(2026, 1, 31),
        django_capture_on_commit_callbacks,
        rescan=True,  # sin memoria de escaneo: ejerce la deduplicacion por huella
    )
    assert MailIngestionCandidate.objects.count() == 5
    r = svc.resumen_escaneo(scan2)
    assert (
        r["totales"]["files_registered"] == 0
        and r["totales"]["still_pending"] == 5
        and r["estado"] == "TERMINADO"
    )


def test_un_lote_fallido_detiene_el_escaneo_y_se_ve_en_el_resumen(
    buzon, django_capture_on_commit_callbacks
):
    class Roto(BuzonConFechas):
        def connect(self, config):
            raise MailboxConnectionError("sin conexion")

    cliente = Roto({1: [_xml(1)]}, {1: date(2026, 1, 5)})
    scan_id = _escanear(
        buzon, cliente, date(2026, 1, 1), date(2026, 3, 31), django_capture_on_commit_callbacks
    )
    r = svc.resumen_escaneo(scan_id)
    assert (
        r["estado"] == "DETENIDO"
        and r["ultimo_run"]["status"] == "FAILED"
        and "sin conexion" in r["ultimo_run"]["error"]
    )
    assert r["lotes"] == 1 and r["periodos_completados"] == 0  # no encadeno los demas meses


def test_el_escaneo_por_semanas(buzon, django_capture_on_commit_callbacks):
    cliente = BuzonConFechas(
        {1: [_xml(1)], 2: [_xml(2)]}, {1: date(2026, 1, 2), 2: date(2026, 1, 20)}
    )
    scan_id = _escanear(
        buzon,
        cliente,
        date(2026, 1, 1),
        date(2026, 1, 21),
        django_capture_on_commit_callbacks,
        "semana",
    )
    r = svc.resumen_escaneo(scan_id)
    assert r["periodos_total"] == 3 and r["lotes"] == 3 and r["totales"]["files_registered"] == 2


def test_un_escaneo_inexistente_no_tiene_resumen():
    assert svc.resumen_escaneo("00000000-0000-4000-8000-000000000000") is None


def test_no_se_inicia_un_escaneo_con_otra_ingesta_activa(buzon):
    MailIngestionRun.objects.create(task_id="x", mailbox_config=buzon, status="SEARCHING")
    with pytest.raises(svc.IngestaEnCursoError):
        svc.iniciar_escaneo(
            config_uuid=buzon.uuid, date_from=date(2026, 1, 1), date_to=date(2026, 1, 31)
        )


# ------------------------------------------------------------------ API
def test_api_inicia_y_consulta_el_escaneo(api_admin, buzon):
    with patch(APPLY):
        r = api_admin.post(
            f"{BASE}scan/",
            {"config_uuid": str(buzon.uuid), "date_from": "2026-01-01", "date_to": "2026-03-31"},
            format="json",
        )
    assert r.status_code == 202, r.content
    scan_id = r.json()["scan_id"]
    detalle = api_admin.get(f"{BASE}scans/{scan_id}/")
    assert detalle.status_code == 200
    d = detalle.json()
    assert d["estado"] == "EN_CURSO" and d["periodos_total"] == 3 and d["terminado"] is False
    run = MailIngestionRun.objects.get(uuid=r.json()["run_uuid"])
    assert run.search_criteria["scan"]["pendientes"] == [
        ["2026-02-01", "2026-02-28"],
        ["2026-03-01", "2026-03-31"],
    ]


def test_api_valida_y_protege_el_escaneo(api_admin, api_visor, api_operador, buzon):
    cuerpo = {"config_uuid": str(buzon.uuid), "date_from": "2026-01-01", "date_to": "2026-02-28"}
    assert api_visor.post(f"{BASE}scan/", cuerpo, format="json").status_code == 403
    assert api_visor.get(f"{BASE}scans/00000000-0000-4000-8000-000000000000/").status_code == 403
    assert api_admin.get(f"{BASE}scans/00000000-0000-4000-8000-000000000000/").status_code == 404
    malo = {**cuerpo, "date_from": "2026-03-01"}
    assert (
        api_admin.post(f"{BASE}scan/", malo, format="json").status_code == 400
    )  # inicial posterior a la final
    enorme = {**cuerpo, "date_from": "2015-01-01"}
    r = api_admin.post(f"{BASE}scan/", enorme, format="json")
    assert r.status_code == 400 and r.json()["error"] == "rango_invalido"
    with patch(APPLY):
        assert api_operador.post(f"{BASE}scan/", cuerpo, format="json").status_code == 202
        assert (
            api_admin.post(f"{BASE}scan/", cuerpo, format="json").status_code == 409
        )  # ya hay uno en curso
