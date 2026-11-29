"""Entrega de eventos hacia n8n: reintento ante fallas transitorias y nada que rompa el negocio (caso 15)."""

import pytest
import requests

from services.integration_events import publish_event
from services.integration_events.tasks import send_webhook_event

EVENTO = {"event_id": "ev-1", "event_type": "invoice.processed"}


class _Respuesta:
    def __init__(self, codigo):
        self.status_code = codigo
        self.text = ""


class _Reintento(Exception):
    pass


@pytest.fixture
def envios(settings, monkeypatch):
    """Registra cada envio HTTP; `salida` es el codigo que responde n8n o la excepcion de red."""
    settings.N8N_WEBHOOK_URL = "https://n8n.invalid/webhook"
    registro = {"salida": 200, "llamadas": []}

    def _post(url, data, headers, timeout):
        registro["llamadas"].append(headers["X-Sintel-Event-Id"])
        if isinstance(registro["salida"], Exception):
            raise registro["salida"]
        return _Respuesta(registro["salida"])

    monkeypatch.setattr(requests, "post", _post)
    return registro


@pytest.mark.parametrize(
    "falla",
    [503, requests.exceptions.Timeout("lento"), requests.exceptions.ConnectionError("caido")],
)
def test_una_falla_transitoria_pide_reintento(envios, monkeypatch, falla):
    envios["salida"] = falla

    def _retry(*args, **kwargs):
        raise _Reintento()

    monkeypatch.setattr(send_webhook_event, "retry", _retry)

    with pytest.raises(_Reintento):
        send_webhook_event.run(event=EVENTO)

    assert envios["llamadas"] == ["ev-1"]


def test_agotados_los_reintentos_la_falla_queda_visible(envios):
    envios["salida"] = 503

    resultado = send_webhook_event.apply(
        kwargs={"event": EVENTO}, retries=send_webhook_event.max_retries, throw=False
    )

    assert resultado.failed()
    assert envios["llamadas"] == ["ev-1"]


@pytest.mark.parametrize("codigo", [200, 400])
def test_una_entrega_o_un_rechazo_del_evento_no_se_reintentan(envios, codigo):
    envios["salida"] = codigo

    assert send_webhook_event.apply(kwargs={"event": EVENTO}).successful()
    assert envios["llamadas"] == ["ev-1"]


def test_sin_webhook_configurado_no_se_encola_ni_se_envia(envios, settings, monkeypatch):
    settings.N8N_WEBHOOK_URL = ""
    encolados = []
    monkeypatch.setattr(send_webhook_event, "apply_async", lambda **kw: encolados.append(kw))

    publish_event(event_type="invoice.processed", aggregate_type="Factura", aggregate_uuid="u-1")
    send_webhook_event.apply(kwargs={"event": EVENTO})

    assert encolados == [] and envios["llamadas"] == []
