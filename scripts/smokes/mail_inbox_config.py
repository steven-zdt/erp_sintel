"""Smoke de MailInboxConfig (Fase 6, paso 6.1). Correr con scripts/smoke_http.py."""

import secrets

from apps.empresa.models import MailInboxConfig
from services.security.crypto import decrypt_password

API = "/api/v1/empresas/mail-inbox-config/"


def run(ctx):
    ctx.cleanup(lambda: MailInboxConfig.objects.filter(nombre__startswith="SMK").delete())
    secreto = secrets.token_urlsafe(12)
    payload = {
        "nombre": "SMK buzon",
        "email_address": "smk@example.com",
        "provider": "custom",
        "imap_host": "127.0.0.1",
        "imap_port": 9,  # puerto cerrado: la prueba de conexion debe fallar rapido
        "imap_ssl": False,
        "imap_username": "smk@example.com",
        "imap_password": secreto,
    }

    ctx.check("anonimo 401", ctx.api("get", API).status_code == 401)
    r = ctx.api("post", API, ctx.admin, json=payload)
    ctx.check("crear 201", r.status_code == 201, r.text[:200])
    uuid = r.json().get("uuid")
    ctx.check("respuesta sin secretos", secreto not in r.text and "imap_password" not in r.json())
    cfg = MailInboxConfig.objects.get(uuid=uuid)
    ctx.check(
        "contrasena cifrada en BD",
        cfg.imap_password != secreto and decrypt_password(cfg.imap_password) == secreto,
    )

    r = ctx.api("post", API, ctx.admin, json={**payload, "imap_password": ""})
    ctx.check("crear sin contrasena 400", r.status_code == 400 and "imap_password" in r.json())
    ctx.check("visor lee", ctx.api("get", API, ctx.visor).status_code == 200)
    ctx.check("visor no crea 403", ctx.api("post", API, ctx.visor, json=payload).status_code == 403)

    r = ctx.api("patch", f"{API}{uuid}/", ctx.admin, json={"nombre": "SMK 2", "imap_password": ""})
    cfg.refresh_from_db()
    ctx.check(
        "patch conserva la contrasena",
        r.status_code == 200 and decrypt_password(cfg.imap_password) == secreto,
    )
    r = ctx.api("post", f"{API}{uuid}/test-connection/", ctx.admin)
    ctx.check(
        "test-connection puerto cerrado 400",
        r.status_code == 400 and r.json()["ok"] is False,
        r.text[:200],
    )

    s = ctx.session(ctx.admin)
    r = s.get(ctx.url("/ui/empresa/mailinboxconfig/tabla/"))
    ctx.check(
        "tabla con data-uuid y sin secretos",
        f'data-uuid="{uuid}"' in r.text and secreto not in r.text,
    )
    r = s.patch(ctx.url(f"{API}{uuid}/"), json={"is_active": False}, headers=s.csrf_headers)
    ctx.check("patch por sesion con CSRF 200", r.status_code == 200, r.text[:200])
    ctx.check(
        "patch por sesion sin CSRF 403",
        s.patch(ctx.url(f"{API}{uuid}/"), json={}).status_code == 403,
    )
    ctx.check("delete 204", ctx.api("delete", f"{API}{uuid}/", ctx.admin).status_code == 204)
