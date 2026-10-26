"""
Smoke HTTP de los documentos que cambian en la empresa: el RUT (DIAN) y el certificado de existencia y
representacion legal / matricula mercantil (Camara de Comercio).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\empresa_documentos.py

Cubre: permisos por rol (anonimo/VISOR/OPERADOR/ADMIN), controles de entrada, carga del certificado real
(`Camara_Comercio_2026.pdf` de la raiz; si no esta, se omite esa parte), idempotencia, descarga identica, vista previa
de cambios, aplicar a la empresa, alineacion fiscal/contable, vista previa y actualizacion con el RUT (datos del PoC), la
pantalla (pestana y tarjeta de "Editar empresa") y, si hay motor OCR, el ciclo real: leer el RUT -> actualizar la empresa
-> el PDF queda guardado y vinculado a la empresa.

La empresa es una sola y es la real: todo lo que el smoke cambia en ella (campos del certificado y del RUT, marca de
"aplicado") se restaura al terminar, y los certificados y PDF de RUT que crea se borran.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
from pathlib import Path

from services.rut_digest.servicio import motor_por_defecto

RAIZ = Path(__file__).resolve().parents[2]
CERT = "/api/v1/empresas/certificados-existencia/"
ALINEACION = CERT + "alineacion/"
RUT_CAMBIOS = "/api/v1/empresas/rut-cambios/"
DESDE_RUT = "/api/v1/empresas/desde-rut/"
DIGEST = "/api/v1/documentos/rut/digest/"
PDF_CERT = RAIZ / "Camara_Comercio_2026.pdf"
PDF_RUT = RAIZ / "RUT SINTEL 2026.pdf"
POC = RAIZ / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"
NIT_SINTEL = "901123299"


def _pdf_de_otro_tipo() -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i in range(30):
        c.drawString(
            40, 800 - i * 20, f"Factura de venta numero {i} de un proveedor cualquiera de prueba"
        )
    c.save()
    return buf.getvalue()


def _instantanea(empresa) -> dict:
    """Todos los campos de la Empresa (para restaurarla tal cual al terminar)."""
    return {
        f.attname: getattr(empresa, f.attname)
        for f in empresa._meta.concrete_fields
        if f.name not in ("id", "created_at", "updated_at")
    }


def run(ctx):
    from django.contrib.auth import get_user_model

    from apps.core.models import ArchivoRut
    from apps.empresa.models import CertificadoExistencia, Empresa

    empresa = Empresa.get_solo()
    if not ctx.check("hay una empresa configurada", empresa is not None):
        return
    foto = _instantanea(empresa)
    ctx.cleanup(lambda: Empresa.objects.filter(pk=empresa.pk).update(**foto))

    User = get_user_model()
    operador = User.objects.create_user(
        email="smk-empdoc-operador@sintel.local", password=ctx._clave, rol="OPERADOR"
    )
    ctx.cleanup(lambda: User.objects.filter(pk=operador.pk).delete())
    certificados_previos = set(CertificadoExistencia.objects.values_list("pk", flat=True))
    archivos_previos = set(ArchivoRut.objects.values_list("pk", flat=True))

    def limpiar_creados():
        for c in CertificadoExistencia.objects.exclude(pk__in=certificados_previos):
            c.archivo.delete(save=False)
            c.delete()
        for a in ArchivoRut.objects.exclude(pk__in=archivos_previos):
            a.archivo.delete(save=False)
            a.delete()

    ctx.cleanup(limpiar_creados)

    # ------------------------------------------------------------------ permisos
    for ruta in (CERT, ALINEACION):
        ctx.check(f"GET {ruta} anonimo 401/403", ctx.api("get", ruta).status_code in (401, 403))
        ctx.check(f"GET {ruta} VISOR 403", ctx.api("get", ruta, ctx.visor).status_code == 403)
        ctx.check(f"GET {ruta} OPERADOR 200", ctx.api("get", ruta, operador).status_code == 200)
        ctx.check(f"GET {ruta} ADMIN 200", ctx.api("get", ruta, ctx.admin).status_code == 200)
    pdf_falso = {"archivo": ("c.pdf", b"%PDF-1.7 x", "application/pdf")}
    ctx.check(
        "subir: VISOR 403", ctx.api("post", CERT, ctx.visor, files=pdf_falso).status_code == 403
    )
    ctx.check(
        "subir: OPERADOR 403 (solo ADMIN)",
        ctx.api("post", CERT, operador, files=pdf_falso).status_code == 403,
    )
    datos_poc = json.loads(POC.read_text(encoding="utf-8"))
    ctx.check(
        "rut-cambios: VISOR 403",
        ctx.api("post", RUT_CAMBIOS, ctx.visor, json={"datos": datos_poc}).status_code == 403,
    )
    ctx.check(
        "rut-cambios: OPERADOR 403",
        ctx.api("post", RUT_CAMBIOS, operador, json={"datos": datos_poc}).status_code == 403,
    )

    # ------------------------------------------------------------------ controles de entrada
    r = ctx.api("post", CERT, ctx.admin)
    ctx.check("subir sin archivo -> 4xx", 400 <= r.status_code < 500, str(r.status_code))
    r = ctx.api(
        "post",
        CERT,
        ctx.admin,
        files={"archivo": ("x.pdf", b"esto no es un pdf", "application/pdf")},
    )
    ctx.check(
        "subir algo que no es PDF -> 400 pdf_invalido",
        r.status_code == 400 and r.json().get("codigo") == "pdf_invalido",
        r.text[:150],
    )
    r = ctx.api(
        "post",
        CERT,
        ctx.admin,
        files={"archivo": ("otro.pdf", _pdf_de_otro_tipo(), "application/pdf")},
    )
    ctx.check(
        "subir un PDF que no es certificado -> 422 no_es_certificado",
        r.status_code == 422 and r.json().get("codigo") == "no_es_certificado",
        r.text[:150],
    )
    ctx.check(
        "lo rechazado no se guarda",
        CertificadoExistencia.objects.exclude(pk__in=certificados_previos).count() == 0,
    )

    # ------------------------------------------------------------------ RUT: ver que cambia y actualizar
    antes_dir = empresa.direccion
    empresa.refresh_from_db()
    r = ctx.api("post", RUT_CAMBIOS, ctx.admin, json={"datos": datos_poc})
    ctx.check(
        "rut-cambios: 200 con la lista de cambios",
        r.status_code == 200 and {"existe", "cambios"} <= set(r.json()),
        r.text[:200],
    )
    empresa.refresh_from_db()
    ctx.check(
        "rut-cambios no guarda nada",
        empresa.direccion == foto["direccion"] or empresa.direccion == antes_dir,
    )
    malo = json.loads(json.dumps(datos_poc))
    malo["identificacion"]["dv"] = 9
    ctx.check(
        "rut-cambios: un RUT con DV malo -> 422",
        ctx.api("post", RUT_CAMBIOS, ctx.admin, json={"datos": malo}).status_code == 422,
    )
    ctx.check(
        "rut-cambios: sin datos -> 4xx",
        400 <= ctx.api("post", RUT_CAMBIOS, ctx.admin, json={}).status_code < 500,
    )
    ctx.check(
        "rut-cambios: ajuste no permitido -> 4xx",
        400
        <= ctx.api(
            "post",
            RUT_CAMBIOS,
            ctx.admin,
            json={"datos": datos_poc, "ajustes": {"owner_email": "x@y.co"}},
        ).status_code
        < 500,
    )

    r = ctx.api(
        "post",
        DESDE_RUT,
        ctx.admin,
        json={"datos": datos_poc, "sobrescribir": True, "sincronizar": False},
    )
    ctx.check(
        "actualizar la empresa con el RUT (desde-rut, 200)", r.status_code == 200, r.text[:200]
    )
    empresa.refresh_from_db()
    ctx.check("quedo la marca de RUT verificado", empresa.rut_verificado_en is not None)
    r = ctx.api("post", RUT_CAMBIOS, ctx.admin, json={"datos": datos_poc})
    ctx.check(
        "despues de actualizar, el mismo RUT ya no propone cambios",
        r.status_code == 200 and r.json()["cambios"] == [],
        r.text[:200],
    )
    al = ctx.api("get", ALINEACION, ctx.admin).json()
    ctx.check(
        "alineacion: RUT al dia",
        {i["codigo"]: i for i in al["items"]}["rut_actualizado"]["estado"] == "OK",
    )

    def ciclo_certificado():
        # ------------------------------------------------------------------ certificado real (matricula mercantil)
        empresa.refresh_from_db()  # el RUT de arriba dejo el NIT de SINTEL (se restaura al final)
        if not PDF_CERT.exists() or empresa.nit != NIT_SINTEL:
            print(
                "  (omitido el ciclo del certificado: falta Camara_Comercio_2026.pdf o la empresa no es SINTEL)"
            )
        else:
            contenido = PDF_CERT.read_bytes()
            huella = hashlib.sha256(contenido).hexdigest()
            ya_estaba = CertificadoExistencia.objects.filter(sha256=huella).first()
            aplicado_antes = ya_estaba.aplicado_en if ya_estaba else None
            if ya_estaba:
                ctx.cleanup(
                    lambda: CertificadoExistencia.objects.filter(pk=ya_estaba.pk).update(
                        aplicado_en=aplicado_antes
                    )
                )
            r = ctx.api(
                "post",
                CERT,
                ctx.admin,
                files={"archivo": (PDF_CERT.name, contenido, "application/pdf")},
            )
            ctx.check(
                "subir el certificado real (201 nuevo o 200 ya guardado)",
                r.status_code in (200, 201),
                r.text[:200],
            )
            if r.status_code not in (200, 201):
                return  # nada mas que probar del certificado; sigue la pantalla
            cuerpo = r.json()
            uuid = cuerpo["uuid"]
            ctx.check(
                "lee el NIT/representante/grupo NIIF",
                (cuerpo["representante_legal_documento"], cuerpo["grupo_niif"])
                == ("80812739", "GRUPO_2"),
                str(cuerpo.get("grupo_niif")),
            )
            ctx.check(
                "lee fecha de expedicion y codigo de verificacion",
                (cuerpo["fecha_expedicion"], cuerpo["codigo_verificacion"])
                == ("2026-07-10", "B26285224C1387"),
            )
            ctx.check(
                "trae la vista previa de cambios y la alineacion",
                {"cambios_propuestos", "cambios_vs_anterior", "alineacion"} <= set(cuerpo),
            )
            r = ctx.api(
                "post",
                CERT,
                ctx.admin,
                files={"archivo": (PDF_CERT.name, contenido, "application/pdf")},
            )
            ctx.check(
                "subir el mismo PDF otra vez: 200 y no duplica",
                r.status_code == 200 and r.json()["creado"] is False and r.json()["uuid"] == uuid,
                r.text[:150],
            )
            ctx.check(
                "quedo un solo registro de ese PDF",
                CertificadoExistencia.objects.filter(sha256=huella).count() == 1,
            )

            lista = ctx.api("get", CERT, ctx.admin).json()
            filas = lista.get("results", lista)
            ctx.check("el listado lo trae", any(f["uuid"] == uuid for f in filas))
            det = ctx.api("get", f"{CERT}{uuid}/", ctx.admin)
            ctx.check(
                "detalle con la lectura completa",
                det.status_code == 200 and det.json()["datos"]["matricula"]["numero"] == "02874836",
            )
            pdf = ctx.api("get", f"{CERT}{uuid}/descargar/", ctx.admin)
            ctx.check(
                "descarga el PDF idéntico (sha256)",
                pdf.status_code == 200 and hashlib.sha256(pdf.content).hexdigest() == huella,
            )
            ctx.check(
                "descarga: VISOR 403",
                ctx.api("get", f"{CERT}{uuid}/descargar/", ctx.visor).status_code == 403,
            )
            ctx.check(
                "el certificado no se borra (405)",
                ctx.api("delete", f"{CERT}{uuid}/", ctx.admin).status_code == 405,
            )
            ctx.check(
                "uuid inexistente 404",
                ctx.api(
                    "get", f"{CERT}00000000-0000-4000-8000-000000000000/", ctx.admin
                ).status_code
                == 404,
            )

            # vista previa de cambios y alineacion (antes de aplicar)
            c = ctx.api("get", f"{CERT}{uuid}/cambios/", ctx.admin)
            ctx.check(
                "cambios: 200 con propuestos y vs_anterior",
                c.status_code == 200 and {"propuestos", "vs_anterior"} <= set(c.json()),
                c.text[:150],
            )
            al = ctx.api("get", ALINEACION, ctx.admin).json()
            codigos = {i["codigo"] for i in al["items"]}
            ctx.check(
                "alineacion: estado y conteos",
                al["estado"] in ("OK", "AVISO", "ALERTA") and "alertas" in al and "avisos" in al,
            )
            ctx.check(
                "alineacion cubre lo legal, fiscal y contable",
                {"vigencia", "matricula", "representante", "ciiu", "reglas", "periodos"} <= codigos,
                str(sorted(codigos)),
            )
            ctx.check(
                "alineacion: documentos RUT y certificado",
                {"rut", "certificado"} <= set(al["documentos"])
                and al["documentos"]["certificado"]["uuid"] == uuid,
            )

            # aplicar a la empresa (se restaura al final)
            ctx.check(
                "aplicar: VISOR 403",
                ctx.api("post", f"{CERT}{uuid}/aplicar/", ctx.visor).status_code == 403,
            )
            ctx.check(
                "aplicar: OPERADOR 403",
                ctx.api("post", f"{CERT}{uuid}/aplicar/", operador).status_code == 403,
            )
            a = ctx.api("post", f"{CERT}{uuid}/aplicar/", ctx.admin)
            ctx.check("aplicar (ADMIN) 200", a.status_code == 200, a.text[:200])
            empresa.refresh_from_db()
            ctx.check(
                "la empresa quedo con grupo NIIF, matricula y representante",
                (
                    empresa.grupo_niif,
                    empresa.matricula_mercantil,
                    empresa.representante_legal_documento,
                )
                == ("GRUPO_2", "02874836", "80812739"),
            )
            ctx.check(
                "aplicar otra vez no cambia nada",
                ctx.api("post", f"{CERT}{uuid}/aplicar/", ctx.admin).json()["cambios"] == [],
            )
            c = ctx.api("get", f"{CERT}{uuid}/cambios/", ctx.admin).json()
            ctx.check("tras aplicar no quedan cambios propuestos", c["propuestos"] == [])
            al = ctx.api("get", ALINEACION, ctx.admin).json()
            ctx.check(
                "tras aplicar: el marco contable queda al dia",
                {i["codigo"]: i for i in al["items"]}["grupo_niif"]["estado"] == "OK",
            )
            ctx.check(
                "tras aplicar: ya no avisa de certificado sin aplicar",
                "certificado_sin_aplicar" not in {i["codigo"] for i in al["items"]},
            )

    ciclo_certificado()

    # ------------------------------------------------------------------ pantalla
    admin_s, visor_s, oper_s = ctx.session(ctx.admin), ctx.session(ctx.visor), ctx.session(operador)
    pagina = lambda s: s.get(ctx.url("/"), timeout=60).text  # noqa: E731
    p_admin, p_visor, p_oper = pagina(admin_s), pagina(visor_s), pagina(oper_s)
    ctx.check(
        "pantalla ADMIN: pestana y boton de subir",
        "subtab-existencia" in p_admin and "data-cert-subir" in p_admin,
    )
    ctx.check(
        "pantalla ADMIN: botones Actualizar RUT y certificado nuevo",
        "data-cert-rut-actualizar" in p_admin and "data-cert-matricula-actualizar" in p_admin,
    )
    ctx.check(
        "pantalla OPERADOR: ve la pestana pero no sube",
        "subtab-existencia" in p_oper and "data-cert-subir" not in p_oper,
    )
    ctx.check(
        "pantalla VISOR: no ve nada de esto",
        "subtab-existencia" not in p_visor and "data-cert-root" not in p_visor,
    )
    form = admin_s.get(ctx.url("/api/v1/empresas/gestor-offcanvas/"), timeout=60).text
    ctx.check(
        "Editar empresa: pide el certificado",
        'data-cert-modo="form"' in form and "data-cert-subir" in form,
    )
    js = admin_s.get(ctx.url("/static/empresa/js/features/certificado_existencia.js"), timeout=60)
    ctx.check(
        "el JS del modulo se sirve",
        js.status_code == 200 and "data-cert-" in js.text or "[data-cert-" in js.text,
    )

    # ------------------------------------------------------------------ ciclo real del RUT (OCR)
    if not PDF_RUT.exists() or not motor_por_defecto().disponible():
        print(
            "  (omitido el ciclo real del RUT: falta el PDF o el motor OCR: .venv-ocr local o RUT_OCR_URL)"
        )
        return
    contenido = PDF_RUT.read_bytes()
    t0 = time.time()
    r = ctx.api(
        "post",
        DIGEST + "?modo=sync",
        ctx.admin,
        files={"archivo": (PDF_RUT.name, contenido, "application/pdf")},
        timeout=900,
    )
    ctx.check("leer el RUT real (OCR) 200", r.status_code == 200, r.text[:200])
    if r.status_code != 200:
        return
    lectura = r.json()
    ctx.check("la lectura devuelve el id del PDF guardado", bool(lectura.get("archivo_rut_uuid")))
    ctx.check(
        f"el RUT leido es el de la empresa ({round(time.time() - t0)} s)",
        lectura["datos"]["identificacion"]["nit"] == empresa.nit,
    )
    r = ctx.api("post", RUT_CAMBIOS, ctx.admin, json={"datos": lectura["datos"]})
    ctx.check("vista previa con el RUT leido (200)", r.status_code == 200, r.text[:200])
    r = ctx.api(
        "post",
        DESDE_RUT,
        ctx.admin,
        json={
            "datos": lectura["datos"],
            "archivo_rut_uuid": lectura["archivo_rut_uuid"],
            "sobrescribir": True,
            "sincronizar": False,
        },
    )
    ctx.check("actualizar la empresa con el RUT leido (200)", r.status_code == 200, r.text[:200])
    vinculo = ArchivoRut.objects.filter(uuid=lectura["archivo_rut_uuid"]).first()
    ctx.check(
        "el PDF del RUT quedo vinculado a la empresa",
        vinculo is not None
        and (vinculo.entidad_tipo, vinculo.entidad_ref) == ("EMPRESA", str(empresa.pk)),
    )
    al = ctx.api("get", ALINEACION, ctx.admin).json()
    ctx.check(
        "alineacion: el historial del RUT lo lista",
        lectura["archivo_rut_uuid"] in [a["uuid"] for a in al["documentos"]["rut"]["archivos"]],
    )
    d = ctx.api("get", f"/api/v1/documentos/rut/archivos/{lectura['archivo_rut_uuid']}/", ctx.admin)
    ctx.check(
        "se descarga el PDF del RUT guardado",
        d.status_code == 200
        and hashlib.sha256(d.content).hexdigest() == hashlib.sha256(contenido).hexdigest(),
    )
