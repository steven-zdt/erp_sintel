"""
Fase 2 del conector DIAN: conciliacion de un lote importado contra el ERP, SOLO LECTURA.
Casos del plan (seccion 8): identico, repetido, parcial, total distinto, CUFE conflictivo, roles y sin efectos.
"""

import hashlib
from datetime import date
from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable
from apps.empresa.models import Sede
from apps.facturas.models import (
    ConciliacionDian,
    ConciliacionDianLinea,
    Factura,
    FacturaImportBatch,
    FacturaImportRow,
)
from apps.facturas.services.conciliacion_dian_service import ConciliacionDianService

NIT = "901123299"
CUFE_A = "a1" * 48
CUFE_B = "b2" * 48
CUFE_C = "c3" * 48
E = ConciliacionDianLinea.Estado


@pytest.fixture
def sintel(empresa):
    empresa.nit, empresa.dv = NIT, "1"
    empresa.save()
    return empresa


@pytest.fixture
def sede(db):
    return Sede.objects.create(nombre="Sede conciliacion")


def _factura(
    sede, n, cufe, *, total="119000", emisor="900111222", fecha="2025-07-15T15:00:00Z", **extra
):
    return Factura.objects.create(
        sede=sede,
        numero=f"CP-{n}",
        prefijo="CP",
        consecutivo=n,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza=extra.pop("naturaleza", "COMPRA"),
        source_system=extra.pop("source_system", Factura.SourceSystem.OTRO_FACTURADOR),
        fecha_emision=fecha,
        emisor_nit=emisor,
        emisor_razon_social="PROVEEDOR",
        receptor_nit=NIT,
        receptor_razon_social="SINTEL",
        subtotal=Decimal(total) / Decimal("1.19"),
        impuestos=Decimal(total) - Decimal(total) / Decimal("1.19"),
        total=Decimal(total),
        cufe=cufe,
        **extra,
    )


def _lote(filas, nombre="lote.xlsx"):
    batch = FacturaImportBatch.objects.create(
        filename=nombre,
        format="xlsx",
        sha256=hashlib.sha256(repr((nombre, filas)).encode()).hexdigest(),
        status=FacturaImportBatch.Status.READY,
        rows_total=len(filas),
    )
    for i, f in enumerate(filas, start=1):
        FacturaImportRow.objects.create(
            batch=batch,
            row_number=i,
            raw_data={},
            normalized_data={
                "document_number": f.get("numero", f"CP-{i}"),
                "issue_date": f.get("fecha", "2025-07-15"),
                "total": f.get("total", "119000"),
                "emitter_nit": f.get("emisor", "900111222"),
                "receiver_nit": f.get("receptor", NIT),
                "cufe": f.get("cufe", ""),
            },
            status=FacturaImportRow.Status.VALID,
        )
    return batch


def _lineas(conciliacion):
    return {x.identidad: x for x in conciliacion.lineas.all()}


# ------------------------------------------------------------------ servicio
@pytest.mark.django_db
def test_documento_identico_queda_conciliado_y_no_toca_el_erp(sintel, sede):
    f = _factura(sede, 1, CUFE_A)
    antes = (Factura.objects.count(), AsientoContable.objects.count(), f.updated_at)
    c = ConciliacionDianService.ejecutar(_lote([{"numero": "CP-1", "cufe": CUFE_A}]))
    linea = c.lineas.get()
    assert linea.estado == E.CONCILIADO
    assert linea.factura_id == f.id
    assert linea.diferencias == []
    assert c.conteos["por_estado"] == {"CONCILIADO": 1}
    f.refresh_from_db()
    assert (Factura.objects.count(), AsientoContable.objects.count(), f.updated_at) == antes


@pytest.mark.django_db
def test_documento_de_la_fuente_que_el_erp_no_tiene_no_crea_factura(sintel, sede):
    c = ConciliacionDianService.ejecutar(_lote([{"numero": "CP-9", "cufe": CUFE_C}]))
    linea = c.lineas.get()
    assert (linea.estado, linea.regla) == (E.POR_REVISAR, "R1")
    assert linea.factura_id is None
    assert Factura.objects.count() == 0


