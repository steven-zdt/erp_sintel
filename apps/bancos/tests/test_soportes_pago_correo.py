"""Soportes de pago del correo: clasificacion, lectura de datos, busqueda (buzon simulado) y API."""

import datetime as dt
from decimal import Decimal
from email.message import EmailMessage
from unittest import mock

import pytest
from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    SoportePagoCorreo,
    SoportesPagoBuzonEstado,
    TransaccionBancaria,
)
from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService
from apps.empresa.models import MailInboxConfig
from services.maildigester import soportes_pago

URL = "/api/v1/bancos/soportes-pago/"

TEXTO_COMPROBANTE = """Bancolombia le informa
Comprobante de transferencia exitosa
Fecha: 2026-03-24
Valor transferido: $11.900.000,00
Cuenta origen: 123-456789-01
Cuenta destino: 555-000111-99
Beneficiario: SINTEL TECHNOLOGY SAS
Número de aprobación: A1B2C3
"""


class ClienteFalso:
    """Buzon simulado con la misma interfaz que RealIMAPClient (solo lectura)."""

    def __init__(self, mensajes):
        self.mensajes = {m["uid"]: m for m in mensajes}

    def search_uids_by_date_range(self, desde, hasta=None, from_contains=None):
        return list(self.mensajes)

    def fetch_messages_by_uid_list(self, uids):
        return [self.mensajes[u] for u in uids]

    def get_attachments(self, mensaje):
        return mensaje.get("_adjuntos", [])

    def connect(self, config):
        pass

    def disconnect(self):
        pass


def _mensaje(uid, asunto, cuerpo="", adjuntos=None, remitente="notificaciones@bancolombia.com.co"):
    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = remitente
    msg["Date"] = "Tue, 24 Mar 2026 10:00:00 -0500"
    msg.set_content(cuerpo or "sin texto")
    return {
        "uid": uid,
        "id": str(uid),
        "subject": asunto,
        "from": remitente,
        "date": msg["Date"],
        "_email_message": msg,
        "_adjuntos": adjuntos or [],
    }


class TestClasificacionYDatos:
    @pytest.mark.parametrize(
        "asunto,adjuntos,esperada",
        [
            ("Comprobante de pago", [], soportes_pago.COMPROBANTE_PAGO),
            ("Su transferencia exitosa", [], soportes_pago.COMPROBANTE_PAGO),
            ("Desprendible de pago quincena", [], soportes_pago.DESPRENDIBLE),
            ("Hola", ["soporte de pago FST363.pdf"], soportes_pago.SOPORTE_PAGO),
            ("Reunion el lunes", ["agenda.pdf"], ""),
        ],
    )
    def test_clasificar(self, asunto, adjuntos, esperada):
        assert soportes_pago.clasificar(asunto, adjuntos)[0] == esperada

    def test_extraer_datos(self):
        d = soportes_pago.extraer_datos(TEXTO_COMPROBANTE, "Comprobante", "x@bancolombia.com.co")
        assert d["banco"] == "BANCOLOMBIA"
        assert d["monto"] == Decimal("11900000.00")
        assert d["fecha_pago"] == dt.date(2026, 3, 24)
        assert d["cuenta_origen"] == "123-456789-01"
        assert d["cuenta_destino"] == "555-000111-99"
        assert d["referencia"] == "A1B2C3"
        assert "SINTEL" in d["beneficiario"]

    def test_dato_ilegible_queda_vacio(self):
        d = soportes_pago.extraer_datos("nada util aqui")
        assert d["monto"] is None and d["cuenta_origen"] == "" and d["fecha_pago"] is None

    def test_enmascarar_cuenta(self):
        assert soportes_pago.enmascarar_cuenta("12345678901") == "*******8901"


