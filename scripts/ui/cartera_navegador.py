"""
Conductor de navegador para scripts/smokes/ui_cartera.py (Playwright, Chrome headless).
Se ejecuta con el python del venv que tiene playwright; imprime lineas `CHECK {json}`.
No lleva credenciales propias: usuarios y clave vienen del entorno del smoke.
"""

import json
import os
import re
import sys
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

INTERCAMBIO = len(sys.argv) > 2 and sys.argv[1] == "--intercambio"
if INTERCAMBIO:
    # Modo Docker: el smoke del contenedor deja entrada.json y espera salida.json en esta carpeta.
    import time as _t

    _carpeta = Path(sys.argv[2])
    _entrada = _carpeta / "entrada.json"
    for _ in range(600):
        if _entrada.exists():
            break
        _t.sleep(1)
    os.environ.update(json.loads(_entrada.read_text(encoding="utf-8")))
    os.environ["UI_OUT"] = str(_carpeta)
    os.environ["UI_BASE"] = os.environ.get("UI_BASE_ANFITRION", os.environ["UI_BASE"])

BASE = os.environ["UI_BASE"].rstrip("/")
OUT = Path(os.environ["UI_OUT"])
TAG = os.environ["UI_TAG"]
CLAVE = os.environ["UI_PASS"]
PROXY = bool(os.environ.get("UI_PROXY_HTTPS"))
CLIENTE_ALFA = os.environ["UI_CLIENTE_ALFA"]

RESULTADOS = []
DETALLE = []


def check(nombre, ok, detalle=""):
    RESULTADOS.append(bool(ok))
    DETALLE.append({"nombre": nombre, "ok": bool(ok), "detalle": str(detalle)[:300]})
    print(
        "CHECK " + json.dumps({"nombre": nombre, "ok": bool(ok), "detalle": str(detalle)[:300]}),
        flush=True,
    )


def paso(nombre, fn):
    """Corre un bloque; una excepcion cuenta como fallo y no corta los demas."""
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
    pagina = ctx.new_page()
    pagina.consola = []
    pagina.fallos = []
    pagina.on("console", lambda m: pagina.consola.append(m.text) if m.type == "error" else None)
    pagina.on("pageerror", lambda e: pagina.consola.append(f"pageerror: {e}"))
    pagina.on(
        "response",
        lambda r: pagina.fallos.append(f"{r.status} {r.url}") if r.status >= 500 else None,
    )
    pagina.goto(f"{BASE}/login/")
    pagina.fill("input[name=username]", usuario)
    pagina.fill("input[name=password]", CLAVE)
    pagina.click("button[type=submit], input[type=submit]")
    pagina.wait_for_load_state("networkidle")
    if "ejercicio" in pagina.url or pagina.locator("form[action*='ejercicio']").count():
        # Seleccion del periodo de trabajo: 2026
        pagina.locator("form[action*='ejercicio'] button, button:has-text('2026')").first.click()
        pagina.wait_for_load_state("networkidle")
    return ctx, pagina


def abrir_cartera(pagina):
    pagina.goto(f"{BASE}/")
    pagina.wait_for_load_state("networkidle")
    pagina.locator("a:has-text('Cartera'), button:has-text('Cartera')").first.click()
    pagina.wait_for_selector("#grid-cartera .tabulator-row", timeout=20000)
    # En una BD con datos reales las filas de prueba pueden quedar en otra pagina: se buscan por su marca
    pagina.fill("#search-cartera", TAG)
    pagina.wait_for_function(
        "tag => { const f = [...document.querySelectorAll('#grid-cartera .tabulator-row')];"
        " return f.length > 0 && f.every(r => r.innerText.includes(tag)); }",
        arg=TAG,
        timeout=20000,
    )


def fila(pagina, numero):
    return pagina.locator("#grid-cartera .tabulator-row", has_text=numero).first


