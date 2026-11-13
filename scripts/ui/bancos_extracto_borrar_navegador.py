"""
Conductor de navegador para scripts/smokes/ui_bancos_extracto_borrar.py (Playwright, Chrome headless).
Imprime lineas `CHECK {json}`. Usuarios y clave vienen del entorno del smoke.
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
DIALOGOS = []


def check(nombre, ok, detalle=""):
    print(
        "CHECK " + json.dumps({"nombre": nombre, "ok": bool(ok), "detalle": str(detalle)[:300]}),
        flush=True,
    )


def pagina(browser, usuario):
    cab = {"X-Forwarded-Proto": "https"} if PROXY else {}
    ctx = browser.new_context(
        viewport={"width": 1366, "height": 800}, extra_http_headers=cab, locale="es-CO"
    )
    ctx.set_default_timeout(15000)
    p = ctx.new_page()
    p.errores = []
    p.on("pageerror", lambda e: p.errores.append(str(e)))
    p.on("response", lambda r: p.errores.append(f"{r.status} {r.url}") if r.status >= 500 else None)
    p.on("dialog", lambda d: (DIALOGOS.append(d.message), d.accept()))
    p.goto(f"{BASE}/login/")
    p.fill("input[name=username]", usuario)
    p.fill("input[name=password]", CLAVE)
    p.click("button[type=submit], input[type=submit]")
    p.wait_for_load_state("networkidle")
    if "ejercicio" in p.url or p.locator("form[action*='ejercicio']").count():
        p.locator("form[action*='ejercicio'] button, button:has-text('2026')").first.click()
        p.wait_for_load_state("networkidle")
    return ctx, p


def abrir_extractos(p):
    p.goto(f"{BASE}/")
    p.wait_for_load_state("networkidle")
    p.locator("a:has-text('Bancos'), button:has-text('Bancos')").first.click()
    p.wait_for_selector("#tab-extractos", state="visible", timeout=20000)
    p.click("#tab-extractos")
    p.wait_for_timeout(600)
    buscador = p.locator("#tab-pane-extractos input[type=search]").first
    buscador.fill(TAG)
    p.wait_for_selector(f"#tabla-extractos-bancarios tr:has-text('{TAG}')", timeout=20000)
    return p.locator("#tabla-extractos-bancarios tr", has_text=TAG).first


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            c, op = pagina(browser, os.environ["UI_OPERADOR"])
            fila = abrir_extractos(op)
            check(
                "OPERADOR no ve la papelera", not fila.locator(".btn-delete-extracto").is_visible()
            )
            c.close()

            c, p = pagina(browser, os.environ["UI_ADMIN"])
            fila = abrir_extractos(p)
            fila.locator(".btn-delete-extracto").click()
            p.wait_for_selector(".swal2-confirm", timeout=5000)
            p.click(".swal2-confirm")  # primera confirmacion
            p.wait_for_timeout(800)
            p.wait_for_selector(".swal2-popup", timeout=8000)
            aviso = p.locator(".swal2-popup").first.inner_text()
            p.screenshot(path=str(OUT / "aviso.png"))
            check(
                "el aviso dice lo que se deshace",
                "$250.000" in aviso and "soporte" in aviso and "propuesta" in aviso,
                aviso,
            )
            check("el aviso no muestra 'forzar=true'", "forzar=true" not in aviso, aviso)
            p.click(".swal2-confirm")
            p.wait_for_timeout(1500)
            check(
                "el extracto sale de la lista",
                p.locator("#tabla-extractos-bancarios tr", has_text=TAG).count() == 0,
            )
            check("sin errores de pagina ni 5xx", not p.errores, p.errores[:3])
            c.close()
        except Exception as exc:  # noqa: BLE001
            check("flujo sin excepcion", False, f"{type(exc).__name__}: {str(exc)[:250]}")
            traceback.print_exc(file=sys.stderr)
        check("ningun dialogo nativo", not DIALOGOS, DIALOGOS)
        browser.close()


if __name__ == "__main__":
    main()
