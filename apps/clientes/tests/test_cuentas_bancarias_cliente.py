"""Cuentas bancarias del cliente: alta junto con el cliente, edicion y aprendizaje desde soportes de pago."""

from apps.bancos.models import SoportePagoCorreo
from apps.clientes.models import Cliente, ClienteCuentaBancaria
from tests.base import APITestCase

URL = "/api/v1/clientes/"


def _cuerpo(documento="900700600", **extra):
    return {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "numero_documento": documento,
        "razon_social": "Cliente Con Cuentas",
        "regimen_tributario": "NO_RESP",
        "email": "c@cuentas.co",
        "contactos": [],
        **extra,
    }


class CuentasBancariasClienteTests(APITestCase):
    def _crear(self, cuentas):
        return self.tpost(URL, _cuerpo(cuentas_bancarias=cuentas))

    def test_alta_del_cliente_con_sus_cuentas(self):
        r = self._crear(
            [
                {
                    "banco": "Bancolombia",
                    "tipo_cuenta": "AHORROS",
                    "numero_cuenta": "123-456789-01",
                },
                {
                    "banco": "Davivienda",
                    "tipo_cuenta": "CORRIENTE",
                    "numero_cuenta": "0070012345",
                    "titular": "Rep",
                },
                {"banco": "", "numero_cuenta": ""},  # fila vacia del formulario: se ignora
            ]
        )
        assert r.status_code == 201, r.content
        cliente = Cliente.objects.get(numero_documento="900700600")
        assert cliente.cuentas_bancarias.count() == 2
        assert (
            cliente.cuentas_bancarias.get(banco="Bancolombia").numero_cuenta_normalizado
            == "12345678901"
        )
        # la lectura devuelve el numero enmascarado
        cuentas = r.json()["cuentas"]
        assert {c["banco"] for c in cuentas} == {"Bancolombia", "Davivienda"}
        assert all("123456" not in c["numero_cuenta_mascara"] for c in cuentas)

    def test_cuenta_incompleta_se_rechaza_con_mensaje(self):
        r = self._crear(
            [{"banco": "Bancolombia", "tipo_cuenta": "CHEQUES", "numero_cuenta": "123"}]
        )
        assert r.status_code == 400, r.content
        mensajes = " ".join(r.json()["cuentas_bancarias"])
        assert "tipo" in mensajes and "6 digitos" in mensajes
        assert not Cliente.objects.filter(numero_documento="900700600").exists()

    def test_numero_repetido_en_otro_cliente_se_rechaza(self):
        assert (
            self._crear(
                [{"banco": "A", "tipo_cuenta": "AHORROS", "numero_cuenta": "111222333"}]
            ).status_code
            == 201
        )
        r = self.tpost(
            URL,
            _cuerpo(
                "900700601",
                cuentas_bancarias=[
                    {"banco": "B", "tipo_cuenta": "AHORROS", "numero_cuenta": "111 222 333"}
                ],
            ),
        )
        assert r.status_code == 400, r.content

    def test_editar_reemplaza_la_lista(self):
        r = self._crear(
            [
                {"banco": "A", "tipo_cuenta": "AHORROS", "numero_cuenta": "111222333"},
                {"banco": "B", "tipo_cuenta": "AHORROS", "numero_cuenta": "444555666"},
            ]
        )
        uuid_cliente = r.json()["uuid"]
        conservar = ClienteCuentaBancaria.objects.get(numero_cuenta_normalizado="111222333")
        r = self.tpatch(
            f"{URL}{uuid_cliente}/",
            {
                "contactos": [],
                "cuentas_bancarias": [
                    {
                        "uuid": str(conservar.uuid),
                        "banco": "A2",
                        "tipo_cuenta": "CORRIENTE",
                        "numero_cuenta": "111222333",
                    },
                    {"banco": "C", "tipo_cuenta": "AHORROS", "numero_cuenta": "777888999"},
                ],
            },
        )
        assert r.status_code == 200, r.content
        numeros = set(
            ClienteCuentaBancaria.objects.values_list("numero_cuenta_normalizado", flat=True)
        )
        assert numeros == {"111222333", "777888999"}
        conservar.refresh_from_db()
        assert conservar.banco == "A2" and conservar.tipo_cuenta == "CORRIENTE"

    def test_patch_sin_cuentas_no_las_toca(self):
        r = self._crear([{"banco": "A", "tipo_cuenta": "AHORROS", "numero_cuenta": "111222333"}])
        self.tpatch(f"{URL}{r.json()['uuid']}/", {"telefono": "3000000000"})
        assert ClienteCuentaBancaria.objects.count() == 1


class AprenderCuentasTests(APITestCase):
    URL = "/api/v1/bancos/soportes-pago/aprender-cuentas/"

    def _soporte(self, texto, cuenta="555-123456-78"):
        return SoportePagoCorreo.objects.create(
            sha256=f"x{SoportePagoCorreo.objects.count()}",
            clase="COMPROBANTE_PAGO",
            sentido="ENTRADA",
            cuenta_origen=cuenta,
            documento_tercero="890312749",
            pagador="SEGURIDAD ATLAS LTDA",
            texto_resumen=texto,
        )

    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="890312749",
            razon_social="SEGURIDAD ATLAS LTDA",
            regimen_tributario="ORDINARIO",
            activo=True,
        )

    def test_registra_la_cuenta_solo_si_el_soporte_la_trae_completa(self):
        self._soporte("Banco origen: Bancolombia\nCuenta origen ahorros 555-123456-78")
        r = self.tpost(self.URL, {"modo": "aplicar"})
        assert r.status_code == 200, r.content
        assert r.json()["creadas"] == 1
        cuenta = self.cliente.cuentas_bancarias.get()
        assert (cuenta.banco, cuenta.tipo_cuenta) == ("Bancolombia", "AHORROS")
        assert "55512345678" not in str(r.json()["propuestas"])
        # una segunda vez no duplica
        assert self.tpost(self.URL, {"modo": "aplicar"}).json()["creadas"] == 0

    def test_lo_incompleto_se_informa_y_no_se_inventa(self):
        self._soporte("sin banco ni tipo", cuenta="****3469")
        r = self.tpost(self.URL, {"modo": "aplicar"})
        assert r.json()["creadas"] == 0 and ClienteCuentaBancaria.objects.count() == 0
        (p,) = r.json()["propuestas"]
        assert p["estado"] == "INCOMPLETA" and len(p["faltan"]) == 3
