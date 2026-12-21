"""Servidor OCR (contenedor `ocr`) y su cliente: protocolo, autenticacion, limites y limpieza. Sin RapidOCR (motor simulado)."""

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from services.rut_digest import ocr_worker
from services.rut_digest.contracts import EstadoDigest, OcrNoDisponibleError
from services.rut_digest.motor_remoto import MotorRemoto
from services.rut_digest.ocr_server import Almacen, crear_servidor
from services.rut_digest.servicio import digest_ruta, motor_por_defecto
from tests.datos_privados import leer_json

FIXTURE = Path(__file__).parent / "fixtures" / "rut_sintel_ocr_pasada1.json"
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
TOKEN = "secreto-de-prueba"


def _letras(texto):
    return [{"c": c, "conf": 0.99, "x0": i, "x1": i} for i, c in enumerate(texto)]


ZONAS = {
    "nit": _letras("9011232991"),
    "seccional": _letras("32"),
    "act_principal_fecha": _letras("20180601"),
    "act_secundaria_fecha": _letras("20241113"),
    "otras": _letras("43214330"),
    "rep0_fecha": _letras("20250611"),
    "rep0_id": _letras("12345678"),
}


class MotorSimulado:
    """Hace de `ocr_worker`: devuelve la salida real del OCR guardada, sin RapidOCR."""

    def __init__(self):
        self.llamadas = []
        self.paginas_ocr = leer_json(FIXTURE)["paginas"]

    def paginas(self, ruta, nums, dpi):
        self.llamadas.append(("paginas", Path(ruta).read_bytes(), nums, dpi))
        return {
            "motor": "simulado",
            "paginas": [p for p in self.paginas_ocr if not nums or p["numero"] in nums],
        }

    def zonas(self, ruta, zonas, dpi):
        self.llamadas.append(("zonas", Path(ruta).read_bytes(), len(zonas), dpi))
        return {
            "motor": "simulado",
            "zonas": {z["id"]: ZONAS[z["id"]] for z in zonas if z["id"] in ZONAS},
        }


@pytest.fixture
def servidor(tmp_path):
    motor = MotorSimulado()
    almacen = Almacen(str(tmp_path / "docs"), ttl=600)
    srv = crear_servidor("127.0.0.1", 0, motor, almacen, TOKEN)
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    yield SimpleServidor(url, motor, almacen)
    srv.shutdown()
    srv.server_close()


class SimpleServidor:
    def __init__(self, url, motor, almacen):
        self.url, self.motor, self.almacen = url, motor, almacen


