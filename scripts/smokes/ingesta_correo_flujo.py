"""
Smoke HTTP de la ingesta de facturas por correo (Mail Digester): buscar -> bandeja -> validar/retirar -> Cargar.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\ingesta_correo_flujo.py

Sin Celery ni IMAP reales: la busqueda corre en el proceso del smoke contra un buzon IMAP falso (`tests.mail_fakes`);
todo lo demas (bandeja, acciones, carga, permisos, exclusion por buzon, pantalla) va por HTTP contra el runserver.
Los XML llevan el NIT de la empresa configurada (venta = emisor, compra = receptor) para clasificarse de verdad.
Todo lo que se crea (buzon, runs, archivos registrados, facturas) lleva el marcador `SMKMAIL` y se borra al final.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from unittest.mock import patch

BASE = "/api/v1/facturas/ingesta-correo/"
FECHAS = {"date_from": "2026-01-01", "date_to": "2026-01-31"}
TAG = "smkmail"  # CUFE de prueba: CUFEsmkmail...


def run(ctx):
    from django.contrib.auth import get_user_model
    from django.utils import timezone

    from apps.empresa.models import Empresa, MailInboxConfig
    from apps.empresa.services.business_service import MailInboxConfigService
    from apps.facturas.models import Factura, MailIngestionCandidate, MailIngestionRun
    from services.maildigester.tasks import search_billing_mail_candidates
    from tests.mail_fakes import FakeIMAPClient, adjunto, cufe, ubl

    empresa = Empresa.get_solo()
    if not ctx.check("hay una empresa configurada", empresa is not None):
        return
    nit = empresa.nit
    ajeno = "800111222"
    User = get_user_model()
    operador = User.objects.create_user(
        email="smk-mail-operador@sintel.local", password=ctx._clave, rol="OPERADOR"
    )

    def limpiar():
        Factura.objects.filter(cufe__startswith=f"CUFE{TAG}").delete()
        MailIngestionCandidate.objects.filter(cufe__startswith=f"CUFE{TAG}").delete()
        MailIngestionCandidate.objects.filter(
            run__mailbox_config__nombre__startswith="SMKMAIL"
        ).delete()
        MailIngestionRun.objects.filter(mailbox_config__nombre__startswith="SMKMAIL").delete()
        MailInboxConfig.objects.filter(nombre__startswith="SMKMAIL").delete()
        User.objects.filter(pk=operador.pk).delete()

    ctx.cleanup(limpiar)
    buzon = MailInboxConfigService.crear(
        {
            "nombre": "SMKMAIL buzon",
            "imap_host": "imap.smoke.test",
            "imap_username": "u",
            "imap_password": "x",
        }
    )
    ctx.check(
        "un buzon nuevo no marca ni mueve correos por defecto",
        buzon.imap_mark_as_seen is False and not buzon.imap_move_processed_to,
    )

    def xml(n, **kw):
        return adjunto(f"smk{n}.xml", ubl(f"SMK{n}", cufe(f"{TAG}{n:03d}"), **kw))

    def buscar(mensajes, task_id, **kw):
        cliente = mensajes if isinstance(mensajes, FakeIMAPClient) else FakeIMAPClient(mensajes)
        MailIngestionRun.objects.get_or_create(task_id=task_id, defaults={"mailbox_config": buzon})
        with patch("services.maildigester.pipeline.RealIMAPClient", cliente):
            search_billing_mail_candidates.apply(
                kwargs={"config_uuid": str(buzon.uuid), **FECHAS, **kw}, task_id=task_id
            ).get()
        MailIngestionRun.objects.filter(task_id=task_id).update(finished_at=timezone.now())
        return MailIngestionRun.objects.get(task_id=task_id), cliente

    # ------------------------------------------------------------------ permisos
    for ruta in ("pending/", "pending/summary/", "runs/"):
        ctx.check(
            f"GET {ruta} anonimo 401/403", ctx.api("get", BASE + ruta).status_code in (401, 403)
        )
        ctx.check(
            f"GET {ruta} VISOR 403 (trae datos de terceros)",
            ctx.api("get", BASE + ruta, ctx.visor).status_code == 403,
        )
        ctx.check(
            f"GET {ruta} OPERADOR 200", ctx.api("get", BASE + ruta, operador).status_code == 200
        )
        ctx.check(
            f"GET {ruta} ADMIN 200", ctx.api("get", BASE + ruta, ctx.admin).status_code == 200
        )
    ctx.check(
        "VISOR no carga",
        ctx.api(
            "post",
            BASE + "pending/import-selected/",
            ctx.visor,
            json={"candidate_uuids": ["00000000-0000-4000-8000-000000000000"]},
        ).status_code
        == 403,
    )

    # ------------------------------------------------------------------ busqueda -> bandeja: venta, compra y tercero
    mensajes = {
        1: [xml(1, emisor=nit)],  # VENTA: la empresa emite
        2: [xml(2, emisor="901999888", receptor=nit)],  # COMPRA: la empresa recibe
        3: [xml(3, emisor=ajeno, receptor="811000111")],  # tercero
        4: [
            adjunto("logo.png", b"\x89PNG", "image/png"),
            xml(4, emisor=nit),
        ],  # un correo con adjunto no XML + XML
    }
    run1, cliente = buscar(mensajes, "smkmail-1")
    ctx.check(
        "la busqueda termina lista para revision", run1.status == "READY_FOR_REVIEW", run1.status
    )
    ctx.check(
        "registro 4 archivos nuevos (no mas del tope)",
        run1.counts["files_registered"] == 4 and not run1.summary["has_more"],
        str(run1.counts),
    )
    ctx.check("el buzon no marco ni movio correos", cliente.finalizados == [])

    bandeja = ctx.api("get", BASE + "pending/", ctx.admin).json()
    filas = {
        c["numero"]: c
        for c in bandeja["results"]
        if c["cufe"] and c["cufe"].startswith(f"CUFE{TAG}")
    }
    ctx.check(
        "la bandeja lista los 4 pendientes",
        set(filas) == {"SMK1", "SMK2", "SMK3", "SMK4"},
        str(sorted(filas)),
    )
    ctx.check(
        "venta y compra quedan listas y cargables",
        all(
            filas[n]["status"] == "READY" and filas[n]["cargable"] for n in ("SMK1", "SMK2", "SMK4")
        ),
    )
    ctx.check(
        # E2E-07: `MailIngestionCandidate.CARGABLES` incluye REQUIRES_REVIEW a proposito
        # (modelo, docstring de CARGABLES): "cargarlo o retirarlo es decision del
        # usuario; si el documento no es de la empresa queda sin naturaleza (Revisar)".
        # La aserccion original ("no es cargable") no coincidia con esa regla ya
        # documentada -- no es un bug de carga, es un aviso con decision del usuario.
        "el tercero requiere revision y SI es cargable (decision del usuario)",
        filas["SMK3"]["status"] == "REQUIRES_REVIEW"
        and filas["SMK3"]["cargable"] is True
        and filas["SMK3"]["aviso"],
        str(filas["SMK3"]),
    )
    ctx.check(
        "la fila trae el correo de origen y la posicion del adjunto",
        (filas["SMK4"]["message_uid"], filas["SMK4"]["attachment_index"]) == (4, 1),
    )
    ctx.check(
        "la API no expone el XML ni el DTO en la lista",
        all("xml_text" not in f and "dto" not in f for f in filas.values()),
    )
    r = ctx.api("get", BASE + "pending/?status=REQUIRES_REVIEW", ctx.admin)
    ctx.check(
        "filtra por estado entre pendientes",
        [c["numero"] for c in r.json()["results"] if c["numero"].startswith("SMK")] == ["SMK3"],
    )
    resumen = ctx.api("get", BASE + "pending/summary/", ctx.admin).json()
    ctx.check(
        "los contadores salen del registro duradero",
        resumen["pendientes"] >= 4 and resumen["total_registrados"] >= 4,
    )

    # ------------------------------------------------------------------ repetir el mismo rango: no duplica
    run1.status = "SUCCESS"
    run1.save()
    antes = MailIngestionCandidate.objects.filter(cufe__startswith=f"CUFE{TAG}").count()
    # E2E-07 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): sin rescan=True,
    # la "memoria de escaneo" (MailMessageScan, correos ya completos con la version actual del
    # motor) salta por completo _registrar_item() para los 4 UIDs -- las aserciones de abajo
    # verifican la deduplicacion por sha256 de MailIngestionCandidate (still_pending/
    # already_registered), NO la memoria de escaneo (ese es skipped_already_scanned, otro
    # contador); con rescan=True se fuerza a revisar cada correo de nuevo y ejercitar
    # _registrar_item() de verdad.
    run2, _ = buscar(cliente, "smkmail-2", rescan=True)
    ctx.check(
        "repetir el rango no crea archivos nuevos",
        run2.counts["files_registered"] == 0
        and MailIngestionCandidate.objects.filter(cufe__startswith=f"CUFE{TAG}").count() == antes,
        str(run2.counts),
    )
    ctx.check("lo ya registrado sigue pendiente, no duplicado", run2.counts["still_pending"] == 4)
    run2.status = "SUCCESS"
    run2.save()

    # ------------------------------------------------------------------ retirar de la bandeja (el tercero) y validar
    por = {
        c.numero: c for c in MailIngestionCandidate.objects.filter(cufe__startswith=f"CUFE{TAG}")
    }
    r = ctx.api("post", f"{BASE}candidates/{por['SMK3'].uuid}/ignore/", ctx.admin)
    ctx.check(
        "retirar el tercero de la bandeja",
        r.status_code == 200 and r.json()["status"] == "IGNORED",
        r.text[:150],
    )
    ctx.check(
        "retirar: VISOR 403",
        ctx.api("post", f"{BASE}candidates/{por['SMK1'].uuid}/ignore/", ctx.visor).status_code
        == 403,
    )
    ctx.check(
        "ya no esta en la bandeja",
        "SMK3"
        not in {
            c["numero"] for c in ctx.api("get", BASE + "pending/", ctx.admin).json()["results"]
        },
    )
    run3, _ = buscar(cliente, "smkmail-3", rescan=True)
    ctx.check(
        "una nueva busqueda NO lo vuelve a presentar como pendiente",
        MailIngestionCandidate.objects.get(pk=por["SMK3"].pk).status == "IGNORED"
        and run3.counts["already_registered"] >= 1,
        str(run3.counts),
    )
    ctx.check(
        "retirar lo ya retirado: 409",
        ctx.api("post", f"{BASE}candidates/{por['SMK3'].uuid}/ignore/", ctx.admin).status_code
        == 409,
    )
    r = ctx.api("post", f"{BASE}candidates/{por['SMK1'].uuid}/revalidate/", ctx.admin)
    ctx.check(
        "validar re-analiza el XML (sigue READY)",
        r.status_code == 200 and r.json()["status"] == "READY",
        r.text[:150],
    )
    run3.status = "SUCCESS"
    run3.save()

    # ------------------------------------------------------------------ Cargar: venta y compra por separado
    r = ctx.api(
        "post",
        BASE + "pending/import-selected/",
        ctx.admin,
        json={
            "candidate_uuids": [str(por["SMK1"].uuid), str(por["SMK2"].uuid), str(por["SMK3"].uuid)]
        },
    )
    data = r.json()
    ctx.check(
        "cargar 200 con resultado por documento",
        r.status_code == 200 and len(data["results"]) == 3,
        r.text[:200],
    )
    ctx.check(
        "se cargaron la venta y la compra; el retirado se omitio",
        (data["imported"], data["skipped"], data["errors"]) == (2, 1, 0),
        str({k: data[k] for k in ("imported", "skipped", "errors")}),
    )
    ctx.check(
        "VENTA creada como venta",
        Factura.objects.get(cufe=por["SMK1"].cufe).naturaleza == Factura.Naturaleza.VENTA,
    )
    ctx.check(
        "COMPRA creada como compra",
        Factura.objects.get(cufe=por["SMK2"].cufe).naturaleza == Factura.Naturaleza.COMPRA,
    )
    por["SMK1"].refresh_from_db()
    por["SMK2"].refresh_from_db()
    ctx.check(
        "cada archivo queda vinculado a su factura",
        por["SMK1"].factura == Factura.objects.get(cufe=por["SMK1"].cufe)
        and por["SMK2"].factura is not None
        and por["SMK1"].acted_at is not None,
    )
    r = ctx.api(
        "post",
        BASE + "pending/import-selected/",
        ctx.admin,
        json={"candidate_uuids": [str(por["SMK1"].uuid)]},
    )
    ctx.check(
        "doble clic: no se vuelve a cargar",
        r.json()["imported"] == 0
        and r.json()["skipped"] == 1
        and Factura.objects.filter(cufe=por["SMK1"].cufe).count() == 1,
    )
    ctx.check(
        "lo cargado salio de la bandeja",
        not {"SMK1", "SMK2", "SMK3"}
        & {c["numero"] for c in ctx.api("get", BASE + "pending/", ctx.admin).json()["results"]},
    )
    run4, _ = buscar(cliente, "smkmail-4", rescan=True)
    ctx.check(
        "buscar otra vez no resucita lo cargado ni lo retirado",
        run4.counts["already_registered"] >= 3
        and Factura.objects.filter(cufe__startswith=f"CUFE{TAG}").count() == 2,
        str(run4.counts),
    )
    run4.status = "SUCCESS"
    run4.save()

    # ------------------------------------------------------------------ el mismo archivo en otro correo y con otro nombre
    contenido = ubl("SMK5", cufe(f"{TAG}005"), emisor=nit)
    run5, _ = buscar(
        {
            10: [adjunto("original.xml", contenido)],
            11: [adjunto("reenviado_otro_nombre.xml", contenido)],
        },
        "smkmail-5",
    )
    ctx.check(
        "mismo contenido en dos correos = un solo registro",
        MailIngestionCandidate.objects.filter(cufe__startswith=f"CUFE{TAG}005").count() == 1
        and run5.counts["xml_detected"] == 2,
    )
    run5.status = "SUCCESS"
    run5.save()

    # ------------------------------------------------------------------ limite de 20 archivos por lote
    muchos = {u: [xml(100 + u)] for u in range(20, 45)}  # 25 correos de 1 XML
    run6, c6 = buscar(muchos, "smkmail-6")
    ctx.check(
        "un lote registra como maximo 20 archivos nuevos",
        run6.counts["files_registered"] == 20 and run6.summary["has_more"] is True,
        str(run6.counts),
    )
    ctx.check(
        "avisa que hay otro lote y desde donde seguir",
        run6.summary["resume_after_uid"] == 39 and "siguiente lote" in run6.summary["batch_notice"],
    )
    run6.status = "SUCCESS"
    run6.save()
    run7, _ = buscar(c6, "smkmail-7", after_uid=run6.summary["resume_after_uid"])
    ctx.check(
        "el siguiente lote toma el resto sin duplicar",
        run7.counts["files_registered"] == 5
        and not run7.summary["has_more"]
        and MailIngestionCandidate.objects.filter(cufe__startswith=f"CUFE{TAG}1").count() == 25,
        str(run7.counts),
    )
    run7.status = "SUCCESS"
    run7.save()

    # ------------------------------------------------------------------ un buzon, un run activo a la vez; importacion directa apagada
    run8 = MailIngestionRun.objects.create(
        task_id="smkmail-8", mailbox_config=buzon, status="SEARCHING"
    )
    r = ctx.api(
        "post", BASE + "search/", ctx.admin, json={"config_uuid": str(buzon.uuid), **FECHAS}
    )
    ctx.check(
        "otra busqueda del mismo buzon en curso: 409",
        r.status_code == 409
        and r.json()["error"] == "ingesta_en_curso"
        and r.json()["run_uuid"] == str(run8.uuid),
        r.text[:200],
    )
    cuerpo_scan = {"config_uuid": str(buzon.uuid), **FECHAS}
    r = ctx.api("post", BASE + "scan/", ctx.admin, json=cuerpo_scan)
    ctx.check(
        "escaneo por periodos con otra busqueda en curso: 409",
        r.status_code == 409 and r.json()["error"] == "ingesta_en_curso",
        r.text[:200],
    )
    MailIngestionRun.objects.filter(pk=run8.pk).update(status="SUCCESS")
    MailIngestionRun.objects.filter(pk=run8.pk).update(
        started_at=timezone.now() - timedelta(minutes=1)
    )
    runs_antes = MailIngestionRun.objects.filter(mailbox_config=buzon).count()
    r = ctx.api("post", BASE + "run/", ctx.admin, json={"config_uuid": str(buzon.uuid)})
    ctx.check(
        "Procesar bandeja completa (importacion directa) esta apagado: 403",
        r.status_code == 403 and r.json()["error"] == "direct_import_disabled",
        r.text[:200],
    )
    ctx.check(
        "y no creo ningun run",
        MailIngestionRun.objects.filter(mailbox_config=buzon).count() == runs_antes,
    )

    # ------------------------------------------------------------------ escaneo por periodos (el motor encadena meses y lotes)
    ctx.check(
        "escaneo: VISOR 403",
        ctx.api("post", BASE + "scan/", ctx.visor, json=cuerpo_scan).status_code == 403,
    )
    ctx.check(
        "escaneo: rango invertido 400",
        ctx.api(
            "post", BASE + "scan/", ctx.admin, json={**cuerpo_scan, "date_from": "2026-03-01"}
        ).status_code
        == 400,
    )
    ctx.check(
        "escaneo inexistente: 404",
        ctx.api("get", BASE + "scans/00000000-0000-4000-8000-000000000000/", ctx.admin).status_code
        == 404,
    )
    from datetime import date

    from apps.facturas.services import mail_ingestion_service as svc_mail

    class BuzonConFechas(FakeIMAPClient):
        def __init__(self, mensajes, fechas):
            super().__init__(mensajes)
            self.fechas = fechas

        def search_uids_by_date_range(self, date_from=None, date_to=None):
            return sorted(
                u for u, f in self.fechas.items() if date_from <= f.isoformat() <= date_to
            )

    # E2E-07: UIDs 900/901 (no 1/2) -- los UIDs 1-4 de este mismo buzon ya quedaron
    # marcados "escaneados completos" (MailMessageScan) mas arriba; reusarlos aqui
    # activaria la memoria de escaneo y el escaneo por periodos no registraria nada.
    cliente_scan = BuzonConFechas(
        {900: [xml(900, emisor=nit)], 901: [xml(901, emisor="901999888", receptor=nit)]},
        {900: date(2026, 1, 10), 901: date(2026, 2, 12)},
    )

    def _lote(
        kwargs, task_id
    ):  # el apply_async de cada lote corre en el acto, como lo haria el worker
        search_billing_mail_candidates.apply(kwargs=kwargs, task_id=task_id)

    with (
        patch(
            "services.maildigester.tasks.search_billing_mail_candidates.apply_async",
            side_effect=_lote,
        ),
        patch("services.maildigester.pipeline.RealIMAPClient", cliente_scan),
    ):
        # autocommit: el on_commit del servicio dispara el primer lote y el motor encadena el resto
        scan_id, _ = svc_mail.iniciar_escaneo(
            config_uuid=buzon.uuid, date_from=date(2026, 1, 1), date_to=date(2026, 2, 28)
        )
    r = ctx.api("get", f"{BASE}scans/{scan_id}/", ctx.admin)
    d = r.json() if r.status_code == 200 else {}
    ctx.check(
        "escaneo: el motor recorrio los 2 meses y termino",
        d.get("estado") == "TERMINADO" and d.get("periodos_total") == 2 and d.get("lotes") == 2,
        r.text[:300],
    )
    ctx.check(
        "escaneo: registro los 2 XML y no marco ni movio correos",
        d.get("totales", {}).get("files_registered") == 2 and cliente_scan.finalizados == [],
        r.text[:300],
    )
    ctx.check(
        "escaneo: VISOR no ve el avance",
        ctx.api("get", f"{BASE}scans/{scan_id}/", ctx.visor).status_code == 403,
    )

    # ------------------------------------------------------------------ el XML: contenido, huella y purga
    c = por["SMK2"]
    x = ctx.api("get", f"{BASE}candidates/{c.uuid}/xml/", ctx.admin)
    ctx.check(
        "el XML guardado se descarga idéntico (sha256)",
        x.status_code == 200 and hashlib.sha256(x.content).hexdigest() == c.sha256,
    )
    ctx.check(
        "el XML: VISOR 403",
        ctx.api("get", f"{BASE}candidates/{c.uuid}/xml/", ctx.visor).status_code == 403,
    )

    # ------------------------------------------------------------------ pantalla
    admin_s, visor_s = ctx.session(ctx.admin), ctx.session(ctx.visor)
    pagina = admin_s.get(ctx.url("/"), timeout=60).text
    ctx.check(
        "pantalla: boton de buscar y de la bandeja",
        'id="btn-sync-mail"' in pagina
        and 'id="btn-bandeja-correo"' in pagina
        and 'id="btn-escanear-correo"' in pagina,
    )
    ctx.check("pantalla: ya no hay 'Procesar toda la bandeja'", "btn-sync-mail-full" not in pagina)
    js = admin_s.get(ctx.url("/static/facturas/js/facturas_main.js"), timeout=60).text
    ctx.check(
        "el JS de la bandeja se sirve",
        "mostrarBandejaPendientes" in js and "procesarBandejaCompleta" not in js,
    )
    ctx.check(
        "pantalla VISOR no tiene la bandeja",
        'id="btn-bandeja-correo"' not in visor_s.get(ctx.url("/"), timeout=60).text,
    )
