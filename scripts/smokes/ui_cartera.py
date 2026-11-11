"""
Pruebas de interfaz de Cartera en un navegador real (Chrome headless via Playwright).

Cubre: botones a la vista por fila y por rol, registrar pago (validacion, confirmacion, saldo),
busqueda de comprobantes del correo (candidato -> confirmacion -> soporte), ver soporte de pago,
historial y reverso, estado de cuenta de un cliente (encabezado y fila), VISOR solo lectura y
vista de movil. El navegador corre en un venv aparte (variable UI_PLAYWRIGHT_PYTHON o
%TEMP%\\pw-ui\\Scripts\\python.exe); sin el, este smoke se omite con aviso.

Uso: .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\ui_cartera.py
Limpieza por nombre `UISMK`.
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
DRIVER = RAIZ / "scripts" / "ui" / "cartera_navegador.py"


def _python_navegador() -> Path | None:
    candidatos = [
        os.environ.get("UI_PLAYWRIGHT_PYTHON", ""),
        str(Path(tempfile.gettempdir()) / "pw-ui" / "Scripts" / "python.exe"),
    ]
    for c in candidatos:
        if c and Path(c).exists():
            return Path(c)
    return None


def run(ctx):
    from apps.bancos.models import SoportePagoCorreo
    from apps.clientes.models import Cartera, Cliente, PagoCliente, SoportePagoCartera
    from apps.clientes.services.cartera_mail_service import CarteraMailService
    from apps.facturas.models import Factura
    from apps.perfil.services.crud_service import PerfilCRUDService

    intercambio = os.environ.get("UI_INTERCAMBIO")  # carpeta compartida: el navegador corre fuera
    py = _python_navegador()
    if py is None and not intercambio:
        print("SIN NAVEGADOR: defina UI_PLAYWRIGHT_PYTHON (python con playwright). Se omite.")
        ctx.check("navegador disponible (omitido si falta)", True)
        return

    TAG = "UISMK"
    hoy = timezone.localdate()

    def cliente(doc, nombre):
        return Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento=doc,
            razon_social=f"{TAG} {nombre}",
            regimen_tributario="ORDINARIO",
            activo=True,
        )

    def factura(cli, numero, total, vence_en):
        return Factura.objects.create(
            numero=numero,
            prefijo=TAG,
            consecutivo=1,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza="VENTA",
            fecha_emision=timezone.now() - dt.timedelta(days=30),
            payment_due_date=hoy + dt.timedelta(days=vence_en),
            emisor_nit="900777012",
            emisor_razon_social="Emisor UI",
            receptor_nit=cli.numero_documento,
            receptor_razon_social=cli.razon_social,
            cliente_uuid=cli.uuid,
            subtotal=Decimal(total),
            impuestos=Decimal("0.00"),
            total=Decimal(total),
        )

    def soporte(sha, monto, nit, uid):
        return SoportePagoCorreo.objects.create(
            sha256=hashlib.sha256(sha.encode()).hexdigest(),
            clase="COMPROBANTE_PAGO",
            remitente="notificaciones@banco.test",
            asunto=f"Comprobante {TAG} {uid}",
            recibido_en=timezone.now() - dt.timedelta(days=2),
            nombre_adjunto="comprobante.pdf",
            monto=Decimal(monto),
            fecha_pago=hoy - dt.timedelta(days=3),
            documento_tercero=nit,
            sentido="ENTRADA",
            message_uid=uid,
        )

    alfa, beta = cliente("900880001", "Alfa"), cliente("900880002", "Beta")
    f1 = factura(alfa, f"{TAG}-F1", "2000000.00", -5)  # vencida, sin pago: flujo de pago manual
    f2 = factura(alfa, f"{TAG}-F2", "1000000.00", 15)  # con pago parcial confirmado desde correo
    f3 = factura(alfa, f"{TAG}-F3", "3000000.00", 15)  # con candidato del correo sin confirmar
    g1 = factura(beta, f"{TAG}-G1", "500000.00", 10)  # otro cliente (aislamiento del PDF)

    perfil = PerfilCRUDService.perfil_de(ctx.admin)
    CarteraMailService.confirmar(
        soporte_uuid=soporte("ui-f2", "400000", alfa.numero_documento, 9001).uuid,
        aplicaciones=[{"cartera_uuid": f2.uuid, "valor": Decimal("400000")}],
        fecha=None,
        medio="TRANSFERENCIA",
        referencia=f"{TAG}-REF2",
        observaciones="",
        perfil=perfil,
    )
    soporte("ui-f3", "3000000", alfa.numero_documento, 9002)

    def limpiar():
        pagos = PagoCliente.objects.filter(cartera__numero_factura__startswith=TAG)
        pagos.filter(reversa_de__isnull=False).delete()
        pagos.delete()
        SoportePagoCartera.objects.filter(asunto__contains=TAG).delete()
        SoportePagoCorreo.objects.filter(asunto__contains=TAG).delete()
        Cartera.objects.filter(numero_factura__startswith=TAG).delete()
        Factura.objects.filter(prefijo=TAG).delete()
        Cliente.objects.filter(razon_social__startswith=TAG).delete()

    ctx.cleanup(limpiar)

    salida = Path(intercambio) if intercambio else Path(tempfile.mkdtemp(prefix="ui-cartera-"))
    salida.mkdir(parents=True, exist_ok=True)
    entorno = {
        **os.environ,
        "UI_BASE": ctx.base,
        "UI_ADMIN": ctx.admin.get_username(),
        "UI_VISOR": ctx.visor.get_username(),
        "UI_PASS": ctx._clave,
        "UI_OUT": str(salida),
        "UI_TAG": TAG,
        "UI_PROXY_HTTPS": "1" if ctx.proxy_https else "",
        "UI_NIT_ALFA": alfa.numero_documento,
        "UI_CLIENTE_ALFA": alfa.razon_social,
    }
    if intercambio:
        # Contenedor sin navegador: deja la entrada y espera la salida que escribe el conductor
        # del anfitrion (scripts/ui/cartera_navegador.py --intercambio); borra la entrada al final.
        import time

        for nombre in ("entrada.json", "salida.json"):
            (salida / nombre).unlink(missing_ok=True)
        claves = (
            "UI_BASE",
            "UI_ADMIN",
            "UI_VISOR",
            "UI_PASS",
            "UI_TAG",
            "UI_PROXY_HTTPS",
            "UI_NIT_ALFA",
            "UI_CLIENTE_ALFA",
        )
        (salida / "entrada.json").write_text(json.dumps({k: entorno[k] for k in claves}))
        ctx.cleanup(lambda: (salida / "entrada.json").unlink(missing_ok=True))
        print(f"Esperando al navegador del anfitrion en {salida} ...", flush=True)
        for _ in range(600):
            if (salida / "salida.json").exists():
                break
            time.sleep(1)
        archivo = salida / "salida.json"
        crudo = json.loads(archivo.read_text(encoding="utf-8")) if archivo.exists() else []
        texto = "".join("CHECK " + json.dumps(r) + "\n" for r in crudo)
        proceso = subprocess.CompletedProcess([], 0, texto, "")
    else:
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
    ctx.check(
        "el navegador ejecuto las pruebas", bool(resultados), proceso.stderr[-300:].strip() or ""
    )
    for r in resultados:
        ctx.check(r["nombre"], r["ok"], r.get("detalle", ""))
    print(f"Capturas y descargas: {salida}")

    # Los PDF bajados por el navegador: contenido y aislamiento por cliente
    from io import BytesIO

    from pypdf import PdfReader

    def texto_pdf(nombre):
        ruta = salida / nombre
        if not ruta.exists():
            return None
        return "\n".join(p.extract_text() for p in PdfReader(BytesIO(ruta.read_bytes())).pages)

    ec = texto_pdf("estado_cuenta_alfa.pdf")
    ctx.check(
        "PDF de estado de cuenta: trae las facturas del cliente y no las de otro",
        bool(ec) and f"{TAG}-F1" in ec and f"{TAG}-G1" not in ec and g1.numero not in ec,
        (ec or "")[:120],
    )
    sp = texto_pdf("soporte_f2.pdf")
    ctx.check(
        "PDF de soporte de pago: datos extraidos y confirmados",
        bool(sp) and "Datos confirmados" in sp and "extraídos del correo" in sp,
        (sp or "")[:120],
    )
    _ = (f1, f3)
