"""ConectorSiigo / SiigoCliente: solo lectura, paginacion, token, tasa y sin filtrar secretos (sin red)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from services.conectores import Mecanismo, Periodo, RegistroConectores, ejecutar_conector
from services.conectores.siigo import LIMITE_POR_MINUTO, ConectorSiigo, SiigoCliente, SiigoError

PERIODO = Periodo(date(2026, 3, 1), date(2026, 4, 30))
CLAVE = "clave-secreta-123"


class _Resp:
    def __init__(self, codigo, datos=None):
        self.status_code = codigo
        self._datos = datos or {}

    def json(self):
        return self._datos


class _Sesion:
    """Simula api.siigo.com; guarda cada llamada para inspeccionarla."""

    def __init__(self, paginas=None, respuestas_get=None, auth_codigo=201):
        self.paginas = paginas or {}
        self.respuestas_get = list(respuestas_get or [])
        self.auth_codigo = auth_codigo
        self.llamadas = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.llamadas.append(("POST", url, json, headers))
        if self.auth_codigo not in (200, 201):
            return _Resp(self.auth_codigo)
        return _Resp(201, {"access_token": "tok", "expires_in": 86400, "token_type": "Bearer"})

    def get(self, url, params=None, headers=None, timeout=None):
        self.llamadas.append(("GET", url, params, headers))
        if self.respuestas_get:
            return self.respuestas_get.pop(0)
        ruta = url.split("api.siigo.com")[1]
        pagina = (params or {}).get("page", 1)
        datos = self.paginas.get(
            (ruta, pagina), {"results": [], "pagination": {"total_results": 0}}
        )
        return _Resp(200, datos)


def _cliente(sesion, dormidas=None):
    return SiigoCliente(
        "yo@sintel.co",
        CLAVE,
        "SINTEL",
        sesion=sesion,
        reloj=lambda: 0.0,
        dormir=(dormidas.append if dormidas is not None else (lambda s: None)),
    )


def _factura(n):
    return {
        "id": f"id-{n}",
        "name": f"FV-1-{n}",
        "number": n,
        "date": "2026-03-10",
        "customer": {"identification": "900111222"},
        "total": 119000,
        "stamp": {"status": "Accepted", "cufe": f"cufe{n}"},
    }


def test_traer_pagina_y_normaliza_facturas_y_notas_credito():
    ses = _Sesion(
        paginas={
            ("/v1/invoices", 1): {
                "results": [_factura(1), _factura(2)],
                "pagination": {"total_results": 3},
            },
            ("/v1/invoices", 2): {"results": [_factura(3)], "pagination": {"total_results": 3}},
            ("/v1/credit-notes", 1): {
                "results": [
                    {"id": "nc1", "name": "NC-1-1", "total": 5, "invoice": {"name": "FV-1-1"}}
                ],
                "pagination": {"total_results": 1},
            },
        }
    )
    res = ConectorSiigo(_cliente(ses)).traer(PERIODO)
    assert [d.metadata["tipo"] for d in res.documentos] == ["FACTURA"] * 3 + ["NOTA_CREDITO"]
    assert res.errores == []
    assert res.cobertura and res.cobertura.parcial is False
    d = res.documentos[0]
    assert d.document_type is None  # no se infiere: va a revision
    assert d.metadata["cufe"] == "cufe1" and d.metadata["cliente_nit"] == "900111222"
    assert json.loads(d.content)["name"] == "FV-1-1"
    assert any("debito" in a for a in res.avisos)
    gets = [c for c in ses.llamadas if c[0] == "GET"]
    assert gets[0][2]["date_start"] == "2026-03-01" and gets[0][2]["date_end"] == "2026-04-30"


def test_solo_lectura_el_unico_post_es_la_autenticacion():
    ses = _Sesion()
    ConectorSiigo(_cliente(ses)).traer(PERIODO)
    posts = [c for c in ses.llamadas if c[0] == "POST"]
    assert len(posts) == 1 and posts[0][1].endswith("/auth")
    assert ConectorSiigo.solo_lectura is True and ConectorSiigo.mecanismo == Mecanismo.API_PROVEEDOR


def test_token_se_reutiliza_y_401_lo_renueva_una_vez():
    ses = _Sesion(
        respuestas_get=[_Resp(401), _Resp(200, {"results": [], "pagination": {"total_results": 0}})]
    )
    _cliente(ses).get("/v1/invoices")
    assert len([c for c in ses.llamadas if c[0] == "POST"]) == 2  # inicial + renovacion


def test_401_persistente_falla_sin_filtrar_credenciales():
    ses = _Sesion(respuestas_get=[_Resp(401), _Resp(401)])
    with pytest.raises(SiigoError) as exc:
        _cliente(ses).get("/v1/invoices")
    assert CLAVE not in str(exc.value) and "tok" not in str(exc.value)


def test_error_de_autenticacion_no_expone_la_clave_y_no_lanza_en_traer():
    res = ConectorSiigo(_cliente(_Sesion(auth_codigo=401))).traer(PERIODO)
    assert res.documentos == [] and res.cobertura.parcial is True
    assert res.errores and all(CLAVE not in e for e in res.errores)


def test_429_espera_y_reintenta():
    dormidas = []
    ses = _Sesion(
        respuestas_get=[_Resp(429), _Resp(200, {"results": [], "pagination": {"total_results": 0}})]
    )
    _cliente(ses, dormidas).get("/v1/invoices")
    assert dormidas == [15.0]


def test_limite_de_tasa_pausa_al_llegar_al_cupo():
    dormidas = []
    cliente = _cliente(_Sesion(), dormidas)
    for _ in range(LIMITE_POR_MINUTO + 1):
        cliente._esperar_cupo()
    assert len(dormidas) == 1 and dormidas[0] > 0


def test_sin_credenciales_no_esta_disponible(monkeypatch):
    for v in ("SIIGO_USERNAME", "SIIGO_ACCESS_KEY", "SIIGO_PARTNER_ID"):
        monkeypatch.delenv(v, raising=False)
    listo, motivo = ConectorSiigo().disponible()
    assert listo is False and "SIIGO_USERNAME" in motivo
    resumen = ejecutar_conector(ConectorSiigo(), PERIODO, aplicar=False)
    assert resumen.estado == "NO_DISPONIBLE"


def test_con_credenciales_en_entorno_esta_disponible(monkeypatch):
    monkeypatch.setenv("SIIGO_USERNAME", "u")
    monkeypatch.setenv("SIIGO_ACCESS_KEY", "k")
    monkeypatch.setenv("SIIGO_PARTNER_ID", "p")
    assert ConectorSiigo().disponible() == (True, "")


def test_el_registro_acepta_el_conector():
    reg = RegistroConectores()
    reg.registrar(ConectorSiigo(_cliente(_Sesion())))
    assert reg.obtener("siigo.api").codigo == "siigo.api"
