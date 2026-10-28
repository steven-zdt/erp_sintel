"""La tarea Celery del Pull contable no genera asientos sola salvo que se reactive por setting."""

from unittest import mock

import pytest

from apps.contabilidad.tasks import ejecutar_integracion_contable_task


@pytest.mark.django_db
def test_tarea_no_contabiliza_con_el_proceso_manual(settings):
    settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA = False
    with mock.patch("apps.contabilidad.tasks.ContabilidadBusinessService") as servicio:
        resultado = ejecutar_integracion_contable_task.apply().get()
    assert resultado["status"] == "skipped"
    servicio.assert_not_called()


@pytest.mark.django_db
def test_factura_sin_naturaleza_no_se_contabiliza_como_compra():
    import datetime as dt

    from apps.contabilidad.integracion.extractores.facturas import facturas_contabilizables
    from apps.facturas.models import Factura

    def crear(n, naturaleza):
        return Factura.objects.create(
            numero=f"NAT-{n}",
            prefijo="NAT",
            consecutivo=n,
            tipo="FE",
            naturaleza=naturaleza,
            estado="ACEPTADA",
            fecha_emision=dt.datetime(2098, 1, 10, tzinfo=dt.UTC),
            emisor_nit="900123456",
            emisor_razon_social="E",
            receptor_nit="900298074",
            receptor_razon_social="R",
            subtotal=100,
            impuestos=0,
            total=100,
            cufe=f"nat-cufe-{n}",
        )

    crear(1, "VENTA")
    crear(2, "COMPRA")
    ajena = crear(3, None)
    numeros = set(facturas_contabilizables().values_list("numero", flat=True))
    assert numeros == {"NAT-1", "NAT-2"} and ajena.numero not in numeros
