"""
Regresiones de la pasada de flujos de Bancos:

- B-01: editar una cuenta no puede repetir el numero de otra.
- B-02: `page_size` invalido en los search-* no revienta (antes 500 con texto o negativo).
- B-03: `confianza` de una aplicacion entre 0 y 1.
- B-04: no se carga un extracto en una cuenta inactiva.
- B-05: `forzar="false"` (multipart) no cuenta como verdadero al reprocesar.
"""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria

BAN = "/api/v1/bancos/"


@pytest.fixture
def cuenta(db):
    return CuentaBancaria.objects.create(nombre="C1", banco="B", tipo="AHORROS", numero="REG-1")


@pytest.mark.django_db
class TestCuentas:
    def test_editar_numero_duplicado_es_rechazado(self, api_admin, cuenta):
        CuentaBancaria.objects.create(nombre="C2", banco="B", tipo="AHORROS", numero="REG-2")
        resp = api_admin.patch(f"{BAN}cuentas/{cuenta.uuid}/", {"numero": "REG-2"}, format="json")
        assert resp.status_code == 422, resp.content
        cuenta.refresh_from_db()
        assert cuenta.numero == "REG-1"

    def test_editar_con_su_propio_numero_es_valido(self, api_admin, cuenta):
        resp = api_admin.patch(
            f"{BAN}cuentas/{cuenta.uuid}/", {"numero": "REG-1", "nombre": "Nueva"}, format="json"
        )
        assert resp.status_code == 200, resp.content


@pytest.mark.django_db
class TestBusquedasPageSize:
    @pytest.mark.parametrize("ruta", ["search-facturas", "search-proveedores", "search-clientes"])
    @pytest.mark.parametrize("valor", ["abc", "-5", "0", "1e3"])
    def test_page_size_invalido_no_da_500(self, api_admin, ruta, valor):
        resp = api_admin.get(f"{BAN}transacciones/{ruta}/?page_size={valor}")
        assert resp.status_code == 200, resp.content


@pytest.mark.django_db
class TestExtractos:
    def test_extracto_en_cuenta_inactiva_es_rechazado(self, api_admin, cuenta):
        cuenta.activo = False
        cuenta.save()
        resp = api_admin.post(
            f"{BAN}extractos/",
            {"cuenta": str(cuenta.uuid), "mes": 1, "anio": 2026},
            format="json",
        )
        assert resp.status_code == 422, resp.content
        assert not ExtractoBancario.objects.exists()

    def test_forzar_false_como_texto_no_reprocesa(self, api_admin, cuenta):
        extracto = ExtractoBancario.objects.create(cuenta=cuenta, mes=1, anio=2026)
        extracto.archivo_s3.save(
            "m.csv",
            SimpleUploadedFile(
                "m.csv",
                b"FECHA;DESCRIPCION;VALOR;SALDO\n05/01/2026;Base;100,00;100,00\n",
            ),
        )
        TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha="2026-01-05",
            descripcion="Base",
            valor=100,
            saldo=100,
            conciliado=True,
        )
        resp = api_admin.post(f"{BAN}extractos/{extracto.uuid}/procesar/", {"forzar": "false"})
        assert resp.status_code == 422, resp.content
        assert TransaccionBancaria.objects.filter(extracto=extracto, conciliado=True).count() == 1


@pytest.mark.django_db
class TestAplicacionConfianza:
    @pytest.fixture
    def tx(self, cuenta):
        extracto = ExtractoBancario.objects.create(cuenta=cuenta, mes=1, anio=2026)
        return TransaccionBancaria.objects.create(
            extracto=extracto, fecha="2026-01-05", descripcion="x", valor=1000, saldo=1000
        )

    @pytest.mark.parametrize("confianza", ["5", "-0.1", "1.0001"])
    def test_confianza_fuera_de_rango(self, api_admin, tx, confianza):
        resp = api_admin.post(
            f"{BAN}transacciones/{tx.uuid}/aplicaciones/",
            {"tipo_referencia": "OTRO", "monto_aplicado": "10", "confianza": confianza},
            format="json",
        )
        assert resp.status_code in (400, 422), resp.content

    def test_confianza_valida(self, api_admin, tx):
        resp = api_admin.post(
            f"{BAN}transacciones/{tx.uuid}/aplicaciones/",
            {
                "tipo_referencia": "OTRO",
                "monto_aplicado": "10",
                "confianza": "0.85",
                "origen_matching": "SUGERIDO",
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
