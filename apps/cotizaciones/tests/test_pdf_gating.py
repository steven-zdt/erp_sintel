"""COTIZACIONES-02 Fase 04: BORRADOR -> generar PDF -> exito: ENVIADA / error: BORRADOR.

Gap de cobertura real: no existia ningun test de la transicion gated por
PDF -- el flujo previo (`_generar_pdf_sincronizado`, usado por
crear_preforma/actualizar_cotizacion) traga cualquier fallo en silencio y
nunca tocaba el estado. `CotizacionService.generar_pdf_y_enviar()` es la
implementacion nueva de esta fase.

El caso de exito usa el motor PDF real (xhtml2pdf), sin mocks -- ya sabemos
que funciona con datos reales (usado desde AI-VECTOR... no, desde
crear_preforma() en cada creacion de Cotizacion). Los casos de fallo
(controlado y excepcion) usan mock sobre generar_pdf_publico: inducir un
fallo real y deterministico de renderizado HTML->PDF no es practico ni
estable para un test automatizado.

ERP: el primer envio exige aprobacion administrativa (apps.approvals). Estos
tests cubren el gating por PDF, asi que el fixture `_aprobacion_vigente` da por
aprobada la cotizacion; el circuito real de aprobacion se prueba en
apps/approvals/tests.
"""

import datetime
from unittest.mock import patch

import pytest
from rest_framework.exceptions import ValidationError

from apps.cotizaciones.models import Cotizacion, CotizacionHistorialEstado
from apps.cotizaciones.services import CotizacionService


@pytest.fixture(autouse=True)
def _aprobacion_vigente():
    with patch.object(CotizacionService, "tiene_aprobacion_vigente", return_value=True):
        yield


def _crear_cotizacion_borrador(empresa, cliente):
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )
    payload = {
        "cliente": cliente.id,
        "fecha_emision": datetime.date(2026, 3, 30),
        "items": [
            {
                "tipo_item": "PRODUCTO",
                "descripcion": "Item PDF test",
                "cantidad": 1,
                "costo_unitario": 100,
                "porcentaje_utilidad": 10,
                "unidad": "UND",
                "orden": 1,
            }
        ],
    }
    return CotizacionService.crear_preforma(payload)


@pytest.mark.django_db
def test_pdf_exitoso_pasa_de_borrador_a_enviada(empresa, factory_empresa, factory_cliente):
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    cotizacion = _crear_cotizacion_borrador(empresa, cliente)
    assert cotizacion.estado == Cotizacion.Estado.BORRADOR

    actualizada, pdf_bytes = CotizacionService.generar_pdf_y_enviar(cotizacion)

    assert actualizada.estado == Cotizacion.Estado.ENVIADA
    assert pdf_bytes  # bytes reales, no vacio
    assert pdf_bytes[:4] == b"%PDF"


@pytest.mark.django_db
def test_pdf_exitoso_escribe_historial(empresa, factory_empresa, factory_cliente):
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    cotizacion = _crear_cotizacion_borrador(empresa, cliente)
    CotizacionService.generar_pdf_y_enviar(cotizacion)

    fila = CotizacionHistorialEstado.objects.get(cotizacion=cotizacion)
    assert fila.estado_anterior == Cotizacion.Estado.BORRADOR
    assert fila.estado_nuevo == Cotizacion.Estado.ENVIADA
    assert "PDF" in fila.motivo


@pytest.mark.django_db
def test_pdf_fallo_controlado_permanece_borrador(empresa, factory_empresa, factory_cliente):
    """generar_pdf_publico() devuelve None (fallo controlado de xhtml2pdf,
    pisa_status.err) -- la cotizacion NUNCA debe pasar a ENVIADA."""
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    cotizacion = _crear_cotizacion_borrador(empresa, cliente)

    with (
        patch(
            "apps.cotizaciones.services.business_service.CotizacionPDFExportService.generar_pdf_publico",
            return_value=None,
        ),
        pytest.raises(ValidationError),
    ):
        CotizacionService.generar_pdf_y_enviar(cotizacion)

    cotizacion.refresh_from_db()
    assert cotizacion.estado == Cotizacion.Estado.BORRADOR
    assert not CotizacionHistorialEstado.objects.filter(cotizacion=cotizacion).exists()


@pytest.mark.django_db
def test_pdf_excepcion_no_controlada_permanece_borrador(empresa, factory_empresa, factory_cliente):
    """generar_pdf_publico() lanza una excepcion (ImportError/error de
    template) -- se captura, se loguea, y la cotizacion permanece BORRADOR
    (nunca se propaga un 500 sin control ni se pasa a ENVIADA a ciegas)."""
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    cotizacion = _crear_cotizacion_borrador(empresa, cliente)

    with (
        patch(
            "apps.cotizaciones.services.business_service.CotizacionPDFExportService.generar_pdf_publico",
            side_effect=RuntimeError("fallo simulado de renderizado"),
        ),
        pytest.raises(ValidationError),
    ):
        CotizacionService.generar_pdf_y_enviar(cotizacion)

    cotizacion.refresh_from_db()
    assert cotizacion.estado == Cotizacion.Estado.BORRADOR


@pytest.mark.django_db
def test_pdf_repetido_no_altera_estado_ya_enviada(empresa, factory_empresa, factory_cliente):
    """Cotizacion ya ENVIADA: generar/descargar PDF de nuevo no cambia el
    estado (no hay transicion ENVIADA->ENVIADA en TRANSICIONES_VALIDAS
    porque cambiar_estado() nunca se invoca aqui -- generar_pdf_y_enviar()
    solo transiciona si el estado actual es BORRADOR)."""
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    cotizacion = _crear_cotizacion_borrador(empresa, cliente)
    cotizacion, _ = CotizacionService.generar_pdf_y_enviar(cotizacion)
    assert cotizacion.estado == Cotizacion.Estado.ENVIADA
    filas_antes = CotizacionHistorialEstado.objects.filter(cotizacion=cotizacion).count()

    actualizada, pdf_bytes = CotizacionService.generar_pdf_y_enviar(cotizacion)

    assert actualizada.estado == Cotizacion.Estado.ENVIADA
    assert pdf_bytes  # sigue generando el PDF para descarga
    assert CotizacionHistorialEstado.objects.filter(cotizacion=cotizacion).count() == filas_antes


@pytest.mark.django_db
def test_pdf_repetido_no_altera_estado_ya_aprobada(empresa, factory_empresa, factory_cliente):
    """Descargar PDF de una cotizacion APROBADA no la regresa a ningun otro
    estado -- exportar-pdf/generar-pdf nunca tocan el estado salvo el
    camino BORRADOR->ENVIADA."""
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    cotizacion = _crear_cotizacion_borrador(empresa, cliente)
    CotizacionService.generar_pdf_y_enviar(cotizacion)
    CotizacionService.cambiar_estado(cotizacion, Cotizacion.Estado.APROBADA)

    actualizada, pdf_bytes = CotizacionService.generar_pdf_y_enviar(cotizacion)

    assert actualizada.estado == Cotizacion.Estado.APROBADA
    assert pdf_bytes
