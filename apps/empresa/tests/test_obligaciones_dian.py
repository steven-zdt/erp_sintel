"""
Obligaciones DIAN derivadas de las responsabilidades del RUT (solo formularios e impuestos a declarar, sin IVA).
"""

from datetime import date

import pytest

from apps.contabilidad.models import PeriodoContable
from apps.empresa.services.obligaciones_dian import obligaciones_dian, periodo_a_declarar

URL = "/api/v1/empresas/obligaciones-dian/"
RUT_SINTEL = "07,09,14,42,47,48,52,55"


@pytest.fixture
def empresa_simple(empresa):
    empresa.nit = "901123299"
    empresa.dv = "1"
    empresa.regimen_tributario = "SIMPLE"
    empresa.responsabilidades_rut = RUT_SINTEL
    empresa.save()
    return empresa


class TestPeriodoADeclarar:
    def test_mensual_es_el_mes_anterior(self):
        assert periodo_a_declarar("MENSUAL", date(2026, 10, 27))["etiqueta"] == "2026-09"
        assert periodo_a_declarar("MENSUAL", date(2026, 1, 5))["etiqueta"] == "2025-12"

    def test_bimestral_es_el_ultimo_bimestre_terminado(self):
        # en octubre va el bimestre sep-oct (B5): el ultimo terminado es B4
        p = periodo_a_declarar("BIMESTRAL", date(2026, 10, 27))
        assert p["etiqueta"] == "2026-B4 (jul-ago)"
        assert p["meses"] == ["2026-07", "2026-08"]
        assert periodo_a_declarar("BIMESTRAL", date(2026, 2, 3))["etiqueta"] == "2025-B6 (nov-dic)"

    def test_anual_y_sin_periodo(self):
        assert periodo_a_declarar("ANUAL", date(2026, 10, 27))["etiqueta"] == "2025"
        assert periodo_a_declarar("EVENTO", date(2026, 10, 27)) is None
        assert periodo_a_declarar("CONTINUA", date(2026, 10, 27)) is None


