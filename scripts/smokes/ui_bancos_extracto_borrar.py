"""
Prueba de interfaz: eliminar un extracto ya trabajado desde `/#bancos` -> Extractos (navegador real).

Prepara (marca `UIBEX`) una cuenta, un extracto con un abono aplicado a una factura de venta con Cartera,
un soporte del correo vinculado y una propuesta de correlacion. En el navegador el ADMIN pulsa la papelera:
primera confirmacion, luego el aviso de lo que se deshace ($ aplicado, soporte, propuesta) y confirma.
Verifica en la BD: extracto borrado, abono reversado en Cartera, soporte PENDIENTE, sin propuestas; y que
el OPERADOR no ve la papelera. Usa el mismo venv de Playwright que ui_cartera (UI_PLAYWRIGHT_PYTHON o
%TEMP%\\pw-ui); sin el se omite con aviso.

Uso: .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\ui_bancos_extracto_borrar.py
"""

import datetime as dt
import hashlib
import json
import os
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path

from django.utils import timezone

RAIZ = Path(__file__).resolve().parents[2]
DRIVER = RAIZ / "scripts" / "ui" / "bancos_extracto_borrar_navegador.py"
TAG = "UIBEX"


def _python_navegador() -> Path | None:
    for c in (
        os.environ.get("UI_PLAYWRIGHT_PYTHON", ""),
        str(Path(tempfile.gettempdir()) / "pw-ui" / "Scripts" / "python.exe"),
    ):
        if c and Path(c).exists():
            return Path(c)
    return None


