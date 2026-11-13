"""Detalle por factura del correo (cuerpo, asunto, PDF): lectura, indexacion y segundo filtro del motor."""

import datetime as dt
import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest import mock

import pytest

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_pagos_service import (
    DETALLE_CON_DIFERENCIAS,
    DETALLE_CONSISTENTE,
    MOTIVO_VARIAS_FACTURAS,
    RESUELTO_CON_SOPORTE,
    REVISION_MANUAL,
    CorrelacionExtractoPrimeroService,
)
from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService
from apps.bancos.tests.test_soportes_pago_correo import TEXTO_COMPROBANTE, ClienteFalso, _mensaje
from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from services.maildigester.soportes_pago import detalle_facturas
from tests.base import SintelTestCase

# Reporte de egreso tal como llega (cada celda en su linea; el valor pagado va antes de la factura).
FORTOX = " \n ".join(
    [
        "Razon Social",
        "Nit",
        "Banco",
        "#Egreso",
        "Fecha Egreso",
        "Valor Pagado",
        "#Factura",
        "Valor Factura",
        "SINTEL TECNOLOGY SAS",
        "901123299",
        "23-01-2026",
        "952,000",
        "FST344",
        "800,000 19.00",
        "152,000",
        "SINTEL TECNOLOGY SAS",
        "23-01-2026",
        "3,202,128",
        "FV338",
        "2,690,864 19.00",
        "Total Egreso",
        "4,154,128",
    ]
)


class TestLecturaDelDetalle:
    def test_reporte_de_egreso_valor_pagado_antes_de_la_factura(self):
        assert detalle_facturas("Pago Fortox", FORTOX) == [
            {"numero": "FST344", "valor": "952000.00", "fuente": "cuerpo"},
            {"numero": "FV338", "valor": "3202128.00", "fuente": "cuerpo"},
        ]

    def test_el_hilo_citado_no_cuenta(self):
        cuerpo = "\n".join(
            [
                "Se realizo el pago, abono a la siguiente factura:",
                "[cid:image003.png]",
                "De: ceo@sintel.test <ceo@sintel.test> Enviado el: viernes, 30 de octubre",
                "saldo pendiente de la factura FST 38.",
            ]
        )
        assert detalle_facturas("SOPORTE PAGO ABONO FACTURA", cuerpo) == []

    def test_factura_y_valor_en_la_misma_linea(self):
        d = detalle_facturas(
            "Pago facturas",
            "Buenas tardes, adjunto el pago:\nFST381 $ 3.500.000\nfst-383 por 500.000,00\nGracias",
        )
        assert d == [
            {"numero": "FST381", "valor": "3500000.00", "fuente": "cuerpo"},
            {"numero": "FST383", "valor": "500000.00", "fuente": "cuerpo"},
        ]

    def test_sin_valor_no_se_inventa_reparto(self):
        d = detalle_facturas("Pago facturas FST385 y FST386")
        assert [x["valor"] for x in d] == [None, None]
        assert [x["numero"] for x in d] == ["FST385", "FST386"]

    def test_factura_sin_prefijo_y_nit_no_es_valor(self):
        d = detalle_facturas("", "Factura No. 390 NIT 860.066.946\nfactura 392 $ 4.737.333")
        assert d == [
            {"numero": "390", "valor": None, "fuente": "cuerpo"},
            {"numero": "392", "valor": "4737333.00", "fuente": "cuerpo"},
        ]

    def test_misma_factura_con_y_sin_prefijo_es_una(self):
        d = detalle_facturas("ABONO FACTURA 381", "FST381 $ 1.000.000")
        assert d == [{"numero": "FST381", "valor": "1000000.00", "fuente": "cuerpo"}]