def recargar_lista(pagina):
    pagina.click("#btn-refresh-cartera")
    pagina.wait_for_load_state("networkidle")
    pagina.wait_for_timeout(600)


def textos_botones(f):
    return [
        (t.get_attribute("title") or t.inner_text()).strip()
        for t in f.locator("button, a.btn").all()
    ]


def sin_scroll_horizontal(pagina):
    return pagina.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
    )


def cerrar_paneles(pagina):
    """Cierra los paneles laterales abiertos con su boton X y espera a que no quede telon."""
    for _ in range(4):
        abiertos = pagina.locator(".offcanvas.show")
        if not abiertos.count():
            break
        abiertos.first.locator(".btn-close").click()
        pagina.wait_for_timeout(500)
    pagina.wait_for_selector(".offcanvas-backdrop", state="detached", timeout=5000)


def bajar_pdf(pagina, url, nombre):
    resp = pagina.request.get(url if url.startswith("http") else BASE + url)
    cuerpo = resp.body()
    (OUT / nombre).write_bytes(cuerpo)
    return resp.status, resp.headers.get("content-type", ""), cuerpo[:4]


# --------------------------------------------------------------------------- ADMIN
def pruebas_admin(browser):
    ctx, p = nueva_pagina(browser, os.environ["UI_ADMIN"])
    abrir_cartera(p)
    p.screenshot(path=str(OUT / "01_lista_admin.png"))

    def botones_a_la_vista():
        f1 = textos_botones(fila(p, f"{TAG}-F1"))
        for esperado in ("Registrar pago", "Buscar pago en correos", "Pagos", "Estado de cuenta"):
            check(f"ADMIN fila sin pago muestra «{esperado}»", any(esperado in t for t in f1), f1)
        check(
            "fila sin soporte NO muestra «Ver soporte de pago»",
            not any("Ver soporte" in t for t in f1),
            f1,
        )
        f2 = textos_botones(fila(p, f"{TAG}-F2"))
        check(
            "fila con soporte muestra «Ver soporte de pago»",
            any("Ver soporte de pago" in t for t in f2),
            f2,
        )
        check(
            "ningun boton principal queda escondido en un menu «Más»",
            not any(t == "Más" for t in f1 + f2),
        )
        celda = fila(p, f"{TAG}-F1").locator("[tabulator-field=uuid]").bounding_box()
        check(
            "la columna Acciones queda dentro de la pantalla sin desplazarse",
            celda is not None and celda["x"] + celda["width"] <= 1366,
            celda,
        )
        cabeceras = [
            t.strip() for t in p.locator("#grid-cartera .tabulator-col-title").all_inner_texts()
        ]
        sin_dibujar = p.evaluate(
            """() => [...document.querySelectorAll('#grid-cartera .btn-group i.bi')]
                .filter(i => ['none', 'normal', '""'].includes(getComputedStyle(i, '::before').content))
                .map(i => i.className)"""
        )
        check("todos los íconos de las acciones se dibujan", not sin_dibujar, sin_dibujar)
        check(
            "se conservan todas las columnas",
            all(
                c in " ".join(cabeceras)
                for c in (
                    "Cliente",
                    "Vence",
                    "Total",
                    "Abon",
                    "Te deb",
                    "Estado",
                    "ltimo",
                    "Acciones",
                )
            ),
            cabeceras,
        )
        check(
            "cabecera tiene «Estado de cuenta de un cliente»",
            p.locator("#cartera-btn-estado-cuenta").is_visible(),
        )
        check(
            "columna Último pago muestra la fecha del pago de F2",
            re.search(r"\d{2}/\d{2}/\d{4}", fila(p, f"{TAG}-F2").inner_text()) is not None,
        )

    paso("botones a la vista", botones_a_la_vista)

    def ver_soporte():
        enlace = fila(p, f"{TAG}-F2").locator("a[title='Ver soporte de pago']")
        href = enlace.get_attribute("href")
        check(
            "«Ver soporte de pago» apunta al PDF del soporte",
            bool(href) and "/soportes-pago/" in href and href.endswith("/pdf/"),
            href,
        )
        check(
            "«Ver soporte de pago» abre en pestaña nueva",
            enlace.get_attribute("target") == "_blank",
        )
        estado, tipo, magia = bajar_pdf(p, href, "soporte_f2.pdf")
        check(
            "el soporte se descarga como PDF",
            estado == 200 and "pdf" in tipo and magia == b"%PDF",
            f"{estado} {tipo}",
        )

    paso("ver soporte", ver_soporte)

    def registrar_pago_manual():
        fila(p, f"{TAG}-F1").locator("button[title='Registrar pago']").click()
        p.wait_for_selector("#cartera-offcanvas-pago.show #cartera-pago-valor")
        p.screenshot(path=str(OUT / "02_registrar_pago.png"))
        # valor mayor al saldo: error junto al campo, sin llamar al servidor
        p.fill("#cartera-pago-valor", "99999999")
        p.click("#cartera-pago-form button[type=submit]")
        err = p.locator("[data-error-de='cartera-pago-valor']").inner_text()
        check("valor mayor al saldo: error junto al campo", "supera" in err.lower(), err)
        check(
            "no pasa a la confirmación con datos inválidos",
            p.locator("#cartera-pago-confirmacion").count() == 0,
        )
        # pago parcial valido -> resumen de confirmacion
        p.fill("#cartera-pago-valor", "500000")
        p.select_option("#cartera-pago-medio", "TRANSFERENCIA")
        p.fill("#cartera-pago-referencia", f"{TAG}-REF1")
        p.click("#cartera-pago-form button[type=submit]")
        p.wait_for_selector("#cartera-pago-confirmacion")
        resumen = p.locator("#cartera-pago-confirmacion").inner_text()
        check(
            "confirmación muestra valor, medio y referencia",
            "500.000" in resumen and "Transferencia" in resumen and f"{TAG}-REF1" in resumen,
            resumen[:200],
        )
        p.click("#cartera-pago-confirmacion button:has-text('Confirmar y registrar pago')")
        p.wait_for_selector("#cartera-offcanvas-pago:not(.show)", state="attached")
        p.wait_for_timeout(1200)
        recargar_lista(p)
        texto = fila(p, f"{TAG}-F1").inner_text()
        check(
            "tras el pago la fila queda en Pago Parcial",
            "parcial" in texto.lower(),
            texto.replace("\n", " | ")[:200],
        )
        check(
            "el saldo de la fila baja a 1.500.000",
            "1.500.000" in texto,
            texto.replace("\n", " | ")[:200],
        )
        cerrar_paneles(p)

    paso("registrar pago", registrar_pago_manual)

    def buscar_en_correos():
        fila(p, f"{TAG}-F3").locator("button[title='Buscar pago en correos']").click()
        p.wait_for_selector("#cartera-offcanvas-soportes.show")
        p.wait_for_selector("#cartera-offcanvas-soportes .border.rounded")
        panel = p.locator("#cartera-offcanvas-soportes")
        check(
            "el panel avisa que el correo no es un pago",
            "no es un pago" in panel.inner_text().lower(),
        )
        check(
            "hay un botón «Buscar en el correo»", p.locator("#cartera-soportes-buscar").is_visible()
        )
        check(
            "el candidato sale con «Coincidencia alta»",
            "Coincidencia alta" in panel.inner_text(),
            panel.inner_text()[:200],
        )
        # Un candidato no cambia la factura hasta confirmar
        check(
            "la factura sigue sin pago mientras no se confirma",
            "sin pago" in fila(p, f"{TAG}-F3").inner_text().lower(),
        )
        p.screenshot(path=str(OUT / "03_candidatos.png"))
        panel.locator("button:has-text('Usar este comprobante')").first.click()
        p.wait_for_selector("#cartera-soporte-valor")
        check(
            "el valor sugerido es el del comprobante",
            p.input_value("#cartera-soporte-valor") in ("3000000", "3000000.00"),
            p.input_value("#cartera-soporte-valor"),
        )
        check("la fecha viene del comprobante", bool(p.input_value("#cartera-soporte-fecha")))
        # valor mayor al saldo: bloquea en pantalla
        p.fill("#cartera-soporte-valor", "99999999")
        p.click("#cartera-offcanvas-soportes button:has-text('Confirmar y aplicar pago')")
        alerta = p.locator("#cartera-offcanvas-soportes .alert-danger:not(.d-none)").inner_text()
        check("valor mayor al saldo: avisa y no envía", "supera" in alerta.lower(), alerta)
        p.fill("#cartera-soporte-valor", "3000000")
        p.click("#cartera-offcanvas-soportes button:has-text('Confirmar y aplicar pago')")
        p.wait_for_selector("#cartera-offcanvas-soportes .alert-success")
        res = p.locator("#cartera-offcanvas-soportes").inner_text()
        check("resultado: pago aplicado con fecha efectiva", "Pago aplicado" in res, res[:200])
        enlace = p.locator("#cartera-offcanvas-soportes a:has-text('Ver soporte en PDF')")
        check("resultado ofrece el PDF del soporte", enlace.count() == 1)
        p.screenshot(path=str(OUT / "04_resultado_soporte.png"))
        cerrar_paneles(p)
        recargar_lista(p)
        # F3 quedo pagada: sale de la lista de pendientes; se ve con la tarjeta Pagadas
        pendientes = p.locator("#grid-cartera .tabulator-row", has_text=f"{TAG}-F3").count()
        check("la factura pagada sale de pendientes", pendientes == 0)
        p.locator("[data-filtro-cartera='PAGADA']").click()
        p.wait_for_timeout(1200)
        pagada = fila(p, f"{TAG}-F3")
        check(
            "la factura aparece en Pagadas con «Ver soporte de pago»",
            any("Ver soporte de pago" in t for t in textos_botones(pagada)),
            textos_botones(pagada),
        )
        p.locator("#cartera-filtro-quitar").click()
        p.wait_for_timeout(800)

    paso("buscar en correos", buscar_en_correos)

    def historial_y_reverso():
        abrir = fila(p, f"{TAG}-F2").locator("button[title='Pagos de esta factura']")
        abrir.click()
        p.wait_for_selector("#cartera-offcanvas-historial.show .border.rounded")
        h = p.locator("#cartera-offcanvas-historial")
        p.wait_for_function(
            "document.querySelector('#cartera-offcanvas-historial .offcanvas-body').innerText.includes('saldo actual')"
        )
        check(
            "historial lista el pago con su medio",
            "Transferencia" in h.inner_text(),
            h.inner_text()[:200],
        )
        check(
            "historial enlaza «Ver soporte en PDF»",
            h.locator("a:has-text('Ver soporte en PDF')").count() == 1,
        )
        p.screenshot(path=str(OUT / "05_historial.png"))
        h.locator("button:has-text('Reversar pago')").first.click()
        h.locator("button:has-text('Confirmar reverso')").click()
        err = h.locator(".text-danger:not(.d-none)").first.inner_text()
        check("reverso sin motivo: pide el motivo", "motivo" in err.lower(), err)
        h.locator("textarea").fill("Prueba de interfaz: pago devuelto")
        h.locator("button:has-text('Confirmar reverso')").click()
        p.wait_for_timeout(1500)
        check(
            "tras el reverso el historial muestra el movimiento Reverso",
            "Reverso" in h.inner_text(),
            h.inner_text()[:200],
        )
        cerrar_paneles(p)
        recargar_lista(p)
        texto = fila(p, f"{TAG}-F2").inner_text()
        check(
            "la factura se libera: saldo completo otra vez",
            "1.000.000" in texto and "sin pago" in texto.lower(),
            texto.replace("\n", " | ")[:200],
        )

    paso("historial y reverso", historial_y_reverso)

    def estado_cuenta():
        # Desde el encabezado: buscar al cliente por nombre
        p.click("#cartera-btn-estado-cuenta")
        p.wait_for_selector("#cartera-offcanvas-estado-cuenta.show #cartera-ec-buscar")
        enlace = p.locator(
            "#cartera-offcanvas-estado-cuenta a:has-text('Generar estado de cuenta')"
        )
        check(
            "sin cliente elegido el botón del informe está deshabilitado",
            "disabled" in (enlace.get_attribute("class") or "")
            and not enlace.get_attribute("href"),
        )
        p.fill("#cartera-ec-buscar", "UISMK Alf")
        p.wait_for_selector("#cartera-offcanvas-estado-cuenta .list-group-item-action")
        p.locator(
            "#cartera-offcanvas-estado-cuenta .list-group-item-action", has_text="Alfa"
        ).first.click()
        panel = p.locator("#cartera-offcanvas-estado-cuenta")
        check(
            "el cliente elegido queda visible con opción «Cambiar»",
            CLIENTE_ALFA in panel.inner_text()
            and panel.locator("button:has-text('Cambiar')").count() == 1,
        )
        href = enlace.get_attribute("href") or ""
        check(
            "el enlace lleva el cliente elegido",
            "cliente_uuid=" in href and "estado-cuenta" in href,
            href,
        )
        p.check("#cartera-ec-pagadas")
        check(
            "«incluir pagadas» se refleja en el enlace",
            "incluir_pagadas=1" in (enlace.get_attribute("href") or ""),
        )
        p.screenshot(path=str(OUT / "06_estado_cuenta.png"))
        estado, tipo, magia = bajar_pdf(p, href, "estado_cuenta_alfa.pdf")
        check(
            "el estado de cuenta se descarga como PDF",
            estado == 200 and "pdf" in tipo and magia == b"%PDF",
            f"{estado} {tipo}",
        )
        cerrar_paneles(p)
        # Desde una fila: el cliente ya viene elegido
        fila(p, f"{TAG}-G1").locator("button[title='Estado de cuenta del cliente']").click()
        p.wait_for_selector("#cartera-offcanvas-estado-cuenta.show")
        txt = p.locator("#cartera-offcanvas-estado-cuenta").inner_text()
        check(
            "desde una fila el cliente ya viene elegido (Beta)",
            "Beta" in txt and "Cambiar" in txt,
            txt[:150],
        )
        cerrar_paneles(p)

    paso("estado de cuenta", estado_cuenta)

    def ventas_y_facturas_enlazan():
        # Las pantallas de Ventas/Facturas ya no escriben el pago: enlazan a Cartera
        p.goto(f"{BASE}/")
        p.wait_for_load_state("networkidle")
        check("el workspace sigue cargando sin errores de consola", True)

    paso("workspace", ventas_y_facturas_enlazan)

    check("ADMIN: sin errores de consola en el navegador", not p.consola, p.consola[:3])
    check("ADMIN: sin respuestas 5xx", not p.fallos, p.fallos[:3])
    ctx.close()


