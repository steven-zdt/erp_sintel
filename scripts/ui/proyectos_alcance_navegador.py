"""
Conductor de navegador para scripts/smokes/ui_proyectos_alcance.py (Playwright, Chrome headless).
Se ejecuta con el python que tiene playwright; imprime lineas `CHECK {json}`.
UI_MODO=editar: llena la ficha de alcance y guarda con «Continuar».
UI_MODO=confirmado: con el alcance confirmado, registra un cambio con motivo (v2).
Las credenciales vienen del entorno del smoke; este archivo no lleva ninguna.
"""

import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ["UI_BASE"].rstrip("/")
OUT = Path(os.environ["UI_OUT"])
TAG = os.environ["UI_TAG"]
MODO = os.environ["UI_MODO"]
PROXY = bool(os.environ.get("UI_PROXY_HTTPS"))


def check(nombre, ok, detalle=""):
    print(
        "CHECK " + json.dumps({"nombre": nombre, "ok": bool(ok), "detalle": str(detalle)[:500]}),
        flush=True,
    )


with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    c = b.new_context(
        viewport={"width": 1366, "height": 1000},
        locale="es-CO",
        extra_http_headers={"X-Forwarded-Proto": "https"} if PROXY else {},
    )
    c.set_default_timeout(15000)
    pg = c.new_page()
    errores = []
    pg.on("pageerror", lambda e: errores.append(str(e)))
    pg.on("response", lambda r: errores.append(f"{r.status} {r.url}") if r.status >= 500 else None)
    try:
        pg.goto(f"{BASE}/login/")
        pg.fill("input[name=username]", os.environ["UI_ADMIN"])
        pg.fill("input[name=password]", os.environ["UI_PASS"])
        pg.click("button[type=submit], input[type=submit]")
        pg.wait_for_load_state("networkidle")
        if pg.locator("form[action*='ejercicio']").count():
            pg.locator("form[action*='ejercicio'] button, button:has-text('2026')").first.click()
            pg.wait_for_load_state("networkidle")
        pg.goto(f"{BASE}/")
        pg.wait_for_load_state("networkidle")
        pg.locator("a:has-text('Proyectos'), button:has-text('Proyectos')").first.click()
        pg.wait_for_timeout(2000)
        pg.locator("input[type=search]:visible").first.fill(f"{TAG} edicion")
        pg.wait_for_timeout(1500)
        pg.locator(f"#tabla-proyectos tr:has-text('{TAG} edicion')").first.click()
        pg.wait_for_selector("#pry-alcance-ficha", state="attached", timeout=20000)
        pg.wait_for_timeout(1500)
        if MODO == "confirmado":
            pg.locator("#node-step-1").click()
            pg.wait_for_timeout(1000)
        visible = pg.locator("#pry-alcance-ficha").is_visible()
        check(
            "la ficha de alcance es visible en la fase 1"
            if MODO == "editar"
            else "ficha visible (confirmado)",
            visible,
        )
        check(
            "el paso se llama '1. Alcance del proyecto'",
            pg.locator("#node-step-1 .step-label").inner_text().strip()
            == "1. Alcance del proyecto",
            pg.locator("#node-step-1 .step-label").inner_text(),
        )
        pg.locator("#pry-alcance-ficha").scroll_into_view_if_needed()
        pg.screenshot(path=str(OUT / f"ficha_{MODO}_inicio.png"), full_page=False)

        if MODO == "editar":
            check(
                "ficha editable (no bloqueada)",
                not pg.evaluate("document.querySelector('#pry-alcance-ficha').disabled"),
            )
            pg.fill("#pry-contacto-nombre", "Ana Prueba")
            pg.fill("#pry-contacto-telefono", "3001234567")
            pg.fill("#pry-sitio-direccion", "Calle 100 # 15-20")
            pg.fill("#pry-sitio-municipio", "Bogota")
            pg.fill("#pry-sitio-departamento", "Cundinamarca")
            pg.fill("#proyecto-fecha-fin", "2027-06-30")
            pg.select_option("#pry-horario-coordinar", "false")
            pg.fill("#pry-horario-inicio", "08:00")
            pg.fill("#pry-horario-fin", "17:00")
            pg.check("#pry-dia-LUN")
            pg.check("#pry-dia-MIE")
            pg.check("#pry-tt-INSTALACION")
            pg.check("#pry-tt-MANTENIMIENTO_PREVENTIVO")
            pg.select_option("#pry-modalidad", "NORMAL")
            pg.select_option("#pry-req-permisos", "false")
            pg.fill("#pry-actividades", "Tender y certificar")
            pg.fill("#pry-exclusiones", "Obra civil")
            pg.screenshot(path=str(OUT / "ficha_editar_llena.png"), full_page=False)
            pg.locator("#btn-wizard-next").click()
            pg.wait_for_timeout(2500)
            fb = pg.locator("#form-proyecto-feedback")
            check(
                "guardado sin mensaje de error",
                (not fb.is_visible()) or fb.inner_text().strip() == "",
                fb.inner_text() if fb.count() else "",
            )
        else:
            check(
                "ficha bloqueada con alcance confirmado",
                pg.evaluate("document.querySelector('#pry-alcance-ficha').disabled"),
            )
            check(
                "muestra la version 1",
                pg.locator("#pry-alcance-version").inner_text().strip() == "1",
            )
            pg.locator("#pry-alcance-btn-cambiar").click()
            check(
                "al pedir cambio la ficha se habilita y aparece el motivo",
                (not pg.evaluate("document.querySelector('#pry-alcance-ficha').disabled"))
                and pg.locator("#pry-alcance-cambio").is_visible(),
            )
            # sin motivo: error del servidor, la ficha no cambia
            pg.fill("#pry-exclusiones", "Obra civil y pintura")
            pg.select_option("#pry-alc-tipo-cambio", "ACLARACION")
            pg.locator("#pry-alcance-btn-guardar-cambio").click()
            pg.wait_for_timeout(1500)
            msg = pg.locator("#pry-alcance-cambio-msg").inner_text()
            check("sin motivo se rechaza con mensaje", "motivo" in msg.lower(), msg)
            pg.fill("#pry-alc-motivo", "Se aclara que la pintura tambien queda excluida")
            pg.locator("#pry-alcance-btn-guardar-cambio").click()
            pg.wait_for_timeout(2000)
            msg = pg.locator("#pry-alcance-cambio-msg").inner_text()
            check(
                "cambio registrado con version 2",
                "versión 2" in msg or "version 2" in msg.lower(),
                msg,
            )
            check(
                "la ficha vuelve a bloquearse",
                pg.evaluate("document.querySelector('#pry-alcance-ficha').disabled"),
            )
            pg.locator("#pry-alcance-historial summary").click()
            pg.screenshot(path=str(OUT / "ficha_confirmado_cambio.png"), full_page=False)
            check(
                "el historial muestra la version 2",
                "v2" in pg.locator("#pry-alcance-historial-lista").inner_text(),
            )
    except Exception as exc:  # noqa: BLE001
        check("recorrido sin excepcion", False, f"{type(exc).__name__}: {str(exc)[:400]}")
        pg.screenshot(path=str(OUT / f"error_{MODO}.png"))
    check("sin errores JS ni 5xx", not errores, "; ".join(errores[:4]))
    b.close()
