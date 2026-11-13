"""
Conductor de navegador para scripts/smokes/ui_bancos_correlacion.py (Playwright, Chrome headless).
Imprime lineas `CHECK {json}`. Usuarios y clave vienen del entorno del smoke (sin credenciales propias).
"""

import json
import os
import sys
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ["UI_BASE"].rstrip("/")
OUT = Path(os.environ["UI_OUT"])
TAG = os.environ["UI_TAG"]
CLAVE = os.environ["UI_PASS"]
PROXY = bool(os.environ.get("UI_PROXY_HTTPS"))
DIALOGOS_NATIVOS = []


def check(nombre, ok, detalle=""):
    print(
        "CHECK " + json.dumps({"nombre": nombre, "ok": bool(ok), "detalle": str(detalle)[:300]}),
        flush=True,
    )


def paso(nombre, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        check(f"{nombre}: sin excepcion", False, f"{type(exc).__name__}: {str(exc)[:250]}")
        traceback.print_exc(file=sys.stderr)


def nueva_pagina(browser, usuario, ancho=1366, alto=800):
    cabeceras = {"X-Forwarded-Proto": "https"} if PROXY else {}
    ctx = browser.new_context(
        viewport={"width": ancho, "height": alto}, extra_http_headers=cabeceras, locale="es-CO"
    )
    ctx.set_default_timeout(15000)
    p = ctx.new_page()
    p.consola, p.fallos = [], []
    p.on("console", lambda m: p.consola.append(m.text) if m.type == "error" else None)
    p.on("pageerror", lambda e: p.consola.append(f"pageerror: {e}"))
    p.on("response", lambda r: p.fallos.append(f"{r.status} {r.url}") if r.status >= 500 else None)
    p.on("dialog", lambda dlg: (DIALOGOS_NATIVOS.append(dlg.message), dlg.accept()))
    p.goto(f"{BASE}/login/")
    p.fill("input[name=username]", usuario)
    p.fill("input[name=password]", CLAVE)
    p.click("button[type=submit], input[type=submit]")
    p.wait_for_load_state("networkidle")
    if "ejercicio" in p.url or p.locator("form[action*='ejercicio']").count():
        p.locator("form[action*='ejercicio'] button, button:has-text('2026')").first.click()
        p.wait_for_load_state("networkidle")
    return ctx, p


def abrir_bandeja(p, estado=None):
    p.goto(f"{BASE}/")
    p.wait_for_load_state("networkidle")
    p.locator("a:has-text('Bancos'), button:has-text('Bancos')").first.click()
    p.wait_for_selector("#tab-correlacion", state="visible", timeout=20000)
    p.click("#tab-correlacion")
    if estado:
        p.wait_for_timeout(500)
        p.select_option("#bancos-corr-estado", estado)
    p.wait_for_selector(f"#bancos-corr-cuerpo tr:has-text('{TAG}')", timeout=20000)


def fila(p, texto):
    return p.locator("#bancos-corr-cuerpo tr", has_text=texto).first


def abrir_detalle(p, texto):
    fila(p, texto).locator("button:has-text('Ver evidencia')").click()
    p.wait_for_selector("#bancos-corr-detalle.show", timeout=10000)
    p.wait_for_timeout(400)


def aceptar_modal(p):
    p.wait_for_selector(".swal2-confirm", timeout=5000)
    p.click(".swal2-confirm")


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx, p = nueva_pagina(browser, os.environ["UI_ADMIN"])

        def bandeja():
            abrir_bandeja(p)
            f1 = fila(p, "TRANSF CLIENTE").inner_text()
            check(
                "la bandeja muestra la propuesta con soporte", "Resuelto con el soporte" in f1, f1
            )
            check("monto COP sin decimales y con punto de miles", "$7.777.777" in f1, f1)
            check(
                "la propuesta sin soporte aparece por revisar",
                "Requiere revisión" in fila(p, "ABONO ACH").inner_text(),
            )
            p.wait_for_timeout(500)  # fin de la transicion .fade de la pestaña
            tabs = p.evaluate(
                "[...document.querySelectorAll('#bancos-tabs .nav-link')]"
                ".map(b => Math.round(b.getBoundingClientRect().top))"
            )
            check("las pestañas de Bancos caben en una línea a 1366px", len(set(tabs)) == 1, tabs)
            p.screenshot(path=str(OUT / "bandeja.png"))

        def confirmar():
            abrir_detalle(p, "TRANSF CLIENTE")
            # textContent: innerText devuelve los titulos en mayusculas (text-transform del CSS)
            cuerpo = p.locator("#bancos-corr-cuerpo-detalle").text_content()
            check(
                "el detalle muestra movimiento, facturas y soporte",
                all(
                    t in cuerpo
                    for t in ("Movimiento del extracto", f"{TAG}-F1", "tesoreria@cliente.test")
                ),
                cuerpo[:200],
            )
            check(
                "las senales se leen como texto (no [object Object])",
                "El valor coincide exacto" in cuerpo and "[object Object]" not in cuerpo,
            )
            check(
                "el titulo del detalle lleva el valor",
                "$7.777.777" in p.inner_text("#bancos-corr-titulo"),
            )
            p.screenshot(path=str(OUT / "detalle.png"))
            p.click("#bancos-corr-confirmar")
            p.wait_for_selector("#bancos-corr-subtitulo:has-text('Confirmada')", timeout=10000)
            check("confirmar deja la propuesta confirmada", True)
            check("tras confirmar se ofrece revertir", p.is_visible("#bancos-corr-revertir"))
            check("tras confirmar no se ofrece rechazar", not p.is_visible("#bancos-corr-rechazar"))

        def revertir():
            p.click("#bancos-corr-revertir")
            err = p.inner_text("#bancos-corr-error")
            check(
                "revertir sin motivo muestra el error junto al campo", "motivo" in err.lower(), err
            )
            p.fill("#bancos-corr-motivo", f"Revision {TAG}")
            p.click("#bancos-corr-revertir")
            aceptar_modal(p)
            p.wait_for_selector("#bancos-corr-subtitulo:has-text('Por revisar')", timeout=10000)
            hist = p.locator("#bancos-corr-cuerpo-detalle").inner_text()
            check(
                "el historial muestra confirmar y revertir con el motivo",
                "Confirmó" in hist and "Revirtió" in hist and f"Revision {TAG}" in hist,
                hist[-300:],
            )
            p.click("#bancos-corr-confirmar")  # se deja confirmada para el chequeo de BD
            p.wait_for_selector("#bancos-corr-subtitulo:has-text('Confirmada')", timeout=10000)
            p.locator("#bancos-corr-detalle .btn-close").click()
            p.wait_for_timeout(500)

        def rechazar():
            abrir_detalle(p, "ABONO ACH")
            cuerpo = p.locator("#bancos-corr-cuerpo-detalle").inner_text()
            check("sin soporte lo dice", "Ningún soporte del correo" in cuerpo)
            p.click("#bancos-corr-rechazar")
            check(
                "rechazar sin motivo no envia",
                "motivo" in p.inner_text("#bancos-corr-error").lower(),
            )
            p.fill("#bancos-corr-motivo", f"No es un cobro {TAG}")
            p.click("#bancos-corr-rechazar")
            aceptar_modal(p)
            p.wait_for_selector("#bancos-corr-subtitulo:has-text('Rechazada')", timeout=10000)
            check("rechazada: ya no hay acciones", not p.is_visible("#bancos-corr-acciones"))
            p.locator("#bancos-corr-detalle .btn-close").click()
            p.wait_for_timeout(600)
            check(
                "la rechazada sale de la bandeja de por revisar",
                p.locator("#bancos-corr-cuerpo tr", has_text="ABONO ACH").count() == 0,
            )

        def filtro():
            p.select_option("#bancos-corr-estado", "TODAS")
            p.wait_for_timeout(800)
            check(
                "el filtro Todas muestra las tres de la prueba",
                p.locator("#bancos-corr-cuerpo tr", has_text=TAG).count() == 3,
            )

        def aplicar():
            p.select_option("#bancos-corr-estado", "CONFIRMADA")
            p.wait_for_timeout(800)
            f3 = fila(p, "PAGO PROVEEDOR").inner_text()
            check("la confirmada dice «Sin aplicar en Cartera»", "Sin aplicar en Cartera" in f3, f3)
            abrir_detalle(p, "PAGO PROVEEDOR")
            check("se ofrece aplicar el pago", p.is_visible("#bancos-corr-aplicar"))
            check("no se ofrece reintentar", not p.is_visible("#bancos-corr-reintentar"))
            p.click("#bancos-corr-aplicar")
            p.wait_for_selector(".swal2-confirm", timeout=5000)
            texto_modal = p.locator(".swal2-popup").first.inner_text()
            check(
                "la confirmacion dice cuanto y en que factura",
                "$333.333" in texto_modal and f"{TAG}-F3" in texto_modal,
                texto_modal,
            )
            aceptar_modal(p)
            p.wait_for_selector("#bancos-corr-subtitulo:has-text('Pago aplicado')", timeout=10000)
            cuerpo = p.locator("#bancos-corr-cuerpo-detalle").text_content()
            check(
                "el detalle muestra lo aplicado en Cartera",
                "Pago en Cartera" in cuerpo and f"{TAG}-F3" in cuerpo and "$333.333" in cuerpo,
                cuerpo[-300:],
            )
            check("historial: aplico el pago", "Aplicó el pago en Cartera" in cuerpo)
            check(
                "aplicada: ya no se ofrece aplicar ni revertir",
                not p.is_visible("#bancos-corr-aplicar")
                and not p.is_visible("#bancos-corr-revertir"),
            )
            p.screenshot(path=str(OUT / "aplicada.png"))
            p.locator("#bancos-corr-detalle .btn-close").click()
            p.wait_for_timeout(500)
            p.select_option("#bancos-corr-aplicacion", "APLICADA")
            p.wait_for_timeout(800)
            check(
                "el filtro «Pago aplicado» la muestra",
                "Pago aplicado" in fila(p, "PAGO PROVEEDOR").inner_text(),
            )
            p.select_option("#bancos-corr-aplicacion", "")

        def diferencias():
            p.click("#bancos-corr-ver-diferencias")
            p.wait_for_selector("#bancos-dif-vista:not(.d-none)", timeout=5000)
            p.wait_for_function(
                "document.getElementById('bancos-dif-aviso').textContent.includes('movimientos')",
                timeout=60000,
            )
            check("Diferencias oculta las propuestas", not p.is_visible("#bancos-corr-tabla"))
            cuerpo = p.locator("#bancos-dif-cuerpo").inner_text()
            check(
                "movimiento de la prueba sin soporte, con su conciliacion bancaria",
                "ABONO ACH" in cuerpo and "Sin aplicar" in cuerpo,
                cuerpo[:300],
            )
            check(
                "contadores de las tres bandejas",
                all(
                    p.inner_text(f"#bancos-dif-n-{b}").strip().isdigit()
                    for b in ("movimientos_sin_soporte", "soportes_sin_movimiento", "discrepancias")
                ),
            )
            p.click("#bancos-dif-vista [data-bandeja='discrepancias']")
            p.wait_for_timeout(300)
            check(
                "la bandeja de discrepancias muestra su encabezado",
                "Diferencia" in p.inner_text("#bancos-dif-cabecera"),
            )
            href = p.get_attribute("#bancos-dif-exportar", "href")
            r = p.request.get(BASE + href if href.startswith("/") else href)
            check(
                "exportar descarga un Excel",
                r.status == 200 and "spreadsheetml" in r.headers.get("content-type", ""),
                f"{r.status} {r.headers.get('content-type')}",
            )
            p.screenshot(path=str(OUT / "diferencias.png"))
            p.click("#bancos-corr-ver-propuestas")
            p.wait_for_selector("#bancos-corr-vista-propuestas:not(.d-none)", timeout=5000)

        for n, fn in (
            ("bandeja", bandeja),
            ("confirmar", confirmar),
            ("revertir", revertir),
            ("rechazar", rechazar),
            ("filtro", filtro),
            ("aplicar", aplicar),
            ("diferencias", diferencias),
        ):
            paso(n, fn)
        check("sin errores de consola (admin)", not p.consola, p.consola[:3])
        check("sin respuestas 5xx (admin)", not p.fallos, p.fallos[:3])
        ctx.close()

        def visor():
            c2, v = nueva_pagina(browser, os.environ["UI_VISOR"])
            abrir_bandeja(v, "TODAS")
            check("VISOR no ve «Actualizar propuestas»", not v.is_visible("#bancos-corr-proponer"))
            abrir_detalle(v, "TRANSF CLIENTE")
            check(
                "VISOR ve la evidencia pero no las acciones",
                not v.is_visible("#bancos-corr-acciones"),
            )
            check("sin errores de consola (visor)", not v.consola, v.consola[:3])
            c2.close()

        def movil():
            c3, m = nueva_pagina(browser, os.environ["UI_ADMIN"], 390, 844)
            abrir_bandeja(m, "TODAS")
            abrir_detalle(m, "TRANSF CLIENTE")
            ancho = m.evaluate(
                "document.getElementById('bancos-corr-detalle').getBoundingClientRect().width"
            )
            check("en movil el detalle cabe en la pantalla", ancho <= 390, ancho)
            m.screenshot(path=str(OUT / "movil.png"))
            c3.close()

        paso("visor", visor)
        paso("movil", movil)
        check(
            "ningun dialogo nativo del navegador (alert/confirm)",
            not DIALOGOS_NATIVOS,
            DIALOGOS_NATIVOS,
        )
        browser.close()


if __name__ == "__main__":
    main()