@pytest.mark.django_db
class TestBusqueda:
    def test_registra_soportes_y_no_repite(self):
        cliente = ClienteFalso(
            [
                _mensaje(1, "Comprobante de transferencia", TEXTO_COMPROBANTE),
                _mensaje(2, "Reunion", "nada"),
            ]
        )
        r = SoportesPagoCorreoService.escanear(cliente, dt.date(2026, 1, 1))
        assert (r["revisados"], r["nuevos"], r["has_more"]) == (2, 1, False)
        soporte = SoportePagoCorreo.objects.get()
        assert soporte.monto == Decimal("11900000.00") and soporte.banco == "BANCOLOMBIA"
        again = SoportesPagoCorreoService.escanear(cliente, dt.date(2026, 1, 1))
        assert again["nuevos"] == 0 and again["ya_registrados"] == 1
        assert SoportePagoCorreo.objects.count() == 1

    def test_acota_y_permite_continuar(self):
        mensajes = [
            _mensaje(
                i, f"Comprobante de pago {i}", TEXTO_COMPROBANTE + f"\nreferencia: R{i}{i}{i}{i}"
            )
            for i in range(1, 4)
        ]
        # la huella del cuerpo incluye uid, asi cada correo es un soporte distinto
        cliente = ClienteFalso(mensajes)
        r = SoportesPagoCorreoService.escanear(cliente, dt.date(2026, 1, 1), max_nuevos=2)
        assert r["nuevos"] == 2 and r["has_more"] is True
        r2 = SoportesPagoCorreoService.escanear(
            cliente, dt.date(2026, 1, 1), after_uid=r["resume_after_uid"]
        )
        assert r2["nuevos"] == 1 and r2["has_more"] is False
        assert SoportePagoCorreo.objects.count() == 3

    def test_identifica_la_cuenta_propia_por_ultimos_digitos(self):
        cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="BANCOLOMBIA", tipo="AHORROS", numero="5550001199"
        )
        SoportesPagoCorreoService.escanear(
            ClienteFalso([_mensaje(1, "Comprobante de pago", TEXTO_COMPROBANTE)]),
            dt.date(2026, 1, 1),
        )
        assert SoportePagoCorreo.objects.get().cuenta_bancaria == cuenta