def _http(metodo, url, cuerpo=None, token=TOKEN, tipo="application/json"):
    cab = {"Content-Type": tipo}
    if token:
        cab["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=cab)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            datos = r.read()
            return r.status, (json.loads(datos) if datos else None)
    except urllib.error.HTTPError as exc:
        datos = exc.read()
        return exc.code, (json.loads(datos) if datos else None)


def test_health_sin_token(servidor):
    assert _http("GET", f"{servidor.url}/health", token=None) == (200, {"estado": "ok"})
    assert MotorRemoto(servidor.url, TOKEN).disponible() is True
    assert MotorRemoto("http://127.0.0.1:1", TOKEN).disponible() is False
    assert MotorRemoto("", TOKEN).disponible() is False


def test_recorrido_completo_del_motor_remoto(servidor, tmp_path):
    pdf = tmp_path / "rut.pdf"
    pdf.write_bytes(PDF)
    motor = MotorRemoto(servidor.url, TOKEN)
    paginas = motor.paginas(pdf, [1, 2, 4])
    zonas = motor.zonas(pdf, [{"id": "nit", "pagina": 2, "caja": [1, 2, 3, 4]}])
    assert [p["numero"] for p in paginas] == [1, 2, 4] and zonas["nit"][0]["c"] == "9"
    # el PDF se sube una sola vez y llega intacto al motor
    assert [c[0] for c in servidor.motor.llamadas] == ["paginas", "zonas"]
    assert (
        all(c[1] == PDF for c in servidor.motor.llamadas) and servidor.motor.llamadas[0][3] == 300
    )
    assert len(list(servidor.almacen.dir.glob("*.pdf"))) == 1
    motor.liberar(pdf)
    assert list(servidor.almacen.dir.glob("*.pdf")) == []
    motor.liberar(pdf)  # idempotente: no lanza


def test_digest_ruta_con_el_motor_remoto_da_el_resultado_completo(servidor, tmp_path):
    pdf = tmp_path / "rut.pdf"
    pdf.write_bytes(PDF)
    r = digest_ruta(pdf, MotorRemoto(servidor.url, TOKEN))
    ident = r.datos["identificacion"]
    assert (ident["nit"], ident["dv"]) == ("901123299", 1)
    assert r.datos["actividades_economicas"]["otras"] == [{"ciiu": "4321"}, {"ciiu": "4330"}]
    assert r.datos["representantes"][0]["fecha_inicio"] == "2025-06-11"
    assert r.estado == EstadoDigest.REQUIERE_REVISION  # RUT "en tramite"
    assert list(servidor.almacen.dir.glob("*.pdf")) == []  # se libero al terminar


def test_token_incorrecto_o_ausente(servidor, tmp_path):
    pdf = tmp_path / "rut.pdf"
    pdf.write_bytes(PDF)
    with pytest.raises(OcrNoDisponibleError, match="401"):
        MotorRemoto(servidor.url, "otro").paginas(pdf)
    with pytest.raises(OcrNoDisponibleError, match="401"):
        MotorRemoto(servidor.url, "").paginas(pdf)
    assert (
        _http("POST", f"{servidor.url}/v1/documentos", PDF, token=None, tipo="application/pdf")[0]
        == 401
    )


def test_servidor_sin_token_acepta_la_red_interna(tmp_path):
    srv = crear_servidor("127.0.0.1", 0, MotorSimulado(), Almacen(str(tmp_path / "d")), None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        assert (
            _http("POST", f"{url}/v1/documentos", PDF, token=None, tipo="application/pdf")[0] == 201
        )
    finally:
        srv.shutdown()
        srv.server_close()


def test_entradas_invalidas(servidor):
    u = servidor.url
    assert _http("POST", f"{u}/v1/documentos", b"no es pdf", tipo="application/pdf")[0] == 400
    assert (
        _http("POST", f"{u}/v1/documentos/{'0' * 32}/paginas", b"{}")[0] == 404
    )  # documento inexistente
    assert (
        _http("POST", f"{u}/v1/documentos/../../etc/passwd/paginas", b"{}")[0] == 404
    )  # id no valido
    assert _http("GET", f"{u}/v1/otra-cosa")[0] == 404
    id_ = _http("POST", f"{u}/v1/documentos", PDF, tipo="application/pdf")[1]["id"]
    assert _http("POST", f"{u}/v1/documentos/{id_}/paginas", b'{"dpi": 5000}')[0] == 400
    assert _http("POST", f"{u}/v1/documentos/{id_}/paginas", b"no es json")[0] == 400
    assert (
        _http("POST", f"{u}/v1/documentos/{id_}/zonas", json.dumps({"zonas": [{}] * 201}).encode())[
            0
        ]
        == 400
    )
    assert _http("DELETE", f"{u}/v1/documentos/{id_}")[0] == 204
    assert _http("DELETE", f"{u}/v1/documentos/{id_}")[0] == 404


def test_pdf_demasiado_grande(servidor):
    """El servidor rechaza sin leer el cuerpo: el cliente ve 413 o, segun el SO, la conexion cortada (nunca un 201)."""
    cuerpo = b"%PDF-" + b"0" * (10 * 1024 * 1024)
    try:
        estado, _ = _http("POST", f"{servidor.url}/v1/documentos", cuerpo, tipo="application/pdf")
        assert estado == 413
    except ConnectionError, urllib.error.URLError:
        pass
    assert list(servidor.almacen.dir.glob("*.pdf")) == []


def test_un_fallo_del_ocr_no_tumba_el_servidor(servidor):
    def roto(ruta, nums, dpi):
        raise RuntimeError("modelo corrupto")

    servidor.motor.paginas = roto
    id_ = _http("POST", f"{servidor.url}/v1/documentos", PDF, tipo="application/pdf")[1]["id"]
    estado, cuerpo = _http("POST", f"{servidor.url}/v1/documentos/{id_}/paginas", b"{}")
    assert estado == 500 and cuerpo["codigo"] == "ocr_fallo"
    assert _http("GET", f"{servidor.url}/health", token=None)[0] == 200  # sigue vivo


def test_los_documentos_vencidos_se_limpian(tmp_path):
    almacen = Almacen(str(tmp_path / "d"), ttl=1)
    id_ = almacen.guardar(PDF)
    assert almacen.ruta(id_) is not None
    time.sleep(1.2)
    almacen.guardar(PDF)  # guardar limpia lo vencido
    assert almacen.ruta(id_) is None


def test_errores_de_red_son_controlados(tmp_path):
    pdf = tmp_path / "rut.pdf"
    pdf.write_bytes(PDF)
    with pytest.raises(OcrNoDisponibleError, match="no se pudo contactar"):
        MotorRemoto("http://127.0.0.1:1", TOKEN).paginas(pdf)
    with pytest.raises(OcrNoDisponibleError, match="RUT_OCR_URL"):
        MotorRemoto("", TOKEN).paginas(pdf)


def test_motor_por_defecto_segun_el_entorno(monkeypatch):
    monkeypatch.delenv("RUT_OCR_URL", raising=False)
    assert type(motor_por_defecto()).__name__ == "MotorRapidOcr"
    monkeypatch.setenv("RUT_OCR_URL", "http://ocr:8100")
    monkeypatch.setenv("RUT_OCR_TOKEN", "t")
    motor = motor_por_defecto()
    assert (
        type(motor).__name__ == "MotorRemoto"
        and motor.url == "http://ocr:8100"
        and motor.token == "t"
    )


def test_el_worker_se_importa_sin_rapidocr():
    """El ERP (Python 3.15) no tiene RapidOCR: el modulo debe poder importarse igual."""
    assert callable(ocr_worker.paginas) and callable(ocr_worker.zonas)
