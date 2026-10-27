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
PROP = "/api/v1/facturas/propuestas-dian/"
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
    from apps.facturas.models import (
        ConciliacionDian,
        Factura,
        FacturaImportBatch,
        PropuestaCorreccion,
    )

    empresa = Empresa.get_solo()
    if not ctx.check("hay una empresa configurada", empresa is not None and bool(empresa.nit)):
        return
    sede = Sede.objects.first()
    if not ctx.check("hay una sede", sede is not None):
        return
    facturas_previas = Factura.objects.count()
    lotes_previos = set(FacturaImportBatch.objects.values_list("pk", flat=True))

    def limpiar():
        nuestros = FacturaImportBatch.objects.exclude(pk__in=lotes_previos)
        PropuestaCorreccion.objects.filter(linea__conciliacion__batch__in=nuestros).delete()
        ConciliacionDian.objects.filter(batch__in=nuestros).delete()
        nuestros.delete()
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

    # ------------------------------------------------------------------ propuestas (Fase 4)
    from django.contrib.auth import get_user_model

    User = get_user_model()
    operador = User.objects.create_user(
        email="smk-conciliacion-operador@sintel.local", password=ctx._clave, rol="OPERADOR"
    )
    ctx.cleanup(lambda: User.objects.filter(pk=operador.pk).delete())
    lineas = ctx.api("get", f"{CON}{c['uuid']}/lineas/?page_size=50", ctx.admin).json()["results"]
    por_total = next(x for x in lineas if any(d["campo"] == "total" for d in x["diferencias"]))
    sin_erp = next(x for x in lineas if x["regla"] == "R1")
    ctx.check("la linea expone su uuid y no su id", "uuid" in por_total and "id" not in por_total)
    antes_hash = list(
        Factura.objects.filter(numero__startswith="CNCSMK-").values_list(
            "pk", "total", "updated_at"
        )
    )

    cuerpo = {
        "linea_uuid": por_total["uuid"],
        "tipo": "CORREGIR_DATOS",
        "motivo": "El total de la DIAN",
    }
    ctx.check(
        "VISOR no propone (403)", ctx.api("post", PROP, ctx.visor, json=cuerpo).status_code == 403
    )
    r = ctx.api("post", PROP, operador, json=cuerpo)
    ctx.check(
        "OPERADOR propone (201, pendiente)",
        r.status_code == 201 and r.json()["estado"] == "PENDIENTE",
        r.text[:200],
    )
    pid = r.json()["uuid"]
    ctx.check(
        "una linea no admite dos propuestas vivas (422)",
        ctx.api("post", PROP, operador, json={**cuerpo, "tipo": "ACEPTAR_DIFERENCIA"}).status_code
        == 422,
    )
    ctx.check(
        "OPERADOR no aprueba (403)",
        ctx.api("post", f"{PROP}{pid}/aprobar/", operador, json={}).status_code == 403,
    )
    ctx.check(
        "rechazar sin motivo (422)",
        ctx.api("post", f"{PROP}{pid}/rechazar/", ctx.admin, json={}).status_code == 422,
    )
    r = ctx.api("post", f"{PROP}{pid}/aprobar/", ctx.admin, json={"motivo": "ok"})
    ctx.check(
        "ADMIN aprueba (200)",
        r.status_code == 200 and r.json()["estado"] == "APROBADA",
        r.text[:200],
    )
    ctx.check(
        "aprobar de nuevo (422)",
        ctx.api("post", f"{PROP}{pid}/aprobar/", ctx.admin, json={}).status_code == 422,
    )
    det = ctx.api("get", f"{PROP}{pid}/", ctx.admin).json()
    ctx.check(
        "bitacora CREAR y APROBAR", [e["accion"] for e in det["eventos"]] == ["CREAR", "APROBAR"]
    )

    r = ctx.api(
        "post",
        PROP,
        ctx.admin,
        json={"linea_uuid": sin_erp["uuid"], "tipo": "CARGAR_XML", "motivo": "Falta el XML"},
    )
    ctx.check(
        "lo que crea un ADMIN queda aprobado",
        r.status_code == 201 and r.json()["estado"] == "APROBADA",
        r.text[:200],
    )
    lineas = ctx.api("get", f"{CON}{c['uuid']}/lineas/?page_size=50", ctx.admin).json()["results"]
    ctx.check(
        "la tabla muestra el estado de la propuesta", sum(1 for x in lineas if x["propuesta"]) == 2
    )
    ctx.check(
        "aprobar propuestas no cambio ninguna factura",
        antes_hash
        == list(
            Factura.objects.filter(numero__startswith="CNCSMK-").values_list(
                "pk", "total", "updated_at"
            )
        ),
    )
    ctx.check("VISOR no lista propuestas (403)", ctx.api("get", PROP, ctx.visor).status_code == 403)

    # ------------------------------------------------------------------ aplicacion controlada (Fase 5)
    CUFE_LISTADO = "9e" * 48
    listado = factura(4, CUFE_LISTADO, "100000")
    Factura.objects.filter(pk=listado.pk).update(
        source_system=Factura.SourceSystem.DIAN_LISTADO,
        subtotal=Decimal("0"),
        impuestos=Decimal("0"),
    )
    contenido2 = _xlsx(
        [["CNCSMK-4", "900111222", empresa.nit, 90000, hoy.isoformat(), CUFE_LISTADO]]
    )
    sub = ctx.api("post", PREVIEW, ctx.admin, files={"file": ("cncsmk2.xlsx", contenido2)})
    ctx.check("segundo listado (preview 200)", sub.status_code == 200, sub.text[:200])
    r = ctx.api(
        "post",
        CON,
        ctx.admin,
        json={
            "batch_uuid": sub.json()["uuid"],
            "periodo_inicio": hoy.isoformat(),
            "periodo_fin": hoy.isoformat(),
        },
    )
    c2 = r.json()
    lin = ctx.api("get", f"{CON}{c2['uuid']}/lineas/?page_size=50", ctx.admin).json()["results"]
    linea4 = next(x for x in lin if x["identidad"] == CUFE_LISTADO)
    ctx.check("la factura de listado difiere en el total", linea4["estado"] == "POR_REVISAR")

    r = ctx.api(
        "post",
        PROP,
        operador,
        json={
            "linea_uuid": linea4["uuid"],
            "tipo": "CORREGIR_DATOS",
            "motivo": "Total de la DIAN",
            "campos": ["total"],
        },
    )
    pid4 = r.json()["uuid"]
    ctx.check(
        "aplicar una propuesta pendiente (422)",
        ctx.api("post", f"{PROP}{pid4}/aplicar/", ctx.admin, json={}).status_code == 422,
    )
    ctx.api("post", f"{PROP}{pid4}/aprobar/", ctx.admin, json={})
    ctx.check(
        "OPERADOR no aplica (403)",
        ctx.api("post", f"{PROP}{pid4}/aplicar/", operador, json={}).status_code == 403,
    )
    ctx.check(
        "VISOR no aplica (403)",
        ctx.api("post", f"{PROP}{pid4}/aplicar/", ctx.visor, json={}).status_code == 403,
    )
    ctx.check(
        "el ERP sigue igual antes de aplicar",
        Factura.objects.get(pk=listado.pk).total == Decimal("100000"),
    )
    r = ctx.api("post", f"{PROP}{pid4}/aplicar/", ctx.admin, json={})
    ctx.check(
        "ADMIN aplica (200, APLICADA)",
        r.status_code == 200 and r.json()["estado"] == "APLICADA",
        r.text[:200],
    )
    ctx.check(
        "la factura de listado quedo con el total de la DIAN",
        Factura.objects.get(pk=listado.pk).total == Decimal("90000"),
    )
    ctx.check(
        "aplicar de nuevo (422)",
        ctx.api("post", f"{PROP}{pid4}/aplicar/", ctx.admin, json={}).status_code == 422,
    )

    # la propuesta aprobada antes sobre una factura con XML (CNCSMK-2) NO se aplica: sus datos son inmutables
    r = ctx.api("post", f"{PROP}{pid}/aplicar/", ctx.admin, json={})
    ctx.check("factura con XML: no se corrige (422)", r.status_code == 422, r.text[:200])
    ctx.check(
        "y su total no cambio", Factura.objects.get(numero="CNCSMK-2").total == Decimal("238000")
    )
