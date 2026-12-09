"""
Prueba de interfaz de la Fase 2 (visita tecnica y preinstalacion) en Chrome real (Playwright).

Cubre: registrar la visita con foto y marcarla realizada, recursos verificados, diferencia frente a la
cotizacion (decision con motivo), pendiente critico, generar y aprobar el acta, enlace al PDF y que
la pantalla muestre los bloqueos mientras falte algo. Verifica en BD que el acta quedo aprobada con
su PDF y que la cotizacion no cambio.
El navegador corre en un python con playwright (UI_PLAYWRIGHT_PYTHON o %TEMP%/pw-ui/Scripts/python.exe);
sin el, este smoke se omite con aviso.

Uso: .venv/Scripts/python.exe scripts/smoke_http.py scripts/smokes/ui_proyectos_preinstalacion.py
Limpieza por nombre `UIPRE`.
"""

import datetime as dt
import json
import os
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path

TAG = "UIPRE"
RAIZ = Path(__file__).resolve().parents[2]
DRIVER = RAIZ / "scripts" / "ui" / "proyectos_preinstalacion_navegador.py"


def _python_navegador() -> Path | None:
    for c in (
        os.environ.get("UI_PLAYWRIGHT_PYTHON", ""),
        str(Path(tempfile.gettempdir()) / "pw-ui" / "Scripts" / "python.exe"),
    ):
        if c and Path(c).exists():
            return Path(c)
    return None


def run(ctx):
    py = _python_navegador()
    if py is None:
        print("SIN NAVEGADOR: defina UI_PLAYWRIGHT_PYTHON (python con playwright). Se omite.")
        ctx.check("navegador disponible (omitido si falta)", True)
        return

    from apps.cotizaciones.models import Cotizacion, CotizacionItem
    from apps.proyectos.models import ActaPreinstalacion, Proyecto

    cot = Cotizacion.objects.create(
        numero_cotizacion=f"{TAG}-1",
        codigo_unico=f"{TAG}-1",
        fecha_vencimiento=dt.date.today(),
        tercero_nombre=f"{TAG} cliente",
        estado=Cotizacion.Estado.APROBADA,
    )
    for orden, (tipo, desc, cant) in enumerate(
        [
            ("PRODUCTO", "Camara IP", "4"),
            ("MATERIAL", "Cable UTP", "300"),
            ("SERVICIO", "Instalacion", "1"),
        ]
    ):
        CotizacionItem.objects.create(
            cotizacion=cot, tipo_item=tipo, descripcion=desc, cantidad=Decimal(cant),
            costo_unitario=Decimal("100"), porcentaje_utilidad=Decimal("10"),
            precio_unitario_venta=Decimal("110"), subtotal_linea=Decimal("110") * Decimal(cant), orden=orden,
        )  # fmt: skip
    antes = list(cot.items.values_list("cantidad", "subtotal_linea"))
    pry = Proyecto.objects.create(
        nombre=f"{TAG} proyecto",
        fase_actual="PLANEACION",
        cliente_nombre=f"{TAG} cliente",
        cotizacion=cot,
    )

    def limpiar():
        from apps.core.eliminacion import eliminar_en_cascada

        for p in Proyecto.objects.filter(nombre__startswith=TAG):
            eliminar_en_cascada(p)
        Cotizacion.objects.filter(numero_cotizacion__startswith=TAG).delete()

    ctx.cleanup(limpiar)

    salida = Path(tempfile.mkdtemp(prefix="ui-proyectos-preinstalacion-"))
    env = {
        **os.environ, "UI_BASE": ctx.base, "UI_ADMIN": ctx.admin.get_username(), "UI_PASS": ctx._clave,
        "UI_OUT": str(salida), "UI_PROXY_HTTPS": "1" if ctx.proxy_https else "", "UI_TAG": TAG,
    }  # fmt: skip
    p = subprocess.run(
        [str(py), "-I", str(DRIVER)], env=env, capture_output=True, text=True, timeout=600
    )
    n = 0
    for linea in p.stdout.splitlines():
        if linea.startswith("CHECK "):
            d = json.loads(linea[6:])
            n += 1
            ctx.check(d["nombre"], d["ok"], d["detalle"])
    if not n:
        print(p.stderr[-2500:])
    ctx.check("el navegador ejecuto las pruebas", n > 0)

    acta = ActaPreinstalacion.objects.filter(proyecto=pry, estado="APROBADA").first()
    ctx.check("BD: acta aprobada con PDF", bool(acta and acta.pdf), str(acta))
    if acta:
        ctx.check(
            "BD: el PDF es un PDF y no lleva precios",
            acta.pdf.read(5) == b"%PDF-" and "110" not in str(acta.contenido["recursos"]),
        )
        ctx.check(
            "BD: una diferencia aprobada con motivo",
            acta.contenido["diferencias"][0]["estado"] == "APROBADA"
            and acta.contenido["diferencias"][0]["motivo"] != "",
        )
    ctx.check(
        "BD: la cotizacion no cambio",
        list(cot.items.values_list("cantidad", "subtotal_linea")) == antes,
    )
    print(f"Capturas: {salida}")