@pytest.mark.django_db
def test_indexacion_guarda_el_cuerpo_aunque_haya_pdf():
    mensaje = _mensaje(
        7,
        "Soporte de pago",
        "Buen dia, este pago corresponde a:\nFST381 $ 6.900.000\nFST383 $ 5.000.000",
        adjuntos=[
            {"filename": "soporte.pdf", "content": b"%PDF-falso", "content_type": "application/pdf"}
        ],
    )
    with mock.patch(
        "apps.bancos.services.soportes_correo_service.extraer_texto", return_value=TEXTO_COMPROBANTE
    ):
        SoportesPagoCorreoService.escanear(ClienteFalso([mensaje]), dt.date(2026, 1, 1))
    s = SoportePagoCorreo.objects.get()
    assert s.monto == Decimal("11900000.00")  # el valor sale del PDF
    assert "FST381" in s.cuerpo_correo
    assert s.detalle_facturas == [
        {"numero": "FST381", "valor": "6900000.00", "fuente": "cuerpo"},
        {"numero": "FST383", "valor": "5000000.00", "fuente": "cuerpo"},
    ]
    assert s.facturas_referidas == "FST381, FST383"


class SegundoFiltroTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaBancaria.objects.create(
            nombre="Principal", banco="DAVIVIENDA", tipo="AHORROS", numero="0000003469"
        )
        self.extracto = ExtractoBancario.objects.create(
            cuenta=self.cuenta, mes=5, anio=2026, saldo_inicial=0, saldo_final=0
        )
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900860947",
            razon_social="Focus electronic security sistem S.A.S",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self._n = 0

    def _cartera(self, numero, total):
        self._n += 1
        factura = Factura.objects.create(
            numero=numero,
            consecutivo=self._n,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-05-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            subtotal=Decimal(total),
            total=Decimal(total),
        )
        return Cartera.objects.create(
            cliente=self.cliente,
            numero_factura=numero,
            factura_uuid=factura.uuid,
            fecha_emision=date(2026, 5, 1),
            fecha_vencimiento=date(2026, 6, 1),
            valor_total=Decimal(total),
        )

    def _escenario(self, detalle, monto="1000000.00"):
        self._cartera("FST381", "600000.00")
        self._cartera("FST382", "400000.00")
        self._cartera("FST383", "700000.00")
        tx = TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, 20),
            descripcion="PAGO INTERBANC FOCUS ELECTRONI",
            valor=Decimal(monto),
            saldo=Decimal("0"),
        )
        self._n += 1
        SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(str(detalle).encode()).hexdigest(),
            clase="COMPROBANTE_PAGO",
            remitente="tesoreria@cliente.test",
            asunto="SOPORTE PAGO",
            recibido_en=datetime(2026, 5, 21, tzinfo=UTC),
            nombre_adjunto="c.pdf",
            sentido="ENTRADA",
            message_uid=3000 + self._n,
            monto=Decimal(monto),
            fecha_pago=date(2026, 5, 20),
            cuenta_bancaria=self.cuenta,
            documento_tercero="900860947",
            detalle_facturas=detalle,
        )
        return tx

    def _fila(self):
        return CorrelacionExtractoPrimeroService.simular()["movimientos"][0]

    def test_detalle_del_correo_cuadra_y_define_el_reparto(self):
        # Por saldos el extracto no decide (FST381+FST382 y otras sumas posibles); el correo lo dice.
        self._escenario(
            [
                {"numero": "FST383", "valor": "700000.00", "fuente": "cuerpo"},
                {"numero": "FST381", "valor": "300000.00", "fuente": "cuerpo"},
            ]
        )
        fila = self._fila()
        self.assertEqual(fila["validacion_correo"]["resultado"], DETALLE_CONSISTENTE)
        self.assertEqual(fila["estado"], RESUELTO_CON_SOPORTE)
        reparto = {a["numero"]: a["monto"] for a in fila["lectura_con_soporte"]["asignaciones"]}
        self.assertEqual(reparto, {"FST383": "700000.00", "FST381": "300000.00"})

    def test_detalle_que_no_suma_el_movimiento_queda_para_revision(self):
        self._escenario(
            [
                {"numero": "FST381", "valor": "600000.00", "fuente": "cuerpo"},
                {"numero": "FST382", "valor": "390000.00", "fuente": "cuerpo"},
            ]
        )
        fila = self._fila()
        v = fila["validacion_correo"]
        self.assertEqual(v["resultado"], DETALLE_CON_DIFERENCIAS)
        self.assertEqual(v["diferencia_con_movimiento"], "10000.00")
        self.assertEqual(fila["estado"], REVISION_MANUAL)

    def test_factura_de_otro_cliente_no_registrada_o_mayor_al_saldo_se_senala(self):
        Factura.objects.create(
            numero="FST777",
            consecutivo=777,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-05-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit="800111222",
            receptor_razon_social="Otro cliente SAS",
            subtotal=Decimal("100000.00"),
            total=Decimal("100000.00"),
        )
        self._escenario(
            [
                {"numero": "FST777", "valor": "100000.00", "fuente": "cuerpo"},
                {"numero": "FST999", "valor": "100000.00", "fuente": "cuerpo"},
                {"numero": "FST381", "valor": "800000.00", "fuente": "cuerpo"},
            ]
        )
        estados = {
            f["numero_correo"]: f["estado"] for f in self._fila()["validacion_correo"]["facturas"]
        }
        self.assertEqual(
            estados,
            {
                "FST777": "NO_ES_DEL_CLIENTE",
                "FST999": "NO_REGISTRADA_EN_ERP",
                "FST381": "VALOR_MAYOR_AL_SALDO",
            },
        )

    def test_cliente_por_el_dominio_del_remitente(self):
        from apps.bancos.services.emparejamiento_service import _clientes_activos

        def soporte(remitente):
            return SoportePagoCorreo(remitente=remitente)

        clientes = _clientes_activos()
        por = CorrelacionExtractoPrimeroService._cliente_por_remitente
        self.assertEqual(por(soporte("Ana <ana@focuselectronic.com.co>"), clientes), self.cliente)
        self.assertIsNone(por(soporte("ana@gmail.com"), clientes))
        self.assertIsNone(por(soporte("alertas@bancolombia.com.co"), clientes))

    def test_unica_factura_citada_sin_valor_toma_el_valor_del_soporte(self):
        self._escenario(
            [{"numero": "FST383", "valor": None, "fuente": "cuerpo"}], monto="500000.00"
        )
        fila = self._fila()
        v = fila["validacion_correo"]
        self.assertEqual(v["resultado"], DETALLE_CONSISTENTE)
        self.assertEqual(v["facturas"][0]["estado"], "ABONO_PARCIAL")
        self.assertEqual(fila["estado"], RESUELTO_CON_SOPORTE)

    def test_factura_anterior_al_corte_no_se_aplica(self):
        Factura.objects.create(
            numero="FE331",
            consecutivo=900,
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2025-11-01T00:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit=self.cliente.numero_documento,
            receptor_razon_social=self.cliente.razon_social,
            cliente_uuid=self.cliente.uuid,
            subtotal=Decimal("1000000.00"),
            total=Decimal("1000000.00"),
        )
        self._escenario([{"numero": "FE331", "valor": "1000000.00", "fuente": "cuerpo"}])
        fila = self._fila()
        self.assertEqual(fila["validacion_correo"]["facturas"][0]["estado"], "ANTERIOR_AL_CORTE")
        self.assertEqual(fila["validacion_correo"]["diferencia_con_movimiento"], "0.00")
        # explicado al peso, pero sin Cartera donde aplicarlo
        self.assertEqual(fila["estado"], "EXPLICADO_FUERA_DE_CARTERA")
        self.assertIn("saldo inicial", fila["observacion"])

    def test_soporte_sin_valor_total_se_explica_por_la_suma_del_detalle(self):
        # Reporte de egreso sin "valor" legible: los valores por factura suman el abono exacto.
        self._cartera("FST344", "952000.00")
        self._cartera("FV338", "3202128.00")
        TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, 23),
            descripcion="PAGO INTERBANC GRANCOLOMBIANA",
            valor=Decimal("4154128.00"),
            saldo=Decimal("0"),
        )
        SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(b"fortox").hexdigest(),
            clase="SOPORTE_PAGO",
            remitente="pagos@fortox.test",
            asunto="Pago Fortox Tecnologia",
            recibido_en=datetime(2026, 5, 23, tzinfo=UTC),
            message_uid=4001,
            fecha_pago=date(2026, 5, 23),
            detalle_facturas=detalle_facturas("Pago Fortox", FORTOX),
        )
        fila = self._fila()
        self.assertEqual(fila["soporte"]["senales"][0]["codigo"], "DETALLE_SUMA")
        self.assertEqual(fila["lectura_con_soporte"]["cliente"]["documento"], "900860947")
        self.assertEqual(fila["estado"], RESUELTO_CON_SOPORTE)

    def test_varias_facturas_por_saldos_sin_detalle_del_correo_no_se_resuelve(self):
        self._cartera("FST381", "600000.00")
        self._cartera("FST382", "400000.00")
        TransaccionBancaria.objects.create(
            extracto=self.extracto,
            fecha=date(2026, 5, 20),
            descripcion="PAGO INTERBANC FOCUS ELECTRONI",
            valor=Decimal("1000000.00"),
            saldo=Decimal("0"),
        )
        SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(b"sin-detalle").hexdigest(),
            clase="COMPROBANTE_PAGO",
            remitente="tesoreria@cliente.test",
            asunto="SOPORTE PAGO",
            recibido_en=datetime(2026, 5, 21, tzinfo=UTC),
            nombre_adjunto="c.pdf",
            sentido="ENTRADA",
            message_uid=3999,
            monto=Decimal("1000000.00"),
            fecha_pago=date(2026, 5, 20),
            cuenta_bancaria=self.cuenta,
        )
        fila = self._fila()
        self.assertEqual(fila["motivo_buzon"], MOTIVO_VARIAS_FACTURAS)
        self.assertEqual(fila["estado"], REVISION_MANUAL)
        self.assertIn("no dice a cuales", fila["observacion"])


