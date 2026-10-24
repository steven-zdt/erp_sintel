"""
Smoke HTTP del servicio RUT Digest (POST /api/v1/documentos/rut/digest/).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\rut_digest.py

La prueba con OCR real (~2 min) usa el PDF de `RUT_PDF_PRUEBA` o `RUT SINTEL 2026.pdf` de la raiz del repo; si no
existe, o no hay `.venv-ocr`, solo se prueban los controles de entrada y permisos. No crea datos en la BD.
"""

from __future__ import annotations

import os
from pathlib import Path

from services.rut_digest.motor_rapidocr import MotorRapidOcr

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
    if not pdf.exists() or not MotorRapidOcr().disponible():
        print("  (omitida la prueba con OCR real: falta el PDF o .venv-ocr)")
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