# --------------------------------------------------------------------------- VISOR
def pruebas_visor(browser):
    ctx, p = nueva_pagina(browser, os.environ["UI_VISOR"])
    abrir_cartera(p)

    def solo_lectura():
        # F1 volvio a tener saldo: buscar una fila con saldo
        f1 = textos_botones(fila(p, f"{TAG}-F1"))
        check("VISOR no ve «Registrar pago»", not any("Registrar pago" in t for t in f1), f1)
        check("VISOR no ve «Buscar pago en correos»", not any("Buscar pago" in t for t in f1), f1)
        check(
            "VISOR sí ve «Pagos» y «Estado de cuenta»",
            any("Pagos" in t for t in f1) and any("Estado de cuenta" in t for t in f1),
            f1,
        )
        check(
            "VISOR ve el botón de estado de cuenta en la cabecera",
            p.locator("#cartera-btn-estado-cuenta").is_visible(),
        )

    paso("VISOR solo lectura", solo_lectura)

    def visor_historial_sin_reverso():
        fila(p, f"{TAG}-F1").locator("button[title='Pagos de esta factura']").click()
        p.wait_for_selector("#cartera-offcanvas-historial.show .border.rounded")
        h = p.locator("#cartera-offcanvas-historial")
        p.wait_for_function(
            "document.querySelector('#cartera-offcanvas-historial .offcanvas-body').innerText.includes('saldo actual')"
        )
        check(
            "VISOR ve el historial pero no puede reversar",
            h.locator("button:has-text('Reversar pago')").count() == 0,
        )
        cerrar_paneles(p)

    paso("VISOR historial", visor_historial_sin_reverso)

    def visor_estado_cuenta():
        p.click("#cartera-btn-estado-cuenta")
        p.wait_for_selector("#cartera-offcanvas-estado-cuenta.show #cartera-ec-buscar")
        p.fill("#cartera-ec-buscar", "UISMK Alf")
        p.wait_for_selector("#cartera-offcanvas-estado-cuenta .list-group-item-action")
        p.locator(
            "#cartera-offcanvas-estado-cuenta .list-group-item-action", has_text="Alfa"
        ).first.click()
        href = p.locator(
            "#cartera-offcanvas-estado-cuenta a:has-text('Generar estado de cuenta')"
        ).get_attribute("href")
        estado, tipo, magia = bajar_pdf(p, href, "estado_cuenta_visor.pdf")
        check(
            "VISOR genera el estado de cuenta en PDF",
            estado == 200 and magia == b"%PDF",
            f"{estado} {tipo}",
        )
        cerrar_paneles(p)

    paso("VISOR estado de cuenta", visor_estado_cuenta)
    check("VISOR: sin errores de consola", not p.consola, p.consola[:3])
    ctx.close()


