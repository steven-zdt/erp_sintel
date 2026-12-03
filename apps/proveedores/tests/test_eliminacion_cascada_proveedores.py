"""
Eliminacion en cascada de proveedores, pagos y Bancos (lote B3, decisiones del usuario 2026-11-30): borrar un
proveedor conserva sus facturas; borrar un pago devuelve el saldo; un pago hecho desde Bancos se lleva su
aplicacion y el movimiento del extracto queda pendiente; un abono sin aplicar se borra con su sincronizacion.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    SincronizacionBancaria,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.core.eliminacion import eliminar_en_cascada, vista_previa
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import (
    CuentasPagar,
    EgresoCajaMenor,
    FondoCajaMenor,
    PagoProveedor,
    Proveedor,
    ReposicionCajaMenor,
    Representante,
)
from apps.proveedores.services.pagos_proveedor_service import PagoProveedorService

pytestmark = pytest.mark.django_db

FECHA_PAGO = date(2026, 6, 10)


def _proveedor(doc="900777001"):
    return Proveedor.objects.create(
        razon_social=f"Proveedor cascada {doc}", numero_documento=doc, tipo_documento="NIT"
    )


def _factura(numero, total="1000.00"):
    return Factura.objects.create(
        numero=numero,
        prefijo="CAS",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        fecha_emision=timezone.now(),
        emisor_nit="900777001",
        emisor_razon_social="Emisor",
        receptor_nit="800777099",
        receptor_razon_social="Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _cuenta(proveedor, factura):
    hoy = timezone.now().date()
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        valor_total=factura.total,
        fecha_emision=hoy,
        fecha_vencimiento=hoy + timedelta(days=30),
    )


def _pagar(cuenta, valor, origen="MANUAL", referencia=None):
    return PagoProveedorService.registrar_pago(
        aplicaciones=[{"cuenta_pagar_uuid": cuenta.uuid, "valor": valor}],
        fecha=FECHA_PAGO,
        origen=origen,
        medio="TRANSFERENCIA",
        referencia=referencia or f"TRX-{valor}",
    )[0]


def _movimiento_con_aplicacion(factura, valor="400.00"):
    cuenta_banco = CuentaBancaria.objects.create(
        nombre="Cuenta cascada B3", banco="Banco", tipo="AHORROS", numero="CAS-B3"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta_banco, mes=6, anio=2026, saldo_inicial=0, saldo_final=0
    )
    movimiento = TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=FECHA_PAGO,
        descripcion="Pago a proveedor",
        valor=-Decimal(valor),
        saldo=Decimal("0"),
        conciliado=True,
    )
    aplicacion = MovimientoBancarioAplicacion.objects.create(
        transaccion=movimiento,
        tipo_referencia="FACTURA_COMPRA",
        referencia_uuid=factura.uuid,
        monto_aplicado=Decimal(valor),
        fecha_aplicacion=FECHA_PAGO,
    )
    return movimiento, aplicacion


def _saldos(cuenta, factura):
    cuenta.refresh_from_db()
    factura.refresh_from_db()
    return cuenta.valor_pagado, factura.valor_pagado


class TestProveedor:
    def test_borrar_el_proveedor_conserva_sus_facturas(self):
        proveedor = _proveedor()
        factura = _factura("CAS-1")
        factura.proveedor_uuid = proveedor.uuid
        factura.save()
        _cuenta(proveedor, factura)

        resumen = eliminar_en_cascada(proveedor)

        assert not Proveedor.objects.filter(pk=proveedor.pk).exists()
        assert not CuentasPagar.objects.exists()
        factura.refresh_from_db()
        assert factura.proveedor_uuid is None
        assert any("Se conservan 1 factura" in aviso for aviso in resumen["avisos"]), resumen

    def test_el_ultimo_representante_principal_solo_avisa(self):
        proveedor = _proveedor("900777002")
        representante = Representante.objects.create(
            proveedor=proveedor,
            nombre_completo="Rep Principal",
            numero_documento="1001",
            es_principal=True,
        )

        resumen = eliminar_en_cascada(representante)

        assert not Representante.objects.filter(pk=representante.pk).exists()
        assert any("sin representante principal" in aviso for aviso in resumen["avisos"])

    def test_el_representante_no_avisa_si_se_borra_con_su_proveedor(self):
        proveedor = _proveedor("900777003")
        Representante.objects.create(
            proveedor=proveedor, nombre_completo="Rep", numero_documento="1002", es_principal=True
        )

        resumen = eliminar_en_cascada(proveedor)

        assert not Representante.objects.exists()
        assert not any("representante principal" in aviso for aviso in resumen["avisos"])


class TestPagos:
    def test_borrar_un_pago_devuelve_el_saldo(self):
        proveedor, factura = _proveedor(), _factura("CAS-2")
        cuenta = _cuenta(proveedor, factura)
        primero = _pagar(cuenta, "400.00")
        _pagar(cuenta, "100.00")
        assert _saldos(cuenta, factura) == (Decimal("500.00"), Decimal("500.00"))

        eliminar_en_cascada(primero)

        assert _saldos(cuenta, factura) == (Decimal("100.00"), Decimal("100.00"))

    def test_un_pago_reversado_se_borra_con_su_reverso(self):
        proveedor, factura = _proveedor(), _factura("CAS-3")
        cuenta = _cuenta(proveedor, factura)
        pago = _pagar(cuenta, "400.00")
        _pagar(cuenta, "100.00")
        reverso = PagoProveedorService.reversar_pago(pago_uuid=pago.uuid, motivo="error")
        assert _saldos(cuenta, factura) == (Decimal("100.00"), Decimal("100.00"))

        eliminar_en_cascada(reverso)

        assert PagoProveedor.objects.count() == 1
        assert _saldos(cuenta, factura) == (Decimal("100.00"), Decimal("100.00"))

    def test_borrar_la_obligacion_deja_la_factura_como_no_pagada(self):
        proveedor, factura = _proveedor(), _factura("CAS-4")
        cuenta = _cuenta(proveedor, factura)
        _pagar(cuenta, "400.00")

        resumen = eliminar_en_cascada(cuenta)

        assert not CuentasPagar.objects.exists()
        assert not PagoProveedor.objects.exists()
        factura.refresh_from_db()
        assert (factura.valor_pagado, factura.estado_pago) == (Decimal("0.00"), "NO_PAGADA")
        assert any("pagos registrados" in aviso for aviso in resumen["avisos"]), resumen

    def test_la_vista_previa_cuenta_lo_que_se_borra_sin_borrar(self):
        proveedor, factura = _proveedor(), _factura("CAS-5")
        cuenta = _cuenta(proveedor, factura)
        _pagar(cuenta, "400.00")

        previa = vista_previa(cuenta)

        cantidades = {r["modelo"]: r["cantidad"] for r in previa["registros"]}
        assert cantidades.get("proveedores.CuentasPagar") == 1
        assert cantidades.get("proveedores.PagoProveedor") == 1
        assert CuentasPagar.objects.filter(pk=cuenta.pk).exists()


class TestBancos:
    def test_borrar_un_pago_de_bancos_quita_su_aplicacion_y_deja_pendiente_el_movimiento(self):
        proveedor, factura = _proveedor(), _factura("CAS-6")
        cuenta = _cuenta(proveedor, factura)
        pago = _pagar(cuenta, "400.00", origen="BANCOS")
        movimiento, _ = _movimiento_con_aplicacion(factura)

        eliminar_en_cascada(pago)

        assert not MovimientoBancarioAplicacion.objects.exists()
        assert TransaccionBancaria.objects.filter(pk=movimiento.pk).exists()
        movimiento.refresh_from_db()
        assert not movimiento.conciliado
        assert _saldos(cuenta, factura) == (Decimal("0.00"), Decimal("0.00"))

    def test_sin_certeza_de_cual_aplicacion_es_no_se_escoge_ninguna(self):
        proveedor, factura = _proveedor(), _factura("CAS-7")
        cuenta = _cuenta(proveedor, factura)
        pago = _pagar(cuenta, "400.00", origen="BANCOS")
        _movimiento_con_aplicacion(factura)
        _movimiento_con_aplicacion(factura)

        resumen = eliminar_en_cascada(pago)

        assert MovimientoBancarioAplicacion.objects.count() == 2
        assert any("no se identifica su aplicación" in aviso for aviso in resumen["avisos"])

    def test_borrar_el_movimiento_libera_el_soporte_del_correo_y_el_respaldo_del_pago(self):
        proveedor, factura = _proveedor(), _factura("CAS-8")
        cuenta = _cuenta(proveedor, factura)
        pago = _pagar(cuenta, "400.00")
        movimiento, _ = _movimiento_con_aplicacion(factura)
        soporte = SoportePagoCorreo.objects.create(
            sha256="b" * 64,
            clase=SoportePagoCorreo.Clase.COMPROBANTE_PAGO,
            estado=SoportePagoCorreo.Estado.VINCULADO,
            transaccion=movimiento,
        )
        PagoProveedor.objects.filter(pk=pago.pk).update(respaldo_transaccion_uuid=movimiento.uuid)

        resumen = eliminar_en_cascada(movimiento)

        assert not TransaccionBancaria.objects.filter(pk=movimiento.pk).exists()
        assert not MovimientoBancarioAplicacion.objects.exists()
        soporte.refresh_from_db()
        assert (soporte.transaccion_id, soporte.estado) == (
            None,
            SoportePagoCorreo.Estado.PENDIENTE,
        )
        pago.refresh_from_db()
        assert pago.historico_sin_respaldo and pago.respaldo_transaccion_uuid is None
        assert any("soportes de pago" in aviso for aviso in resumen["avisos"])
        assert any("sin respaldo bancario" in aviso for aviso in resumen["avisos"])

    def test_borrar_la_factura_quita_sus_aplicaciones_y_deja_el_movimiento_pendiente(self):
        proveedor, factura = _proveedor(), _factura("CAS-9")
        _cuenta(proveedor, factura)
        movimiento, _ = _movimiento_con_aplicacion(factura)

        eliminar_en_cascada(factura)

        assert not MovimientoBancarioAplicacion.objects.exists()
        movimiento.refresh_from_db()
        assert not movimiento.conciliado


class TestSincronizacionPendiente:
    def test_un_abono_que_nunca_se_hizo_se_borra_con_su_aplicacion(self):
        proveedor, factura = _proveedor(), _factura("CAS-10")
        cuenta = _cuenta(proveedor, factura)
        _, aplicacion = _movimiento_con_aplicacion(factura)
        pendiente = SincronizacionBancaria.objects.create(
            operacion="ABONO",
            factura_uuid=factura.uuid,
            monto=Decimal("400.00"),
            fecha=FECHA_PAGO,
        )

        eliminar_en_cascada(aplicacion)

        assert not SincronizacionBancaria.objects.filter(pk=pendiente.pk).exists()
        assert _saldos(cuenta, factura) == (Decimal("0.00"), Decimal("0.00"))


class TestCajaMenor:
    def _fondo(self, usuario, periodo=date(2026, 6, 1), **extra):
        perfil = PerfilCRUDService.perfil_de(usuario)
        return FondoCajaMenor.objects.create(
            periodo=periodo,
            monto_asignado=Decimal("500000"),
            custodio=perfil,
            creado_por=perfil,
            **extra,
        )

    def _egreso(self, fondo, usuario, valor="100000", **extra):
        return EgresoCajaMenor.objects.create(
            fondo=fondo,
            fecha=date(2026, 6, 5),
            valor=Decimal(valor),
            beneficiario="Ferreteria",
            concepto="Tornilleria",
            soporte_tipo="RECIBO",
            soporte_referencia="R-1",
            estado="APROBADO",
            registrado_por=PerfilCRUDService.perfil_de(usuario),
            **extra,
        )

    def test_el_egreso_se_lleva_su_pago_y_la_obligacion_recupera_el_saldo(self, usuario_admin):
        proveedor, factura = _proveedor(), _factura("CAS-11")
        cuenta = _cuenta(proveedor, factura)
        pago = _pagar(cuenta, "400.00", origen="CAJA_MENOR")
        fondo = self._fondo(usuario_admin)
        egreso = self._egreso(fondo, usuario_admin, valor="400.00", cuenta_pagar=cuenta, pago=pago)
        assert _saldos(cuenta, factura) == (Decimal("400.00"), Decimal("400.00"))

        eliminar_en_cascada(egreso)

        assert not EgresoCajaMenor.objects.exists()
        assert not PagoProveedor.objects.exists()
        assert FondoCajaMenor.objects.filter(pk=fondo.pk).exists()
        assert _saldos(cuenta, factura) == (Decimal("0.00"), Decimal("0.00"))

    def test_borrar_una_reposicion_recalcula_el_arqueo_del_fondo_cerrado(self, usuario_admin):
        fondo = self._fondo(
            usuario_admin,
            estado="CERRADO",
            efectivo_contado=Decimal("500000"),
            diferencia=Decimal("0"),
        )
        self._egreso(fondo, usuario_admin, valor="100000")
        reposicion = ReposicionCajaMenor.objects.create(
            fondo=fondo,
            fecha=date(2026, 6, 20),
            valor=Decimal("100000"),
            registrado_por=PerfilCRUDService.perfil_de(usuario_admin),
        )

        resumen = eliminar_en_cascada(reposicion)

        assert not ReposicionCajaMenor.objects.exists()
        fondo.refresh_from_db()
        assert fondo.diferencia == Decimal("100000")
        assert any("queda con una diferencia" in aviso for aviso in resumen["avisos"]), resumen

    def test_borrar_un_fondo_avisa_si_hay_meses_posteriores(self, usuario_admin):
        fondo = self._fondo(usuario_admin)
        self._fondo(usuario_admin, periodo=date(2026, 7, 1))
        self._egreso(fondo, usuario_admin)

        resumen = eliminar_en_cascada(fondo)

        assert not FondoCajaMenor.objects.filter(pk=fondo.pk).exists()
        assert not EgresoCajaMenor.objects.exists()
        assert any("meses posteriores" in aviso for aviso in resumen["avisos"]), resumen
