"""
Fixtures de tests de Proyectos (single-tenant).

`empresa`, `usuario_*` y `api_*` vienen del conftest raiz. En el CRM
`tenant`/`tenant1`/`tenant2` creaban esquemas django-tenants con su Empresa;
aqui `tenant1` devuelve la Empresa singleton (NIT 111) y `tenant2`
desaparece junto con los tests de aislamiento entre tenants.
"""

import pytest

from apps.empresa.models import Empresa


@pytest.fixture
def gate_inicio_abierto(monkeypatch):
    """
    Abre el gate INICIO -> PLANEACION como si hubiera una aprobacion vigente.

    El gate exige una SolicitudAprobacion APROBADA (factura de venta + envio
    + aprobacion); los tests de ciclo de vida que recorren las fases lo
    abren para cubrir las transiciones posteriores sin repetir ese circuito
    (mismo criterio que test_pdf_gating de cotizaciones). El gate en si lo
    cubre test_fase1_viabilidad_aprobacion.
    """
    from apps.proyectos.services.inicio_service import ProyectoInicioAprobacionService

    monkeypatch.setattr(
        ProyectoInicioAprobacionService, "can_enter_planeacion", staticmethod(lambda proyecto: True)
    )
    # Plan de reestructuracion del flujo (2026-12-04): los tests heredados que recorren las
    # fases tampoco repiten los requisitos nuevos (registro, alcance, checklist SST); esos gates
    # los cubre test_flujo_cinco_fases.py sin este fixture.
    from apps.proyectos.services import business_service, planeacion_service

    monkeypatch.setattr(business_service, "_faltantes_registro", lambda obj: [])
    monkeypatch.setattr(business_service, "_faltantes_alcance", lambda proyecto: [])
    monkeypatch.setattr(
        planeacion_service.ChecklistPlaneacionService,
        "validar_o_fallar",
        staticmethod(lambda proyecto: None),
    )
    # Lote 1 de la Fase 2 (visita tecnica y acta): lo cubre test_planeacion_tecnica.py.
    from apps.proyectos.services.planeacion_tecnica_service import PlaneacionTecnicaService

    monkeypatch.setattr(
        PlaneacionTecnicaService, "validar_o_fallar", staticmethod(lambda proyecto: None)
    )


def dejar_listo_para_cierre(proyecto):
    """
    Satisface ProyectoCierreGateService.bloqueos() (gate duro EJECUCION ->
    CIERRE): estado COMPLETADO, avance 100% y acta/informe final cargados.
    Los tests heredados del CRM eran anteriores a ese gate.
    """
    proyecto.estado_tarea = "COMPLETADO"
    proyecto.porcentaje_avance = 100
    proyecto.acta_entrega_archivo = "proyectos/entregas/acta.pdf"
    proyecto.informe_final_archivo = "proyectos/finales/informe.pdf"
    proyecto.save(
        update_fields=[
            "estado_tarea",
            "porcentaje_avance",
            "acta_entrega_archivo",
            "informe_final_archivo",
        ]
    )
    return proyecto


@pytest.fixture
def tenant1(db):
    empresa = Empresa.get_solo()
    if empresa is None:
        empresa = Empresa.objects.create(
            nit="111", razon_social="Empresa 1 SAS", direccion="Calle 1"
        )
    return empresa