@pytest.mark.django_db
def test_factura_del_erp_que_la_fuente_parcial_no_trae_queda_sin_cobertura(sintel, sede):
    _factura(sede, 1, CUFE_A)
    _factura(sede, 2, CUFE_B)  # el archivo solo trae la primera
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "CP-1", "cufe": CUFE_A}]),
        periodo_inicio=date(2025, 7, 1),
        periodo_fin=date(2025, 7, 31),
    )
    lineas = _lineas(c)
    assert lineas[CUFE_A].estado == E.CONCILIADO
    assert lineas[CUFE_B].estado == E.SIN_COBERTURA
    assert lineas[CUFE_B].regla == "R2"
    assert any("Cobertura parcial" in a for a in c.avisos)


@pytest.mark.django_db
def test_con_cobertura_completa_lo_que_falta_en_la_fuente_se_revisa(sintel, sede):
    _factura(sede, 1, CUFE_A)
    _factura(sede, 2, CUFE_B)
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "CP-1", "cufe": CUFE_A}]),
        cobertura=ConciliacionDian.Cobertura.COMPLETA,
        periodo_inicio=date(2025, 7, 1),
        periodo_fin=date(2025, 7, 31),
    )
    assert _lineas(c)[CUFE_B].estado == E.POR_REVISAR


@pytest.mark.django_db
def test_total_distinto_reporta_la_diferencia_en_decimal_reproducible(sintel, sede):
    _factura(sede, 1, CUFE_A, total="119000")
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "CP-1", "cufe": CUFE_A, "total": "118000.50"}])
    )
    linea = c.lineas.get()
    assert linea.estado == E.POR_REVISAR
    (dif,) = linea.diferencias
    assert dif["campo"] == "total"
    assert dif["fuente"] == "118000.50" and dif["erp"].startswith("119000")
    assert Decimal(dif["diferencia"]) == Decimal("999.50")


@pytest.mark.django_db
def test_diferencia_dentro_de_la_tolerancia_concilia(sintel, sede):
    _factura(sede, 1, CUFE_A, total="119000")
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "CP-1", "cufe": CUFE_A, "total": "119000.60"}])
    )
    assert c.lineas.get().estado == E.CONCILIADO


@pytest.mark.django_db
def test_mismo_cufe_con_nit_incompatible_es_conflicto(sintel, sede):
    _factura(sede, 1, CUFE_A, emisor="900111222")
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "CP-1", "cufe": CUFE_A, "emisor": "800999888"}])
    )
    linea = c.lineas.get()
    assert linea.estado == E.CONFLICTO
    assert any(d["campo"] == "emisor_nit" for d in linea.diferencias)


@pytest.mark.django_db
def test_fila_repetida_en_el_archivo_no_duplica_el_resultado(sintel, sede):
    _factura(sede, 1, CUFE_A)
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "CP-1", "cufe": CUFE_A}, {"numero": "CP-1", "cufe": CUFE_A}])
    )
    estados = sorted(x.estado for x in c.lineas.all())
    assert estados == [E.CONCILIADO, E.POR_REVISAR]
    assert c.lineas.filter(estado=E.POR_REVISAR).get().mensaje.startswith("Documento repetido")


@pytest.mark.django_db
def test_documento_ajeno_a_la_empresa_se_marca_para_revision(sintel, sede):
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "X-1", "cufe": CUFE_C, "emisor": "800000001", "receptor": "800000002"}])
    )
    assert c.lineas.get().estado == E.POR_REVISAR


@pytest.mark.django_db
def test_estado_contable_se_informa_sin_cambiar_el_estado_documental(sintel, sede):
    f1 = _factura(sede, 1, CUFE_A)
    f2 = _factura(sede, 2, CUFE_B)
    AsientoContable.objects.create(
        numero="AS-C1",
        fecha="2025-07-15",
        descripcion="x",
        estado="BORRADOR",
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id=f1.id,
    )
    c = ConciliacionDianService.ejecutar(
        _lote([{"numero": "CP-1", "cufe": CUFE_A}, {"numero": "CP-2", "cufe": CUFE_B}])
    )
    lineas = _lineas(c)
    assert lineas[CUFE_A].contabilidad == "ASIENTO_BORRADOR"
    assert lineas[CUFE_B].contabilidad == "SIN_ASIENTO"
    assert lineas[CUFE_A].estado == lineas[CUFE_B].estado == E.CONCILIADO
    assert f2.id