def run(ctx):
    from apps.bancos.models import (
        CorrelacionEvento,
        CorrelacionPropuesta,
        CuentaBancaria,
        ExtractoBancario,
        MovimientoBancarioAplicacion,
        SincronizacionBancaria,
        SoportePagoCorreo,
        TransaccionBancaria,
    )
    from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService
    from apps.clientes.models import Cartera, Cliente, PagoCliente
    from apps.empresa.models import Empresa
    from apps.facturas.models import Factura

    py = _python_navegador()
    if py is None:
        print("SIN NAVEGADOR: defina UI_PLAYWRIGHT_PYTHON (python con playwright). Se omite.")
        ctx.check("navegador disponible (omitido si falta)", True)
        return

    def limpiar():
        txs = TransaccionBancaria.objects.filter(extracto__cuenta__nombre__startswith=TAG)
        props = CorrelacionPropuesta.objects.filter(transaccion__in=txs)
        CorrelacionEvento.objects.filter(propuesta__in=props).delete()
        props.delete()
        MovimientoBancarioAplicacion.objects.filter(transaccion__in=txs).delete()
        SoportePagoCorreo.objects.filter(asunto__contains=TAG).delete()
        txs.delete()
        ExtractoBancario.objects.filter(cuenta__nombre__startswith=TAG).delete()
        CuentaBancaria.objects.filter(nombre__startswith=TAG).delete()
        carteras = Cartera.objects.filter(numero_factura__startswith=TAG)
        SincronizacionBancaria.objects.filter(
            factura_uuid__in=list(carteras.values_list("factura_uuid", flat=True))
        ).delete()
        PagoCliente.objects.filter(cartera__in=carteras).delete()
        carteras.delete()
        Factura.objects.filter(numero__startswith=TAG).delete()
        Cliente.objects.filter(razon_social__startswith=TAG).delete()

    limpiar()
    ctx.cleanup(limpiar)
    hoy = timezone.localdate()
    empresa = Empresa.objects.first()
    cuenta = CuentaBancaria.objects.create(
        nombre=f"{TAG} Corriente", banco="DAVIVIENDA", tipo="CORRIENTE", numero="0000086420"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=hoy.month, anio=hoy.year, saldo_inicial=0, saldo_final=0, procesado=True
    )
    cli = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900000955",
        razon_social=f"{TAG} Cliente",
        regimen_tributario="ORDINARIO",
    )
    fac = Factura.objects.create(
        numero=f"{TAG}-F1",
        consecutivo=1,
        naturaleza=Factura.Naturaleza.VENTA,
        fecha_emision=timezone.now() - dt.timedelta(days=5),
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cli.numero_documento,
        receptor_razon_social=cli.razon_social,
        cliente_uuid=cli.uuid,
        subtotal=Decimal("900000.00"),
        total=Decimal("900000.00"),
    )
    cartera = Cartera.objects.create(
        cliente=cli,
        numero_factura=f"{TAG}-F1",
        factura_uuid=fac.uuid,
        fecha_emision=hoy,
        fecha_vencimiento=hoy + dt.timedelta(days=30),
        valor_total=Decimal("900000.00"),
    )
    tx = TransaccionBancaria.objects.create(
        extracto=extracto, fecha=hoy, descripcion=f"ABONO {TAG}", valor=Decimal("250000"), saldo=0
    )
    MovimientoBancarioAplicacionCRUDService.crear_aplicacion(
        tx,
        {
            "tipo_referencia": "FACTURA_VENTA",
            "referencia_uuid": fac.uuid,
            "monto_aplicado": Decimal("250000.00"),
        },
    )
    soporte = SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(f"{TAG}-s".encode()).hexdigest(),
        clase="COMPROBANTE_PAGO",
        remitente="pagos@cliente.test",
        asunto=f"Pago {TAG}",
        recibido_en=timezone.now(),
        sentido="ENTRADA",
        monto=Decimal("250000"),
        transaccion=tx,
        estado="VINCULADO",
    )
    CorrelacionPropuesta.objects.create(
        transaccion=tx,
        soporte=soporte,
        resultado="RESUELTO_CON_SOPORTE",
        valor_movimiento=tx.valor,
        reglas_version="ui",
        huella=hashlib.sha256(TAG.encode()).hexdigest(),
    )
    cartera.refresh_from_db()
    ctx.check("preparado: abono de $250.000 en Cartera", cartera.valor_pagado == Decimal("250000"))

    salida = Path(tempfile.mkdtemp(prefix="ui-extracto-borrar-"))
    entorno = {
        **os.environ,
        "UI_BASE": ctx.base,
        "UI_ADMIN": ctx.admin.get_username(),
        "UI_OPERADOR": ctx.operador.get_username(),
        "UI_PASS": ctx._clave,
        "UI_OUT": str(salida),
        "UI_TAG": TAG,
        "UI_PROXY_HTTPS": "1" if ctx.proxy_https else "",
    }
    proceso = subprocess.run(
        [str(py), "-I", str(DRIVER)],
        env=entorno,
        capture_output=True,
        text=True,
        timeout=600,
        cwd=str(salida),
    )
    resultados = []
    for linea in proceso.stdout.splitlines():
        if linea.startswith("CHECK "):
            try:
                resultados.append(json.loads(linea[6:]))
            except ValueError:
                pass
        else:
            print(linea)
    if proceso.returncode not in (0, 1) or not resultados:
        print(proceso.stderr[-3000:])
    ctx.check("el navegador ejecuto las pruebas", bool(resultados), proceso.stderr[-300:].strip())
    for r in resultados:
        ctx.check(r["nombre"], r["ok"], r.get("detalle", ""))

    cartera.refresh_from_db()
    soporte.refresh_from_db()
    ctx.check("extracto eliminado", not ExtractoBancario.objects.filter(pk=extracto.pk).exists())
    ctx.check(
        "abono reversado en Cartera", cartera.valor_pagado == Decimal("0"), cartera.valor_pagado
    )
    ctx.check(
        "soporte del correo vuelve a pendiente",
        (soporte.transaccion_id, soporte.estado) == (None, "PENDIENTE"),
        soporte.estado,
    )
    ctx.check(
        "propuestas del extracto eliminadas",
        not CorrelacionPropuesta.objects.filter(soporte=soporte).exists(),
    )
    print(f"Capturas: {salida}")
