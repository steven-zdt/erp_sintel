"""
Una cotizacion tiene un solo numero (decision del usuario 2026-11-30): el de la lista es el mismo del
detalle y del PDF.
"""

# ruff: noqa: F811 -- `perfil` es el fixture importado

import pytest

from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services.pdf_export_service import CotizacionPDFExportService
from apps.cotizaciones.tests.test_plantillas_cotizacion import COTIZACIONES, _cuerpo, perfil  # noqa: F401


@pytest.mark.django_db
def test_la_lista_el_detalle_y_el_pdf_muestran_el_mismo_numero(
    client, usuario_admin, api_admin, perfil, empresa
):
    def crear():
        r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
        assert r.status_code == 201, r.content
        return Cotizacion.objects.get(uuid=r.json()["uuid"])

    primera = crear()
    numero = primera.numero_cotizacion
    assert numero == primera.codigo_unico and len(numero) >= 4  # con ceros a la izquierda

    r = api_admin.post(COTIZACIONES + "dt/", {"draw": 1, "length": 10}, format="json")
    fila = r.json()["data"][0]
    assert fila["numero_cotizacion"] == fila["codigo_unico"] == numero
    client.force_login(usuario_admin)
    assert (
        f"Cotización {numero}"
        in client.get(f"/ui/cotizaciones/partials/ver/{primera.uuid}/").content.decode()
    )
    contexto = CotizacionPDFExportService.preparar_contexto(primera)
    assert contexto["cotizacion"].codigo_unico == numero
    r = api_admin.get(f"{COTIZACIONES}{primera.uuid}/exportar-pdf/")
    assert f'filename="Cotizacion_{numero}.pdf"' in r["Content-Disposition"]

    # Un numero ya ocupado por una cotizacion importada se salta
    segunda = crear()
    ultimo = int(
        segunda.codigo_unico.removeprefix(segunda.configuracion.prefijo_secuencia or "")[:4]
    )
    ocupado = segunda.codigo_unico.replace(f"{ultimo:04d}", f"{ultimo + 1:04d}", 1)
    Cotizacion.objects.filter(pk=primera.pk).update(numero_cotizacion=ocupado, codigo_unico=ocupado)
    tercera = crear()
    assert tercera.codigo_unico not in (ocupado, segunda.codigo_unico)
    assert tercera.codigo_unico == segunda.codigo_unico.replace(
        f"{ultimo:04d}", f"{ultimo + 2:04d}", 1
    )