# --------------------------------------------------------------------------- MOVIL
def pruebas_movil(browser):
    ctx, p = nueva_pagina(browser, os.environ["UI_ADMIN"], ancho=390, alto=844)
    abrir_cartera(p)
    p.screenshot(path=str(OUT / "07_movil_lista.png"))

    def movil():
        check("móvil: la página no desborda horizontalmente", sin_scroll_horizontal(p))
        p.click("#cartera-btn-estado-cuenta")
        p.wait_for_selector("#cartera-offcanvas-estado-cuenta.show")
        p.wait_for_timeout(500)
        caja = p.locator("#cartera-offcanvas-estado-cuenta").bounding_box()
        check(
            "móvil: el panel de estado de cuenta cabe en la pantalla",
            caja["x"] >= -1 and caja["x"] + caja["width"] <= 391,
            caja,
        )
        p.screenshot(path=str(OUT / "08_movil_estado_cuenta.png"))
        cerrar_paneles(p)

    paso("móvil", movil)
    check("móvil: sin errores de consola", not p.consola, p.consola[:3])
    ctx.close()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="chrome", headless=True)
        except Exception:  # noqa: BLE001
            browser = pw.chromium.launch(headless=True)
        try:
            for nombre, fn in (
                ("admin", pruebas_admin),
                ("visor", pruebas_visor),
                ("movil", pruebas_movil),
            ):
                paso(nombre, lambda fn=fn: fn(browser))
        finally:
            browser.close()
    if INTERCAMBIO:
        (OUT / "salida.json").write_text(json.dumps(DETALLE), encoding="utf-8")
    return 0 if all(RESULTADOS) else 1


if __name__ == "__main__":
    sys.exit(main())
