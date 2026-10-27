"""
Smoke HTTP de la conciliacion con la DIAN (conector DIAN, Fases 2 y 3).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\conciliacion_dian.py

Cubre: la pestana en la pantalla (ADMIN la ve, VISOR no), subir un listado xlsx (preview), conciliar contra facturas
temporales (conciliado / total distinto / falta en el ERP / sin cobertura), detalle y filtro por estado, validaciones,
roles y que NO se cree ninguna factura. Limpieza: facturas `CNCSMK-*`, conciliaciones y lotes creados.
"""

from __future__ import annotations

import io
from decimal import Decimal

CON = "/api/v1/facturas/conciliacion-dian/"
PREVIEW = "/api/v1/facturas/import-list/preview/"
CUFE_OK = "5a" * 48
CUFE_DIF = "6b" * 48
CUFE_FALTA = "7c" * 48
CUFE_SOLO_ERP = "8d" * 48


def _xlsx(filas: list[list]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Numero", "NIT Emisor", "NIT Receptor", "Total", "Fecha", "CUFE"])
    for f in filas:
        ws.append(f)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def run(ctx):
    from django.utils import timezone

    from apps.empresa.models import Empresa, Sede
    from apps.facturas.models import ConciliacionDian, Factura, FacturaImportBatch

    empresa = Empresa.get_solo()
    if not ctx.check("hay una empresa configurada", empresa is not None and bool(empresa.nit)):
        return
    sede = Sede.objects.first()
    if not ctx.check("hay una sede", sede is not None):
        return
    facturas_previas = Factura.objects.count()
    lotes_previos = set(FacturaImportBatch.objects.values_list("pk", flat=True))

    def limpiar():
        ConciliacionDian.objects.filter(
            batch__in=FacturaImportBatch.objects.exclude(pk__in=lotes_previos)
        ).delete()
        FacturaImportBatch.objects.exclude(pk__in=lotes_previos).delete()
        Factura.objects.filter(numero__startswith="CNCSMK-").delete()

    ctx.cleanup(limpiar)

    hoy = timezone.localtime().date()

    def factura(n, cufe, total):
        return Factura.objects.create(
            sede=sede,
            numero=f"CNCSMK-{n}",
            prefijo="CNCSMK",
            consecutivo=n,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza="COMPRA",
            fecha_emision=timezone.now(),
            emisor_nit="900111222",
            emisor_razon_social="PROVEEDOR CNCSMK",
            receptor_nit=empresa.nit,
            receptor_razon_social=empresa.razon_social,
            subtotal=Decimal(total) / Decimal("1.19"),
            impuestos=Decimal(total) - Decimal(total) / Decimal("1.19"),
            total=Decimal(total),
            cufe=cufe,
        )

    factura(1, CUFE_OK, "119000")
    factura(2, CUFE_DIF, "238000")
    factura(3, CUFE_SOLO_ERP, "59500")
    creadas = Factura.objects.count()

    # ------------------------------------------------------------------ pantalla
    admin_html = ctx.session(ctx.admin).get(ctx.url("/"), timeout=60).text
    visor_html = ctx.session(ctx.visor).get(ctx.url("/"), timeout=60).text
    ctx.check("pantalla ADMIN: pestana de conciliacion", "dian-conciliacion-tab" in admin_html)
    ctx.check(
        "pantalla VISOR: sin pestana de conciliacion", "dian-conciliacion-tab" not in visor_html
    )
    ctx.check(
        "el JS de la pestana se sirve",
        ctx.session(ctx.admin)
        .get(ctx.url("/static/empresa/js/features/conciliacion_dian.js"))
        .status_code
        in (200, 304),
    )

    # ------------------------------------------------------------------ roles y entradas
    ctx.check(
        "VISOR no lista conciliaciones (403)", ctx.api("get", CON, ctx.visor).status_code == 403
    )
    ctx.check("anonimo (401/403)", ctx.api("get", CON).status_code in (401, 403))
    r = ctx.api("post", CON, ctx.admin, json={})
    ctx.check("crear sin lote -> 4xx", 400 <= r.status_code < 500, str(r.status_code))
    r = ctx.api("post", CON, ctx.admin, json={"batch_uuid": "00000000-0000-0000-0000-000000000000"})
    ctx.check("lote inexistente -> 404", r.status_code == 404, str(r.status_code))

    # ------------------------------------------------------------------ subir y conciliar
    contenido = _xlsx(
        [
            ["CNCSMK-1", "900111222", empresa.nit, 119000, hoy.isoformat(), CUFE_OK],
            ["CNCSMK-2", "900111222", empresa.nit, 200000, hoy.isoformat(), CUFE_DIF],
            ["CNCSMK-9", "900111222", empresa.nit, 59500, hoy.isoformat(), CUFE_FALTA],
        ]
    )
    sub = ctx.api("post", PREVIEW, ctx.admin, files={"file": ("cncsmk.xlsx", contenido)})
    if not ctx.check("subir el listado (preview 200)", sub.status_code == 200, sub.text[:200]):
        return
    batch = sub.json()["uuid"]
    r = ctx.api(
        "post",
        CON,
        ctx.admin,
        json={
            "batch_uuid": batch,
            "cobertura": "PARCIAL",
            "periodo_inicio": hoy.isoformat(),
            "periodo_fin": hoy.isoformat(),
        },
    )
    if not ctx.check("conciliar (201)", r.status_code == 201, r.text[:200]):
        return
    c = r.json()
    por = c["conteos"]["por_estado"]
    ctx.check("1 conciliado", por.get("CONCILIADO") == 1, str(por))
    ctx.check(
        "2 por revisar (total distinto + falta en el ERP)", por.get("POR_REVISAR") == 2, str(por)
    )
    ctx.check(
        "1 sin cobertura (solo en el ERP, archivo parcial)", por.get("SIN_COBERTURA") == 1, str(por)
    )
    ctx.check("avisa la cobertura parcial", any("parcial" in a.lower() for a in c["avisos"]))

    det = ctx.api("get", f"{CON}{c['uuid']}/", ctx.admin)
    ctx.check("detalle 200", det.status_code == 200)
    lin = ctx.api("get", f"{CON}{c['uuid']}/lineas/?estado=POR_REVISAR", ctx.admin).json()
    ctx.check("filtro por estado", lin["count"] == 2, str(lin.get("count")))
    campos = {d["campo"] for x in lin["results"] for d in x["diferencias"]}
    ctx.check("la diferencia de total viene detallada", "total" in campos, str(campos))
    ctx.check(
        "estado desconocido -> 422",
        ctx.api("get", f"{CON}{c['uuid']}/lineas/?estado=XX", ctx.admin).status_code == 422,
    )
    ctx.check("OPERADOR/ADMIN listan (200)", ctx.api("get", CON, ctx.admin).status_code == 200)
    ctx.check(
        "VISOR no abre el detalle (403)",
        ctx.api("get", f"{CON}{c['uuid']}/", ctx.visor).status_code == 403,
    )
    ctx.check(
        "no se puede borrar (405)",
        ctx.api("delete", f"{CON}{c['uuid']}/", ctx.admin).status_code == 405,
    )
    ctx.check(
        "no se creo ninguna factura", Factura.objects.count() == creadas == facturas_previas + 3
    )
