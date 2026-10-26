"""
Smoke HTTP del servicio RUT Digest (POST /api/v1/documentos/rut/digest/).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\rut_digest.py

La prueba con OCR real (~2 min) usa el PDF de `RUT_PDF_PRUEBA` o `RUT SINTEL 2026.pdf` de la raiz del repo; si no
existe, o no hay `.venv-ocr`, solo se prueban los controles de entrada y permisos. No crea datos en la BD.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from services.rut_digest.servicio import motor_por_defecto

URL = "/api/v1/documentos/rut/digest/"
RAIZ = Path(__file__).resolve().parents[2]


def run(ctx):
    r = ctx.api("post", URL, None)
    ctx.check("anonimo no entra (401/403)", r.status_code in (401, 403), str(r.status_code))
    r = ctx.api(
        "post",
        URL + "?modo=sync",
        ctx.visor,
        files={"archivo": ("rut.pdf", b"%PDF-1.7 x", "application/pdf")},
    )
    ctx.check("VISOR 403", r.status_code == 403, str(r.status_code))
    r = ctx.api("post", URL + "?modo=sync", ctx.admin)
    ctx.check(
        "sin archivo 400",
        r.status_code == 400 and r.json().get("codigo") == "sin_archivo",
        r.text[:120],
    )
    r = ctx.api(
        "post",
        URL + "?modo=sync",
        ctx.admin,
        files={"archivo": ("x.pdf", b"no es pdf", "application/pdf")},
    )
    ctx.check(
        "no es PDF 400",
        r.status_code == 400 and r.json().get("codigo") == "pdf_invalido",
        r.text[:120],
    )
    r = ctx.api(
        "post",
        URL + "?modo=sync&formato=docx",
        ctx.admin,
        files={"archivo": ("x.pdf", b"%PDF-1.7 x", "application/pdf")},
    )
    ctx.check("formato invalido 400", r.status_code == 400, str(r.status_code))
    r = ctx.api("get", URL + "00000000-0000-0000-0000-000000000000/", ctx.admin)
    ctx.check("trabajo inexistente 404", r.status_code == 404, str(r.status_code))

    pdf = Path(os.environ.get("RUT_PDF_PRUEBA") or RAIZ / "RUT SINTEL 2026.pdf")
    if not pdf.exists() or not motor_por_defecto().disponible():
        print(
            "  (omitida la prueba con OCR real: falta el PDF o el motor OCR: .venv-ocr local o RUT_OCR_URL)"
        )
        return
    contenido = pdf.read_bytes()
    r = ctx.api(
        "post",
        URL + "?modo=sync",
        ctx.admin,
        files={"archivo": (pdf.name, contenido, "application/pdf")},
        timeout=600,
    )
    ctx.check("RUT real procesado (200)", r.status_code == 200, r.text[:200])
    if r.status_code != 200:
        return
    d = r.json()["datos"]
    ctx.check(
        "NIT y DV leidos",
        (d["identificacion"]["nit"], d["identificacion"]["dv"]) == ("901123299", 1),
        str(d["identificacion"]),
    )
    ctx.check("razon social", d["identificacion"]["razon_social"] == "SINTEL TECNOLOGY SAS")
    ctx.check(
        "8 responsabilidades", len(d["responsabilidades"]) == 8, str(len(d["responsabilidades"]))
    )
    ctx.check("representante legal", d["representantes"][0]["primer_apellido"] == "DOMINGUEZ")
    ctx.check("RUT en tramite detectado", d["origen"]["documento_en_tramite"] is True)

    # Camino asincrono (el que usa la UI): POST -> 202 con trabajo -> sondeo del GET hasta LISTO (cola Celery).
    r = ctx.api("post", URL, ctx.admin, files={"archivo": (pdf.name, contenido, "application/pdf")})
    if r.status_code == 503:
        ctx.check(
            "sin cola: 503 cola_no_disponible", r.json().get("codigo") == "cola_no_disponible"
        )
        return
    ctx.check("asincrono acepta (202)", r.status_code == 202, r.text[:200])
    if r.status_code != 202:
        return
    job = r.json().get("id")
    ctx.check("asincrono devuelve el id del trabajo", bool(job), r.text[:200])
    ctx.check(
        "VISOR no consulta trabajos (403; la regla de dueno 404 esta en tests)",
        ctx.api("get", f"{URL}{job}/", ctx.visor).status_code == 403,
    )
    g = None
    for _ in range(150):  # hasta ~7,5 min; 202 = procesando, 200 = listo, otro = error del trabajo
        time.sleep(3)
        g = ctx.api("get", f"{URL}{job}/", ctx.admin)
        if g.status_code != 202:
            break
    ctx.check("asincrono termina 200 (sin ocr_no_disponible)", g.status_code == 200, g.text[:200])
    if g.status_code != 200:
        return
    d = g.json()["datos"]
    ctx.check(
        "asincrono: NIT y DV leidos",
        (d["identificacion"]["nit"], d["identificacion"]["dv"]) == ("901123299", 1),
    )

    # Alta del cliente con el RUT leido (lo que hace "Cargar RUT" de la UI al guardar).
    desde = "/api/v1/clientes/desde-rut/"
    ctx.check(
        "desde-rut: VISOR 403",
        ctx.api("post", desde, ctx.visor, json={"datos": d}).status_code == 403,
    )
    ctx.check(
        "desde-rut: sin datos 4xx (no 5xx)",
        400 <= ctx.api("post", desde, ctx.admin, json={}).status_code < 500,
    )
    r = ctx.api("post", desde, ctx.admin, json={"datos": d})
    ctx.check("desde-rut: 201 creado o 409 ya existe", r.status_code in (201, 409), r.text[:200])
    if r.status_code == 201:
        from apps.clientes.models import Cliente

        uuid_creado = r.json()["uuid"]
        ctx.cleanup(lambda: Cliente.objects.filter(uuid=uuid_creado).delete())
        ctx.check("desde-rut: NIT sin DV", r.json()["numero_documento"] == "901123299")
        r2 = ctx.api("post", desde, ctx.admin, json={"datos": d})
        ctx.check("desde-rut: repetir da 409", r2.status_code == 409, r2.text[:200])

    # Empresa central: el RUT leido la crea/actualiza y lanza la sincronizacion en paralelo. NUNCA se sobrescribe una
    # empresa real: si ya existe solo se comprueban los rechazos (403/409/422) y el estado inexistente (404).
    emp = "/api/v1/empresas/desde-rut/"
    ctx.check(
        "empresa desde-rut: VISOR 403",
        ctx.api("post", emp, ctx.visor, json={"datos": d}).status_code == 403,
    )
    malo = {
        **d,
        "identificacion": {**d["identificacion"], "dv": (d["identificacion"]["dv"] + 1) % 10},
    }
    ctx.check(
        "empresa desde-rut: DV malo 422",
        ctx.api("post", emp, ctx.admin, json={"datos": malo}).status_code == 422,
    )
    ctx.check(
        "empresa sincronizacion inexistente 404",
        ctx.api(
            "get",
            "/api/v1/empresas/sincronizacion/00000000-0000-0000-0000-000000000000/",
            ctx.admin,
        ).status_code
        == 404,
    )
    from apps.empresa.models import Empresa

    if Empresa.objects.exists():
        r = ctx.api("post", emp, ctx.admin, json={"datos": d})
        ctx.check("empresa existente: 409 sin sobrescribir", r.status_code == 409, r.text[:200])
        print(
            "  (la empresa ya existe: no se prueba el alta ni la sincronizacion para no tocar datos reales)"
        )
        return
    from apps.empresa.models import Sede

    sedes_previas = set(Sede.objects.values_list("id", flat=True))  # ya existian: no se tocan
    r = ctx.api("post", emp, ctx.admin, json={"datos": d})
    ctx.check("empresa desde-rut: 201 creada", r.status_code == 201, r.text[:200])
    if r.status_code != 201:
        return

    def _deshacer():
        Sede.objects.exclude(id__in=sedes_previas).delete()
        Empresa.objects.all().delete()  # solo se llega aqui si no habia empresa

    ctx.cleanup(_deshacer)
    sync_id = (r.json().get("sincronizacion") or {}).get("id")
    ctx.check("empresa: devuelve el id de la sincronizacion", bool(sync_id))
    g = None
    for _ in range(100):
        time.sleep(2)
        g = ctx.api("get", f"/api/v1/empresas/sincronizacion/{sync_id}/", ctx.admin)
        if g.status_code != 200 or g.json().get("estado") == "TERMINADA":
            break
    ctx.check(
        "empresa: sincronizacion TERMINADA",
        g.status_code == 200 and g.json().get("estado") == "TERMINADA",
        g.text[:200],
    )
    if g.status_code == 200:
        pasos = {p["clave"]: p for p in g.json()["pasos"]}
        ctx.check(
            "empresa: sin pasos con error",
            g.json().get("ok") is True,
            str({k: v["estado"] for k, v in pasos.items()}),
        )
        ctx.check(
            "empresa: modulos alineados",
            pasos["alineacion"]["estado"] in ("OK", "AVISO"),
            pasos["alineacion"]["detalle"],
        )