@pytest.mark.django_db
class TestObligacionesDian:
    def test_sintel_simple_sin_iva(self, empresa_simple):
        r = obligaciones_dian(empresa_simple, hoy=date(2026, 10, 27))

        formularios = [o["formulario"] for o in r["obligaciones"]]
        assert formularios == [
            "F-350",
            "F-2593",
            "F-260",
            "EXOGENA",
            "RUB",
            "FACT-ELECTRONICA",
            "CONTABILIDAD",
        ]
        assert "F-110" not in formularios  # Simple y renta ordinaria son excluyentes
        assert "F-300" not in formularios
        assert set(r["excluidas"]) == {"48"}
        assert r["sin_regla"] == []
        assert r["nit"] == "901123299-1"
        assert r["ultimo_digito_nit"] == "9"
        assert all(o["vencimiento"] is None for o in r["obligaciones"])

    def test_f2593_lista_los_bimestres_presentados_y_pendientes(self, empresa_simple):
        from apps.empresa.models import DeclaracionDian

        for periodo in (1, 2):
            DeclaracionDian.objects.create(
                empresa=empresa_simple,
                formulario="F-2593",
                anio=2025,
                periodo=periodo,
                numero_formulario=f"2593-2025-{periodo}",
                tarifa="2.00",
                valores={},
                archivo=f"declaraciones/2025-{periodo}.pdf",
                sha256=f"{periodo}".ljust(64, "0"),
            )

        r = obligaciones_dian(empresa_simple, hoy=date(2026, 10, 27))
        h = next(o for o in r["obligaciones"] if o["formulario"] == "F-2593")["historial"]

        # desde 2025-B1 (primer F-2593 cargado) hasta 2026-B4 (ultimo bimestre terminado)
        assert [(b["anio"], b["bimestre"]) for b in h["bimestres"]][0] == (2025, 1)
        assert [(b["anio"], b["bimestre"]) for b in h["bimestres"]][-1] == (2026, 4)
        assert len(h["bimestres"]) == 10
        assert [b["estado"] for b in h["bimestres"][:3]] == [
            "PRESENTADO",
            "PRESENTADO",
            "PENDIENTE",
        ]
        assert h["bimestres"][0]["numero_formulario"] == "2593-2025-1"
        assert h["pendientes"] == 8
        assert h["ultima_tarifa"] == "2.00"
        otras = [o for o in r["obligaciones"] if o["formulario"] != "F-2593"]
        assert all(o["historial"] is None for o in otras)

    def test_f2593_sin_formularios_cargados_arranca_en_el_anio_actual(self, empresa_simple):
        r = obligaciones_dian(empresa_simple, hoy=date(2026, 10, 27))
        h = next(o for o in r["obligaciones"] if o["formulario"] == "F-2593")["historial"]
        assert [b["etiqueta"] for b in h["bimestres"]] == [
            "2026-B1 (ene-feb)",
            "2026-B2 (mar-abr)",
            "2026-B3 (may-jun)",
            "2026-B4 (jul-ago)",
        ]
        assert h["pendientes"] == 4 and h["ultima_tarifa"] is None

    def test_estado_de_la_contabilidad_del_f350(self, empresa_simple):
        PeriodoContable.objects.create(
            periodo="2026-09", fecha_inicio="2026-09-01", fecha_fin="2026-09-30", estado="CERRADO"
        )

        f350 = obligaciones_dian(empresa_simple, hoy=date(2026, 10, 27))["obligaciones"][0]

        assert f350["periodo_a_declarar"] == "2026-09"
        assert f350["contabilidad"]["periodos_contables_sin_cerrar"] == []
        # sin PUC sembrado en la BD de prueba
        assert f350["contabilidad"]["cuentas_faltantes"] == ["2365", "2367"]
        assert f350["contabilidad"]["listo"] is False

    def test_periodo_abierto_o_inexistente_no_esta_listo(self, empresa_simple):
        f350 = obligaciones_dian(empresa_simple, hoy=date(2026, 10, 27))["obligaciones"][0]

        assert f350["contabilidad"]["periodos_contables_sin_cerrar"] == ["2026-09"]

    def test_regimen_ordinario_con_renta_declara_f110(self, empresa):
        empresa.regimen_tributario = "ORDINARIO"
        empresa.responsabilidades_rut = "05,07"
        empresa.save()

        formularios = [o["formulario"] for o in obligaciones_dian(empresa)["obligaciones"]]

        assert formularios == ["F-350", "F-110"]

    def test_responsabilidad_desconocida_queda_en_sin_regla(self, empresa):
        empresa.responsabilidades_rut = "07,99"
        empresa.save()

        assert obligaciones_dian(empresa)["sin_regla"] == ["99"]

    def test_endpoint(self, api_admin, api_visor, empresa_simple):
        resp = api_admin.get(URL)
        assert resp.status_code == 200, resp.content
        assert resp.json()["obligaciones"][0]["formulario"] == "F-350"
        assert api_visor.get(URL).status_code == 200  # solo lectura, sin datos sensibles


@pytest.mark.django_db
def test_el_modulo_dian_del_sidebar_aparece_segun_el_rol(
    client, empresa_simple, usuario_admin, usuario_operador, usuario_visor
):
    pagina = {}
    for nombre, usuario in (
        ("admin", usuario_admin),
        ("operador", usuario_operador),
        ("visor", usuario_visor),
    ):
        client.force_login(usuario)
        pagina[nombre] = client.get("/").content.decode()
    assert 'data-tab="dian"' in pagina["admin"] and "data-dian-modulo" in pagina["admin"]
    assert 'data-dian-admin="1"' in pagina["admin"] and "dian-pane-muisca" in pagina["admin"]
    assert (
        'data-tab="dian"' in pagina["operador"] and 'data-dian-admin="1"' not in pagina["operador"]
    )
    assert 'data-tab="dian"' not in pagina["visor"] and "data-dian-modulo" not in pagina["visor"]