@pytest.mark.django_db
class TestBuscarEnBuzon:
    """buscar_en_buzon(): elegir buzon (2+ activos) y el cursor incremental por buzon."""

    @staticmethod
    def _buzon(nombre, email):
        return MailInboxConfig.objects.create(nombre=nombre, email_address=email, is_active=True)

    def test_un_solo_buzon_activo_no_exige_elegir(self):
        buzon = self._buzon("Principal", "principal@sintel.net.co")
        cliente = ClienteFalso([_mensaje(1, "Comprobante de pago", TEXTO_COMPROBANTE)])
        resumen = SoportesPagoCorreoService.buscar_en_buzon(dt.date(2026, 1, 1), cliente=cliente)
        assert resumen["buzon"] == buzon.email_address
        assert resumen["buzon_uuid"] == str(buzon.uuid)
        assert SoportePagoCorreo.objects.count() == 1

    def test_dos_buzones_activos_sin_elegir_es_error_claro(self):
        self._buzon("Principal", "principal@sintel.net.co")
        self._buzon("Administrativo", "administrativo@sintel.net.co")
        with pytest.raises(ValidationError) as exc:
            SoportesPagoCorreoService.buscar_en_buzon(dt.date(2026, 1, 1), cliente=ClienteFalso([]))
        mensaje = str(exc.value.detail["buzon"])
        assert "principal@sintel.net.co" in mensaje and "administrativo@sintel.net.co" in mensaje

    def test_dos_buzones_activos_eligiendo_uno_funciona(self):
        self._buzon("Principal", "principal@sintel.net.co")
        admin = self._buzon("Administrativo", "administrativo@sintel.net.co")
        cliente = ClienteFalso([_mensaje(1, "Comprobante de pago", TEXTO_COMPROBANTE)])
        resumen = SoportesPagoCorreoService.buscar_en_buzon(
            dt.date(2026, 1, 1), buzon_uuid=admin.uuid, cliente=cliente
        )
        assert resumen["buzon_uuid"] == str(admin.uuid)

    def test_retoma_el_cursor_sin_volver_a_revisar_lo_ya_visto(self):
        buzon = self._buzon("Principal", "principal@sintel.net.co")
        cliente = ClienteFalso(
            [
                _mensaje(1, "Comprobante de pago", TEXTO_COMPROBANTE),
                _mensaje(2, "Reunion", "nada"),
            ]
        )
        r1 = SoportesPagoCorreoService.buscar_en_buzon(dt.date(2026, 1, 1), cliente=cliente)
        assert r1["revisados"] == 2
        estado = SoportesPagoBuzonEstado.objects.get(mailbox_config=buzon)
        assert estado.ultimo_uid_visto == 2 and estado.total_revisados == 2

        # Un correo nuevo (uid=3) llega al buzon; la busqueda sin after_uid explicito
        # retoma despues del cursor: solo revisa el correo nuevo, no los 2 anteriores.
        cliente.mensajes[3] = _mensaje(
            3, "Comprobante de pago", TEXTO_COMPROBANTE + "\nreferencia: NUEVO"
        )
        r2 = SoportesPagoCorreoService.buscar_en_buzon(dt.date(2026, 1, 1), cliente=cliente)
        assert r2["revisados"] == 1
        estado.refresh_from_db()
        assert estado.ultimo_uid_visto == 3 and estado.total_revisados == 3

    def test_buzon_elegido_que_no_existe_o_no_esta_activo(self):
        import uuid as uuid_module

        with pytest.raises(ValidationError):
            SoportesPagoCorreoService.buscar_en_buzon(
                dt.date(2026, 1, 1), buzon_uuid=uuid_module.uuid4(), cliente=ClienteFalso([])
            )


@pytest.mark.django_db
class TestApi:
    @pytest.fixture
    def soporte(self):
        cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="BANCOLOMBIA", tipo="AHORROS", numero="5550001199"
        )
        extracto = ExtractoBancario.objects.create(cuenta=cuenta, mes=3, anio=2026)
        mov = TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=dt.date(2026, 3, 24),
            descripcion="ABONO",
            valor=Decimal("11900000.00"),
            saldo=Decimal("0"),
        )
        SoportesPagoCorreoService.escanear(
            ClienteFalso([_mensaje(1, "Comprobante de pago", TEXTO_COMPROBANTE)]),
            dt.date(2026, 1, 1),
        )
        return SoportePagoCorreo.objects.get(), mov

    def test_lista_con_cuentas_enmascaradas(self, api_admin, soporte):
        r = api_admin.get(URL)
        assert r.status_code == 200, r.content
        fila = r.json()["results"][0]
        assert fila["cuenta_origen_mascara"].endswith("9-01")
        assert "123-456789" not in str(fila)

    def test_sugerencias_y_vincular(self, api_admin, soporte):
        s, mov = soporte
        sug = api_admin.get(f"{URL}{s.uuid}/sugerencias/")
        assert sug.status_code == 200 and len(sug.json()) == 1
        r = api_admin.post(
            f"{URL}{s.uuid}/vincular/", {"transaccion": str(mov.uuid)}, format="json"
        )
        assert r.status_code == 200, r.content
        s.refresh_from_db()
        assert s.estado == "VINCULADO" and s.transaccion == mov

    def test_ignorar_y_visor_no_escribe(self, api_admin, api_visor, soporte):
        s, _ = soporte
        assert (
            api_visor.post(
                f"{URL}{s.uuid}/estado/", {"estado": "IGNORADO"}, format="json"
            ).status_code
            == 403
        )
        assert (
            api_admin.post(
                f"{URL}{s.uuid}/estado/", {"estado": "IGNORADO"}, format="json"
            ).status_code
            == 200
        )
        s.refresh_from_db()
        assert s.estado == "IGNORADO"

    def test_escanear_sin_buzon_es_422(self, api_admin):
        assert api_admin.post(f"{URL}escanear/", {}, format="json").status_code == 422

    def test_escanear_usa_el_buzon(self, api_admin):
        resumen = {"revisados": 0, "nuevos": 0, "has_more": False}
        with mock.patch.object(
            SoportesPagoCorreoService, "buscar_en_buzon", return_value=resumen
        ) as m:
            r = api_admin.post(f"{URL}escanear/", {"desde": "2026-01-01"}, format="json")
        assert r.status_code == 200 and r.json() == resumen
        assert m.call_args.args[0] == dt.date(2026, 1, 1)


