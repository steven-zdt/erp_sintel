"""Validacion Siigo vs ERP: solo lectura, empareja por CUFE o numero normalizado, no asume lo no documentado."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from apps.facturas.models import Factura, NotaCredito
from apps.facturas.services.validacion_siigo import (
    COINCIDE,
    DIFERENCIA,
    SOLO_EN_ERP,
    SOLO_EN_SIIGO,
    normalizar_numero,
    registros_desde_documentos,
    validar_contra_siigo,
)
from services.conectores.siigo import ConectorSiigo
from tests.base import SintelTestCase

DESDE, HASTA = date(2026, 3, 1), date(2026, 4, 30)


def _registro(name="FST-354", total=119000, iva=19000, cufe="cufe-1", status="Accepted", **extra):
    base = {
        "_tipo": "FACTURA",
        "id": "s1",
        "name": name,
        "date": "2026-03-10",
        "customer": {"identification": "900111222"},
        "total": total,
        "items": [{"taxes": [{"name": "IVA 19%", "type": "IVA", "value": iva}]}],
        "stamp": {"status": status, "cufe": cufe},
    }
    base.update(extra)
    return base


class ValidacionSiigoTests(SintelTestCase):
    def _factura(self, numero="FST354", total="119000", iva="19000", cufe="cufe-1", **extra):
        datos = dict(
            numero=numero,
            consecutivo=Factura.objects.count() + 1,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza=Factura.Naturaleza.VENTA,
            fecha_emision="2026-03-10T12:00:00Z",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit="9001112221",  # con digito de verificacion
            receptor_razon_social="Cliente SA",
            subtotal=Decimal(total) - Decimal(iva),
            impuestos=Decimal(iva),
            total=Decimal(total),
            cufe=cufe,
        )
        datos.update(extra)
        return Factura.objects.create(**datos)

    def test_normalizar_numero(self):
        assert normalizar_numero("FST-354") == normalizar_numero(" fst 354 ") == "FST354"

    def test_coincide_por_cufe_y_por_numero_normalizado(self):
        self._factura()
        informe = validar_contra_siigo([_registro()], DESDE, HASTA)
        assert informe.sin_diferencias and informe.conteo(COINCIDE) == 1
        # sin CUFE en Siigo se empareja por numero normalizado (FST-354 == FST354)
        sin_cufe = _registro(stamp={"status": "Accepted"})
        assert validar_contra_siigo([sin_cufe], DESDE, HASTA).sin_diferencias

    def test_total_distinto_es_diferencia(self):
        self._factura()
        informe = validar_contra_siigo([_registro(total=120000)], DESDE, HASTA)
        ln = informe.lineas[0]
        assert ln.resultado == DIFERENCIA and "total" in ln.diferencias

    def test_total_neto_de_retenciones_de_siigo_no_es_diferencia(self):
        self._factura()
        reg = _registro(total=119000 - 4000, retentions=[{"name": "ReteFuente", "value": 4000}])
        assert validar_contra_siigo([reg], DESDE, HASTA).sin_diferencias

    def test_iva_fecha_nit_cufe_y_estado(self):
        self._factura()
        reg = _registro(iva=20000, date="2026-03-11", cufe="otro")
        reg["customer"] = {"identification": "800999888"}
        reg["stamp"] = {"status": "Rejected", "cufe": "otro"}
        ln = validar_contra_siigo([reg], DESDE, HASTA).lineas[0]
        # el CUFE distinto impide emparejar por CUFE; empareja por numero y lo reporta
        assert set(ln.diferencias) == {"cufe", "fecha", "nit_cliente", "iva", "estado_dian"}

    def test_estado_desconocido_se_informa_sin_asumir(self):
        self._factura()
        ln = validar_contra_siigo([_registro(status="Pending")], DESDE, HASTA).lineas[0]
        assert ln.diferencias == ["estado_dian_revisar"]

    def test_solo_en_siigo_y_solo_en_erp(self):
        self._factura(numero="FST355", cufe="cufe-erp")
        informe = validar_contra_siigo([_registro(name="FST-999", cufe="cufe-x")], DESDE, HASTA)
        assert informe.conteo(SOLO_EN_SIIGO, "FACTURA") == 1
        assert informe.conteo(SOLO_EN_ERP, "FACTURA") == 1

    def test_un_borrador_del_erp_no_cuenta_como_faltante(self):
        self._factura(estado="BORRADOR", cufe=None)
        assert validar_contra_siigo([], DESDE, HASTA).conteo(SOLO_EN_ERP) == 0

    def test_nota_credito_compara_factura_afectada(self):
        factura = self._factura(estado="ANULADA")
        NotaCredito.objects.create(
            factura=factura,
            numero="NC138",
            cude="cude-1",
            fecha_emision="2026-03-20T12:00:00Z",
            total=Decimal("119000"),
            impuestos=Decimal("19000"),
            ref_factura_numero="FST354",
        )
        nc = {
            "_tipo": "NOTA_CREDITO",
            "name": "NC-138",
            "date": "2026-03-20",
            "customer": {"identification": "900111222"},
            "total": 119000,
            "invoice": {"name": "FST-354"},
            "items": [{"taxes": [{"name": "IVA", "type": "IVA", "value": 19000}]}],
            "stamp": {"status": "Accepted", "cude": "cude-1"},
        }
        notas = [
            ln
            for ln in validar_contra_siigo([nc], DESDE, HASTA).lineas
            if ln.tipo == "NOTA_CREDITO"
        ]
        assert [ln.resultado for ln in notas] == [COINCIDE]
        nc["invoice"] = {"name": "FST-400"}
        notas = [
            ln
            for ln in validar_contra_siigo([nc], DESDE, HASTA).lineas
            if ln.tipo == "NOTA_CREDITO"
        ]
        assert notas[0].diferencias == ["factura_afectada"]

    def test_avisa_de_notas_debito_y_de_siigo_vacio(self):
        informe = validar_contra_siigo([], DESDE, HASTA)
        assert any("debito" in a for a in informe.avisos)
        assert any("no devolvio documentos" in a for a in informe.avisos)

    def test_registros_desde_documentos_del_conector(self):
        doc = ConectorSiigo._documento(_registro(), "FACTURA")
        registros = registros_desde_documentos([doc])
        assert registros[0]["_tipo"] == "FACTURA" and registros[0]["name"] == "FST-354"

    def test_no_modifica_el_erp(self):
        f = self._factura()
        validar_contra_siigo([_registro(total=1)], DESDE, HASTA)
        f.refresh_from_db()
        assert f.total == Decimal("119000.00") and Factura.objects.count() == 1