@pytest.mark.django_db
def test_relectura_del_buzon_completa_solo_el_detalle():
    viejo = SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(b"viejo").hexdigest(),
        clase="SOPORTE_PAGO",
        remitente="tesoreria@cliente.test",
        asunto="SOPORTE PAGO 30 OCTUBRE ABONO FACTURA",
        recibido_en=datetime(2026, 10, 30, tzinfo=UTC),
        nombre_adjunto="soporte.pdf",
        sentido="ENTRADA",
        message_uid=55,
        monto=Decimal("4000000.00"),
        texto_resumen="Pago a Proveedores $4,000,000.00",
        estado="VINCULADO",
    )
    otro_uid = SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(b"otro").hexdigest(),
        clase="SOPORTE_PAGO",
        asunto="Asunto original",
        nombre_adjunto="x.pdf",
        message_uid=56,
    )
    correos = ClienteFalso(
        [
            _mensaje(55, "SOPORTE PAGO 30 OCTUBRE ABONO FACTURA", "Abono a la FST381 $ 4.000.000"),
            _mensaje(56, "Otro correo distinto", "FST999 $ 1"),
        ]
    )
    r = SoportesPagoCorreoService.completar_detalle(correos, [viejo, otro_uid])
    assert (r["actualizados"], r["no_coincide"]) == (1, 1)
    viejo.refresh_from_db()
    assert viejo.detalle_facturas == [
        {"numero": "FST381", "valor": "4000000.00", "fuente": "cuerpo"}
    ]
    assert viejo.facturas_referidas == "FST381" and "FST381" in viejo.cuerpo_correo
    assert (viejo.estado, viejo.monto) == ("VINCULADO", Decimal("4000000.00"))
    otro_uid.refresh_from_db()
    assert otro_uid.cuerpo_correo == "" and otro_uid.detalle_facturas == []
    again = SoportesPagoCorreoService.completar_detalle(correos, [viejo])
    assert again["sin_cambio"] == 1
