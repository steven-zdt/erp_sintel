"""
Conductor de navegador para scripts/smokes/ui_proyectos_preinstalacion.py (Playwright, Chrome).
Imprime lineas `CHECK {json}`. Las credenciales vienen del entorno del smoke.
"""

import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ["UI_BASE"].rstrip("/")
OUT = Path(os.environ["UI_OUT"])
TAG = os.environ["UI_TAG"]
PROXY = bool(os.environ.get("UI_PROXY_HTTPS"))
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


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
        pg.locator("input[type=search]:visible").first.fill(f"{TAG} proyecto")
        pg.wait_for_timeout(1500)
        pg.locator(f"#tabla-proyectos tr:has-text('{TAG} proyecto')").first.click()
        pg.wait_for_selector("#pry-preinstalacion", state="attached", timeout=20000)
        pg.wait_for_timeout(2000)
        check(
            "el tablero de preinstalacion es visible",
            pg.locator("#pry-preinstalacion").is_visible(),
        )
        bloq = pg.locator("#pry-pre-bloqueos").inner_text()
        check(
            "muestra lo que falta para Ejecucion",
            "visita tecnica" in bloq.lower() or "visita técnica" in bloq.lower(),
            bloq,
        )
        pg.screenshot(path=str(OUT / "pre_inicio.png"))

        # 1. Visita tecnica
        pg.locator("button[data-pre=visita-nueva]").click()
        pg.wait_for_selector("#pry-pre-v-hallazgos")
        pg.fill("#pry-pre-v-fecha_visita", "2026-12-01")
        pg.fill("#pry-pre-v-tecnico_nombre", "Tecnico UI")
        pg.fill("#pry-pre-v-hallazgos", "Cielo raso falso; tomas a 3 m")
        pg.locator("button[data-pre=visita-realizar]").click()
        pg.wait_for_timeout(1500)
        msg = pg.locator("#pry-pre-msg").inner_text()
        check(
            "sin foto no se puede marcar realizada (mensaje del servidor)",
            "fotograf" in msg.lower(),
            msg,
        )
        pg.set_input_files(
            "#pry-pre-a-archivo",
            files=[{"name": "sitio.png", "mimeType": "image/png", "buffer": PNG}],
        )
        pg.fill("#pry-pre-a-zona", "Lobby")
        pg.locator("button[data-pre=adjunto-agregar]").click()
        pg.wait_for_selector("#pry-pre-visita-activa a:has-text('sitio.png')")
        check("foto adjuntada y listada", True)
        pg.locator("button[data-pre=visita-realizar]").click()
        pg.wait_for_selector("#pry-pre-visitas-hechas:has-text('Visita realizada')")
        check("visita marcada como realizada", True)
        pg.screenshot(path=str(OUT / "pre_visita.png"))

        # 2. Diseno: zona, punto y plano
        pg.locator("button[data-bs-target='#pry-pre-diseno']").click()
        pg.wait_for_timeout(400)
        pg.fill("#pry-pre-z-nombre", "Lobby")
        pg.fill("#pry-pre-z-altura", "3.5")
        pg.locator("#pry-pre-z-agregar").click()
        pg.wait_for_selector("#pry-pre-zonas h6:has-text('Lobby')")
        check("zona creada", True)
        pg.locator("[data-zona-form] [data-pz=descripcion]").fill("Camara IP")
        pg.locator("[data-zona-form] [data-pz=cantidad]").fill("3")
        pg.locator("[data-zona-form] select[data-pz=cotizacion_item_uuid]").select_option(
            label="Camara IP (cot. 4.00)"
        )
        pg.locator("button[data-pre=punto-agregar]").click()
        pg.wait_for_selector("#pry-pre-zonas td:has-text('Camara IP')")
        check("punto agregado a la zona", True)
        pg.set_input_files(
            "[data-zona-adj] [data-pa=archivo]",
            files=[{"name": "plano.png", "mimeType": "image/png", "buffer": PNG}],
        )
        pg.locator("[data-zona-adj] [data-pa=descripcion]").fill("Plano piso 1")
        pg.locator("button[data-pre=zadj-agregar]").click()
        pg.wait_for_selector("#pry-pre-zonas a:has-text('plano.png')")
        check("plano de la zona adjuntado", True)
        pg.screenshot(path=str(OUT / "pre_diseno.png"))

        # 3. Recursos y diferencias
        pg.locator("button[data-bs-target='#pry-pre-recursos']").click()
        pg.wait_for_timeout(400)
        pg.select_option("#pry-pre-r-tipo", "EQUIPO")
        pg.fill("#pry-pre-r-desc", "Camara IP")
        pg.fill("#pry-pre-r-cant", "6")
        pg.select_option("#pry-pre-r-item", label="Camara IP (cot. 4.00)")
        pg.locator("#pry-pre-r-agregar").click()
        pg.wait_for_selector("#pry-pre-recursos-tbody td:has-text('Camara IP')")
        pg.select_option("#pry-pre-r-tipo", "MATERIAL")
        pg.fill("#pry-pre-r-desc", "Cable UTP")
        pg.fill("#pry-pre-r-cant", "300")
        pg.select_option("#pry-pre-r-item", label="Cable UTP (cot. 300.00)")
        pg.locator("#pry-pre-r-agregar").click()
        pg.wait_for_selector("#pry-pre-recursos-tbody td:has-text('Cable UTP')")
        dif = pg.locator("#pry-pre-diferencias").inner_text()
        check(
            "aparece la diferencia de cantidad (4 cotizadas, 6 verificadas)",
            "Cantidad distinta" in dif and "4.00" in dif and "6.00" in dif,
            dif.replace("\n", " "),
        )
        check(
            "no aparece diferencia del cable (coincide)",
            "Cable UTP" not in dif,
            dif.replace("\n", " "),
        )
        pg.locator("button[data-pre=dif-decidir][data-estado=APROBADA]").click()
        pg.wait_for_timeout(1000)
        check(
            "decidir sin motivo se rechaza",
            "motivo" in pg.locator("#pry-pre-msg").inner_text().lower(),
            pg.locator("#pry-pre-msg").inner_text(),
        )
        pg.fill("[data-motivo-dif]", "El cliente pidio dos camaras mas")
        pg.locator("button[data-pre=dif-decidir][data-estado=APROBADA]").click()
        pg.wait_for_selector("#pry-pre-diferencias .badge:has-text('APROBADA')")
        check("diferencia aprobada con motivo", True)
        pg.screenshot(path=str(OUT / "pre_recursos.png"))
        pg.locator("button[data-bs-target='#pry-pre-diseno']").click()
        pg.wait_for_timeout(400)
        alerta = pg.locator("#pry-pre-diseno-alertas").inner_text()
        check(
            "avisa que lo ubicado (3) no coincide con lo verificado (6)",
            "3 ubicado" in alerta and "6 verificado" in alerta,
            alerta,
        )

        # 5. Pendientes y acta
        pg.locator("button[data-bs-target='#pry-pre-acta']").click()
        pg.wait_for_timeout(400)
        pg.fill("#pry-pre-p-desc", "Permiso del edificio")
        pg.check("#pry-pre-p-critico")
        pg.locator("#pry-pre-p-agregar").click()
        pg.wait_for_selector("#pry-pre-pendientes:has-text('Permiso del edificio')")
        pg.locator("#pry-pre-acta-generar").click()
        pg.wait_for_selector("#pry-pre-acta-estado:has-text('borrador')")
        check("acta generada en borrador", True)
        check(
            "con un pendiente critico abierto se avisa",
            "critico" in pg.locator("#pry-pre-acta-bloqueos").inner_text().lower()
            or "crítico" in pg.locator("#pry-pre-acta-bloqueos").inner_text().lower(),
            pg.locator("#pry-pre-acta-bloqueos").inner_text(),
        )
        pg.locator("#pry-pre-acta-aprobar").click()
        pg.wait_for_timeout(1200)
        check(
            "no se aprueba con el pendiente critico",
            "aprobada." not in pg.locator("#pry-pre-acta-estado").inner_text(),
            pg.locator("#pry-pre-acta-estado").inner_text(),
        )
        pg.locator("button[data-pre=pend-estado]").click()
        pg.wait_for_timeout(800)
        pg.locator("#pry-pre-acta-generar").click()
        pg.wait_for_timeout(1000)
        pg.locator("#pry-pre-acta-aprobar").click()
        pg.wait_for_selector("#pry-pre-acta-estado:has-text('aprobada')")
        check(
            "acta aprobada",
            "aprobada" in pg.locator("#pry-pre-acta-estado").inner_text(),
            pg.locator("#pry-pre-acta-estado").inner_text(),
        )
        check("el enlace al PDF es visible", pg.locator("#pry-pre-acta-pdf").is_visible())
        check(
            "ya no hay bloqueos de preinstalacion", pg.locator("#pry-pre-bloqueos-wrap").is_hidden()
        )
        pg.screenshot(path=str(OUT / "pre_acta.png"))
    except Exception as exc:  # noqa: BLE001
        check("recorrido sin excepcion", False, f"{type(exc).__name__}: {str(exc)[:400]}")
        pg.screenshot(path=str(OUT / "error.png"))
    check("sin errores JS ni 5xx", not errores, "; ".join(errores[:4]))
    b.close()