TEXTO_BANCOLOMBIA = """Bancolombia informa que el pago que se detalla a continuacion se encuentra en tramite
 Cliente Pagador: 000000890312749 SEGURIDAD ATLAS LTDA ATLAS SEGURIDAD LTDA
 Beneficiario del Pago: ***********3299 SINTEL TECNOLOGY S
 Fecha del Pago: 2026-05-27
 Referencia: PAGPROV
 Banco Destino: 005895142 BANCO DAVIVIENDA
 Tipo de Cuenta: Ahorros
 Numero de la Cuenta: *************3469
 Valor del Pago: 1,890,128.00
 FST 366 PROGRAMACI 00000000189012800
"""

TEXTO_PSE = """Los siguientes son los datos de tu transaccion:
 Valor:
 $ 1.789.000
 Empresa:
 DIAN - PSE
 Fecha de la transaccion:
 05/01/2026
 CUS:
 2059306656
"""


class TestFormatosReales:
    def test_reporte_de_pago_de_bancolombia_es_un_cobro_de_un_cliente(self):
        clase, _ = soportes_pago.clasificar("Reporte de Pago Realizado: PAB712720", [])
        assert clase == soportes_pago.COMPROBANTE_PAGO
        d = soportes_pago.extraer_datos(
            TEXTO_BANCOLOMBIA, "Reporte de Pago Realizado", "AUBANCOL@BANCOLOMBIA.COM.CO"
        )
        assert d["sentido"] == "ENTRADA"
        assert "ATLAS" in d["pagador"] and d["documento_tercero"] == "890312749"
        assert d["banco"] == "DAVIVIENDA"
        assert d["monto"] == Decimal("1890128.00")
        assert d["fecha_pago"] == dt.date(2026, 5, 27)
        assert d["cuenta_destino"].endswith("3469")
        assert d["facturas"] == "FST366"
        assert "SINTEL" in d["beneficiario"]

    def test_pse_aprobado_es_un_pago_de_la_empresa(self):
        clase, _ = soportes_pago.clasificar("PSE - Transacción Aprobada ✅ CUS 2059306656", [])
        assert clase
        d = soportes_pago.extraer_datos(TEXTO_PSE, "PSE", "serviciopse@achcolombia.com.co")
        assert d["sentido"] == "SALIDA" and d["banco"] == "PSE_ACH"
        assert d["monto"] == Decimal("1789000") and d["fecha_pago"] == dt.date(2026, 1, 5)
        assert d["referencia"] == "2059306656"

    @pytest.mark.parametrize(
        "asunto",
        ["PSE - Transacción Rechazada ❌ CUS 69974442", "Código de verificación PSE 🔐"],
    )
    def test_pse_rechazado_o_codigo_no_son_soportes(self, asunto):
        assert soportes_pago.clasificar(asunto, [])[0] == ""

    def test_pago_recibido_del_proveedor_de_hosting(self):
        d = soportes_pago.extraer_datos(
            "Orden de pago: C2-INV-348995\nPago: COP 52,360.00\nMétodo: Pago En Linea",
            "Pago Recibido",
            "soporte@colombiahosting.com.co",
        )
        assert d["monto"] == Decimal("52360.00")
