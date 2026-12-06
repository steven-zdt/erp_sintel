"""
Smoke HTTP del boton «Sincronizar con Facturas» (Cartera, Cuentas por pagar, Compras y Ventas).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\sincronizar_facturas.py

Cubre: los tres endpoints (ADMIN y OPERADOR 200, VISOR 403, anonimo 401/403), la forma de la respuesta, que una
compra cargada antes de registrar a su proveedor termina con su CxP (y la lista de CxP la muestra), que correrlo
dos veces no duplica nada, y que la pantalla y el JS compartido se sirven con los botones. Limpia lo que crea
(prefijo SYNCSMK) y no crea ningun tercero.
"""

import datetime as dt
from decimal import Decimal

CXP = "/api/v1/proveedores/cuentas-pagar/sincronizar-facturas/"
CARTERA = "/api/v1/clientes/cartera/sincronizar-facturas/"
COMPRAS = "/api/v1/compras/sincronizar-facturas/"
NIT = "900987654"


def run(ctx):
    from django.utils import timezone

    from apps.clientes.models import Cartera
    from apps.facturas.models import Factura
    from apps.proveedores.models import CuentasPagar, Proveedor

    chk = ctx.check
    prov_previos = Proveedor.objects.count()

    def limpiar():
        uuids = list(
            Factura.objects.filter(numero__startswith="SYNCSMK").values_list("uuid", flat=True)
        )
        CuentasPagar.objects.filter(factura_uuid__in=uuids).delete()
        Cartera.objects.filter(factura_uuid__in=uuids).delete()
        Factura.objects.filter(numero__startswith="SYNCSMK").delete()
        Proveedor.objects.filter(numero_documento=NIT).delete()

    ctx.cleanup(limpiar)

    # ---------------------------------------------------------------- roles y forma de la respuesta
    for nombre, url, clave in (
        ("cartera", CARTERA, "vencidas_registradas"),
        ("cxp", CXP, "creadas"),
        ("compras", COMPRAS, "facturas_sin_orden"),
    ):
        r = ctx.api("post", url, ctx.admin, json={})
        chk(f"{nombre}: ADMIN 200", r.status_code == 200, r.text[:200])
        chk(
            f"{nombre}: respuesta trae '{clave}'", clave in (r.json() if r.ok else {}), r.text[:200]
        )
        chk(
            f"{nombre}: OPERADOR 200",
            ctx.api("post", url, ctx.operador, json={}).status_code == 200,
        )
        chk(f"{nombre}: VISOR 403", ctx.api("post", url, ctx.visor, json={}).status_code == 403)
        chk(f"{nombre}: anonimo 401/403", ctx.api("post", url, json={}).status_code in (401, 403))
        chk(f"{nombre}: GET no permitido (405)", ctx.api("get", url, ctx.admin).status_code == 405)

    # ---------------------------------------------------------------- compra cargada antes que su proveedor
    hoy = timezone.now()
    factura = Factura.objects.create(
        numero="SYNCSMK-1",
        prefijo="SYNCSMK",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        fecha_emision=hoy,
        payment_due_date=dt.date.today() + dt.timedelta(days=20),
        emisor_nit=NIT,
        emisor_razon_social="PROVEEDOR SYNCSMK",
        receptor_nit="900000001",
        receptor_razon_social="SINTEL",
        subtotal=Decimal("1000.00"),
        total=Decimal("1000.00"),
    )
    r = ctx.api("post", CXP, ctx.admin, json={}).json()
    chk(
        "proveedor aun no registrado: se informa y no se crea",
        any(x["numero"] == "SYNCSMK-1" for x in r.get("sin_proveedor", []))
        and not Proveedor.objects.filter(numero_documento=NIT).exists(),
        str(r.get("omitidas")),
    )

    proveedor = Proveedor.objects.create(
        razon_social="PROVEEDOR SYNCSMK", numero_documento=NIT, tipo_documento="NIT"
    )
    r = ctx.api("post", CXP, ctx.operador, json={}).json()
    factura.refresh_from_db()
    chk("vincula el proveedor registrado despues", factura.proveedor_uuid == proveedor.uuid)
    chk(
        "crea la CxP de la compra",
        CuentasPagar.objects.filter(factura_uuid=factura.uuid).count() == 1,
        str(r),
    )
    lista = ctx.api("get", "/api/v1/proveedores/cuentas-pagar/?search=SYNCSMK-1", ctx.admin)
    chk("la lista de CxP la muestra", lista.status_code == 200 and "SYNCSMK-1" in lista.text)

    r2 = ctx.api("post", COMPRAS, ctx.admin, json={}).json()
    chk("compras: idempotente (0 CxP nuevas)", r2["cuentas_por_pagar"]["creadas"] == 0, str(r2))
    chk(
        "compras: informa la factura sin orden",
        any(x["numero"] == "SYNCSMK-1" for x in r2["sin_orden"]),
    )
    chk("no se creo ningun otro tercero", Proveedor.objects.count() == prov_previos + 1)

    # ---------------------------------------------------------------- pantalla y JS
    html = ctx.session(ctx.admin).get(ctx.url("/"), timeout=60).text
    chk("pantalla: el JS compartido se carga", "core/js/utils/sincronizar_facturas.js" in html)
    js = ctx.session(ctx.admin).get(ctx.url("/static/core/js/utils/sincronizar_facturas.js"))
    chk("el JS se sirve", js.status_code in (200, 304))
    for nombre, url in (("cartera", CARTERA), ("cxp", CXP), ("compras", COMPRAS)):
        chk(f"pantalla: boton de {nombre}", f'data-sincronizar-facturas="{url}"' in html)
    chk("pantalla: boton visible de Ventas", "btn-sincronizar-facturas-visible" in html)
