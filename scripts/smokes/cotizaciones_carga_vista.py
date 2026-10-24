"""
Revision de SOLO LECTURA de las cotizaciones cargadas desde Excel (lo que ve la UI).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\cotizaciones_carga_vista.py

No crea ni modifica cotizaciones. Recorre por la API la lista y el detalle de cada cotizacion
cargada, compara con la BD, y prueba la pantalla del workspace y la descarga del PDF de una
muestra (exportar-pdf no cambia el estado).
"""

from __future__ import annotations

from decimal import Decimal

from django.apps import apps

COT = "/api/v1/cotizaciones/"
MUESTRA_PDF = 3


def run(ctx):
    Cot = apps.get_model("cotizaciones.Cotizacion")._default_manager
    en_bd = list(Cot.select_related("cliente").order_by("numero_cotizacion"))
    ctx.check("hay cotizaciones cargadas", len(en_bd) > 0, f"{len(en_bd)} en BD")

    # Lista paginada: recorrer todas las paginas.
    vistas, url = {}, COT
    while url:
        r = ctx.api("get", url, user=ctx.admin)
        ctx.check(f"lista 200 ({url[-30:]})", r.status_code == 200, r.text[:200])
        j = r.json()
        filas = j.get("results", j) if isinstance(j, dict) else j
        for f in filas:
            vistas[str(f.get("uuid"))] = f
        nxt = j.get("next") if isinstance(j, dict) else None
        url = nxt.split("://", 1)[-1].split("/", 1)[-1] if nxt else None
        url = "/" + url if url else None
    ctx.check("la lista expone todas", len(vistas) >= len(en_bd), f"{len(vistas)} vs {len(en_bd)}")

    # Detalle de cada una: totales y items coinciden con la BD.
    malas = []
    for c in en_bd:
        r = ctx.api("get", f"{COT}{c.uuid}/", user=ctx.admin)
        if r.status_code != 200:
            malas.append((c.numero_cotizacion, f"HTTP {r.status_code}"))
            continue
        d = r.json()
        items = d.get("items", [])
        if len(items) != c.items.count():
            malas.append((c.numero_cotizacion, f"items {len(items)} != {c.items.count()}"))
        if Decimal(str(d.get("total_con_impuestos"))) != c.total_con_impuestos:
            malas.append((c.numero_cotizacion, "total distinto"))
        if d.get("estado") != "BORRADOR":
            malas.append((c.numero_cotizacion, f"estado {d.get('estado')}"))
        if not d.get("cliente_nombre"):
            malas.append((c.numero_cotizacion, "sin nombre de cliente"))
    ctx.check("detalle de cada cotizacion coincide con la BD", not malas, str(malas[:5]))

    # VISOR puede leer pero no escribir.
    c0 = en_bd[0]
    r = ctx.api("get", f"{COT}{c0.uuid}/", user=ctx.visor)
    ctx.check("VISOR lee detalle", r.status_code == 200, r.text[:100])
    r = ctx.api("patch", f"{COT}{c0.uuid}/", user=ctx.visor, json={"tipo_cotizacion": "MIXTO"})
    ctx.check("VISOR no puede editar (403)", r.status_code == 403, f"{r.status_code}")

    # Pantalla del workspace (donde vive la pestana Cotizaciones).
    s = ctx.session(ctx.admin)
    r = s.get(ctx.url("/"))
    ctx.check("workspace 200", r.status_code == 200, f"{r.status_code}")
    ctx.check("pestana Cotizaciones presente", "cotizaciones" in r.text.lower())

    # PDF de una muestra (primera, del medio y ultima).
    for c in (en_bd[0], en_bd[len(en_bd) // 2], en_bd[-1])[:MUESTRA_PDF]:
        estado_antes = c.estado
        r = ctx.api("get", f"{COT}{c.uuid}/exportar-pdf/", user=ctx.admin)
        pdf = r.content[:4] == b"%PDF"
        ctx.check(
            f"PDF {c.numero_cotizacion}",
            r.status_code == 200 and pdf,
            f"{r.status_code} {len(r.content)} bytes",
        )
        c.refresh_from_db()
        ctx.check(f"PDF {c.numero_cotizacion} no cambia el estado", c.estado == estado_antes)
