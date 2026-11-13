"""
Pruebas de interfaz de la pestaña «Correlación de soportes» de Bancos en un navegador real (Playwright).

Cubre: bandeja de propuestas, detalle de la evidencia con montos COP sin decimales, confirmar (vincula el
soporte con el movimiento sin crear pagos), revertir y rechazar con motivo obligatorio (error junto al campo),
historial con actor, VISOR sin botones de escritura y vista de movil. Fase 5: «Aplicar el pago en Cartera» sobre
una propuesta confirmada con cliente/factura/Cartera de prueba (abono BANCOS, aplicacion ligada a la propuesta,
no se ofrece aplicar dos veces). El navegador corre en un venv aparte
(UI_PLAYWRIGHT_PYTHON o %TEMP%\\pw-ui\\Scripts\\python.exe); sin el, este smoke se omite con aviso.

Uso: .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\ui_bancos_correlacion.py
No pulsa «Actualizar propuestas» (correria el motor sobre toda la BD). Limpieza por marca `UICORR`.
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
DRIVER = RAIZ / "scripts" / "ui" / "bancos_correlacion_navegador.py"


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
    from apps.clientes.models import Cartera, Cliente, PagoCliente
    from apps.empresa.models import Empresa
    from apps.facturas.models import Factura

    py = _python_navegador()
    if py is None:
        print("SIN NAVEGADOR: defina UI_PLAYWRIGHT_PYTHON (python con playwright). Se omite.")
        ctx.check("navegador disponible (omitido si falta)", True)
        return

    TAG = "UICORR"
    hoy = timezone.localdate()

    def limpiar():  # por marca: tambien borra restos de una corrida anterior interrumpida
        txs = TransaccionBancaria.objects.filter(extracto__cuenta__nombre__startswith=TAG)
        props = CorrelacionPropuesta.objects.filter(transaccion__in=txs)
        CorrelacionEvento.objects.filter(propuesta__in=props).delete()
        props.delete()
        SoportePagoCorreo.objects.filter(asunto__contains=TAG).delete()
        MovimientoBancarioAplicacion.objects.filter(transaccion__in=txs).delete()
        txs.delete()
        carteras = Cartera.objects.filter(numero_factura__startswith=TAG)
        SincronizacionBancaria.objects.filter(
            factura_uuid__in=list(carteras.values_list("factura_uuid", flat=True))
        ).delete()
        PagoCliente.objects.filter(cartera__in=carteras).delete()
        carteras.delete()
        Factura.objects.filter(numero__startswith=TAG).delete()
        Cliente.objects.filter(razon_social__startswith=TAG).delete()
        ExtractoBancario.objects.filter(cuenta__nombre__startswith=TAG).delete()
        CuentaBancaria.objects.filter(nombre__startswith=TAG).delete()

    limpiar()
    ctx.cleanup(limpiar)
    cuenta = CuentaBancaria.objects.create(
        nombre=f"{TAG} Ahorros", banco="DAVIVIENDA", tipo="AHORROS", numero="0000097531"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=1, anio=2020, saldo_inicial=0, saldo_final=0
    )

    def tx(valor, desc):
        return TransaccionBancaria.objects.create(
            extracto=extracto, fecha=hoy, descripcion=f"{desc} {TAG}", valor=Decimal(valor), saldo=0
        )

    t1, t2 = tx("7777777.00", "TRANSF CLIENTE"), tx("555555.00", "ABONO ACH")
    soporte = SoportePagoCorreo.objects.create(
        sha256=hashlib.sha256(f"{TAG}-s1".encode()).hexdigest(),
        clase="COMPROBANTE_PAGO",
        remitente="tesoreria@cliente.test",
        asunto=f"Pago factura {TAG}-F1",
        recibido_en=timezone.now() - dt.timedelta(days=1),
        sentido="ENTRADA",
        monto=Decimal("7777777.00"),
        fecha_pago=hoy,
        cuenta_bancaria=cuenta,
    )
    cliente = {
        "uuid": "00000000-0000-0000-0000-000000000000",
        "nombre": f"{TAG} Cliente",
        "documento": "900000001",
    }
    asign = [{"factura_uuid": "x", "monto": "7777777.00", "numero": f"{TAG}-F1"}]

    def propuesta(t, s, resultado, asignaciones, motivo):
        ev = {
            "movimiento": {"uuid": str(t.uuid)},
            "lectura_extracto": {
                "cliente": None,
                "asignaciones": [],
                "confianza": "SIN_CLIENTE",
                "razones": [],
            },
            "lectura_con_soporte": {
                "cliente": cliente if s else None,
                "asignaciones": asignaciones,
                "confianza": "EXACTA" if s else "SIN_CLIENTE",
                "razones": ["el valor del soporte coincide con el movimiento"] if s else [],
            },
            "soporte": {
                "uuid": str(s.uuid),
                # misma forma que produce el motor (senales con fuerza, diferencias como dict)
                "senales": [
                    {"codigo": "MONTO", "fuerza": "fuerte", "texto": "El valor coincide exacto"},
                    {"codigo": "FECHA", "fuerza": "media", "texto": "La fecha cae en la ventana"},
                ],
                "diferencias": {"diferencia_valor": "0.00", "dias_entre_fechas": 0},
                "ambiguo": False,
            }
            if s
            else None,
            "motivo_buzon": motivo,
        }
        return CorrelacionPropuesta.objects.create(
            transaccion=t,
            soporte=s,
            resultado=resultado,
            motivo_buzon=motivo,
            banda="FUERTE" if s else "",
            valor_movimiento=t.valor,
            asignaciones=asignaciones,
            evidencia=ev,
            reglas_version="ui",
            huella=hashlib.sha256(str(t.uuid).encode()).hexdigest(),
            cliente_uuid=None,
        )

    p1 = propuesta(t1, soporte, "RESUELTO_CON_SOPORTE", asign, "SIN_CLIENTE")
    p2 = propuesta(t2, None, "REVISION_MANUAL", [], "SIN_CLIENTE")

    # Fase 5: propuesta ya confirmada sobre una venta real de prueba, para aplicarla a Cartera desde la UI.
    empresa = Empresa.objects.first()
    cli = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900000977",
        razon_social=f"{TAG} Cliente Aplicar",
        regimen_tributario="ORDINARIO",
        activo=True,
    )
    fac = Factura.objects.create(
        numero=f"{TAG}-F3",
        consecutivo=3,
        naturaleza=Factura.Naturaleza.VENTA,
        fecha_emision=timezone.now(),
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cli.numero_documento,
        receptor_razon_social=cli.razon_social,
        cliente_uuid=cli.uuid,
        subtotal=Decimal("1000000.00"),
        total=Decimal("1000000.00"),
    )
    cartera3 = Cartera.objects.create(
        cliente=cli,
        numero_factura=f"{TAG}-F3",
        factura_uuid=fac.uuid,
        fecha_emision=hoy,
        fecha_vencimiento=hoy + dt.timedelta(days=30),
        valor_total=Decimal("1000000.00"),
    )
    t3 = tx("333333.00", "PAGO PROVEEDOR")
    p3 = propuesta(
        t3,
        None,
        "CLARO_POR_EXTRACTO",
        [{"factura_uuid": str(fac.uuid), "monto": "333333.00", "numero": f"{TAG}-F3"}],
        "",
    )
    p3.cliente_uuid = cli.uuid
    p3.estado = CorrelacionPropuesta.Estado.CONFIRMADA
    p3.save(update_fields=["cliente_uuid", "estado"])
    pagos_antes = PagoCliente.objects.exclude(cartera=cartera3).count()

    salida = Path(tempfile.mkdtemp(prefix="ui-correlacion-"))
    entorno = {
        **os.environ,
        "UI_BASE": ctx.base,
        "UI_ADMIN": ctx.admin.get_username(),
        "UI_VISOR": ctx.visor.get_username(),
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

    # Lo que quedo en la BD tras los clics
    p1.refresh_from_db()
    p2.refresh_from_db()
    soporte.refresh_from_db()
    ctx.check("P1 confirmada de nuevo tras revertir", p1.estado == "CONFIRMADA", p1.estado)
    ctx.check("el soporte quedo vinculado al movimiento", soporte.transaccion_id == t1.id)
    ctx.check(
        "P2 rechazada con el motivo escrito",
        p2.estado == "RECHAZADA" and TAG in p2.motivo_estado,
        p2.motivo_estado,
    )
    acciones = list(CorrelacionEvento.objects.filter(propuesta=p1).values_list("accion", flat=True))
    ctx.check(
        "eventos de P1: confirmar, revertir, confirmar",
        acciones == ["CONFIRMAR", "REVERTIR", "CONFIRMAR"],
        acciones,
    )
    ctx.check(
        "confirmar/rechazar no crearon pagos de Cartera",
        PagoCliente.objects.exclude(cartera=cartera3).count() == pagos_antes,
    )
    ctx.check(
        "confirmar/rechazar no crearon aplicaciones bancarias",
        not MovimientoBancarioAplicacion.objects.filter(transaccion__in=[t1, t2]).exists(),
    )
    p3.refresh_from_db()
    cartera3.refresh_from_db()
    ctx.check("P3 aplicada en Cartera", p3.estado_aplicacion == "APLICADA", p3.estado_aplicacion)
    pagos3 = list(
        PagoCliente.objects.filter(cartera=cartera3).values_list("origen", "monto", "fecha")
    )
    ctx.check(
        "un solo abono BANCOS por $333.333 con la fecha del movimiento",
        pagos3 == [("BANCOS", Decimal("333333.00"), hoy)],
        pagos3,
    )
    ctx.check(
        "saldo de la factura de prueba", cartera3.saldo == Decimal("666667.00"), cartera3.saldo
    )
    apl3 = list(MovimientoBancarioAplicacion.objects.filter(transaccion=t3))
    ctx.check(
        "la aplicacion bancaria queda ligada a la propuesta",
        len(apl3) == 1 and apl3[0].propuesta_correlacion_id == p3.pk,
        len(apl3),
    )
    print(f"Capturas: {salida}")