@pytest.mark.django_db
def test_factura_de_listado_no_es_contraparte_independiente(sintel, sede):
    _factura(sede, 1, CUFE_A, source_system=Factura.SourceSystem.DIAN_LISTADO)
    c = ConciliacionDianService.ejecutar(_lote([{"numero": "CP-1", "cufe": CUFE_A}]))
    linea = c.lineas.get()
    assert linea.estado == E.POR_REVISAR
    assert "sin XML" in linea.mensaje


@pytest.mark.django_db
def test_un_lote_fallido_o_sin_empresa_no_se_concilia(db, sede):
    from rest_framework.exceptions import ValidationError

    with pytest.raises(ValidationError):  # sin empresa configurada
        ConciliacionDianService.ejecutar(_lote([{"cufe": CUFE_A}]))


# ------------------------------------------------------------------ API
@pytest.mark.django_db
def test_api_crea_y_consulta_la_conciliacion(sintel, sede, api_admin):
    _factura(sede, 1, CUFE_A)
    batch = _lote([{"numero": "CP-1", "cufe": CUFE_A}, {"numero": "CP-9", "cufe": CUFE_C}])
    r = api_admin.post(
        "/api/v1/facturas/conciliacion-dian/", {"batch_uuid": str(batch.uuid)}, format="json"
    )
    assert r.status_code == 201, r.content
    uid = r.json()["uuid"]
    assert r.json()["conteos"]["por_estado"] == {"CONCILIADO": 1, "POR_REVISAR": 1}
    det = api_admin.get(f"/api/v1/facturas/conciliacion-dian/{uid}/")
    assert det.status_code == 200
    lin = api_admin.get(f"/api/v1/facturas/conciliacion-dian/{uid}/lineas/?estado=POR_REVISAR")
    assert lin.status_code == 200
    assert lin.json()["count"] == 1
    assert (
        api_admin.get(f"/api/v1/facturas/conciliacion-dian/{uid}/lineas/?estado=XX").status_code
        == 422
    )
    assert Factura.objects.count() == 1  # nada creado


@pytest.mark.django_db
def test_api_visor_no_accede_y_lote_inexistente_es_404(sintel, sede, api_visor, api_operador):
    r = api_visor.get("/api/v1/facturas/conciliacion-dian/")
    assert r.status_code == 403
    assert (
        api_visor.post(
            "/api/v1/facturas/conciliacion-dian/",
            {"batch_uuid": "00000000-0000-0000-0000-000000000000"},
            format="json",
        ).status_code
        == 403
    )
    r = api_operador.post(
        "/api/v1/facturas/conciliacion-dian/",
        {"batch_uuid": "00000000-0000-0000-0000-000000000000"},
        format="json",
    )
    assert r.status_code == 404


@pytest.mark.django_db
def test_api_no_admite_modificar_ni_borrar(sintel, sede, api_admin):
    batch = _lote([{"numero": "CP-1", "cufe": CUFE_A}])
    c = ConciliacionDianService.ejecutar(batch)
    url = f"/api/v1/facturas/conciliacion-dian/{c.uuid}/"
    assert api_admin.delete(url).status_code == 405
    assert api_admin.patch(url, {"cobertura": "COMPLETA"}, format="json").status_code == 405


# ------------------------------------------------------------------ IVA AIU (R7, 2026-11-20)
@pytest.mark.django_db
def test_modalidad_iva_por_confirmar_queda_por_revisar_aunque_el_total_cuadre(sintel, sede):
    f = _factura(sede, 70, CUFE_A, modalidad_iva="REVISAR")
    c = ConciliacionDianService.ejecutar(_lote([{"numero": "CP-70", "cufe": CUFE_A}]))
    linea = c.lineas.get()
    assert linea.factura_id == f.id
    assert linea.estado == E.POR_REVISAR
    assert linea.regla == "R7"
    assert [d["campo"] for d in linea.diferencias] == ["modalidad_iva"]
    assert "Revisar AIU" in linea.mensaje
    assert linea.valores_erp["modalidad_iva"] == "REVISAR"


@pytest.mark.django_db
def test_factura_aiu_confirmada_concilia(sintel, sede):
    _factura(sede, 71, CUFE_B, modalidad_iva="AIU")
    c = ConciliacionDianService.ejecutar(_lote([{"numero": "CP-71", "cufe": CUFE_B}]))
    assert c.lineas.get().estado == E.CONCILIADO
