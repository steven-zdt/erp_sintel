"""
Lanzador REMOTO (streamable HTTP) de los servidores MCP de solo lectura del ERP.

Envuelve `erp-postgres-ro` o `erp-dian-conciliacion` (los mismos objetos que usa stdio, con
todas sus barreras de solo lectura) con:
- autenticacion Bearer: el servidor solo conoce el HASH SHA-256 de cada token (ERP_MCP_TOKEN_HASHES,
  separados por coma, opcionalmente `etiqueta:hash`), nunca el token;
- escucha SOLO en 127.0.0.1: para llegar desde fuera se usa un tunel privado (Tailscale o Cloudflare
  Tunnel con Access) hacia ese puerto; no se publica el puerto ni PostgreSQL;
- proteccion contra DNS rebinding: el host publico del tunel va en ERP_MCP_ALLOWED_HOSTS;
- registro de cada llamada (hora, etiqueta del token, metodo, ruta, estado) en logs/mcp_remoto.log,
  sin cuerpos ni secretos.

Uso (venv aislado, ver COMANDOS_WINDOWS.md):
    .venv-mcp\\Scripts\\python.exe scripts\\mcp_remoto.py --generar-token laptop   # imprime token y hash
    set ERP_MCP_TOKEN_HASHES=laptop:<hash>
    set ERP_MCP_ALLOWED_HOSTS=erp-mcp.ejemplo.net
    .venv-mcp\\Scripts\\python.exe scripts\\mcp_remoto.py --servidor postgres --puerto 8765
El token se entrega UNA vez a quien lo usara; si se pierde, se genera otro y se retira el hash viejo.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import logging
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

LOG = RAIZ / "logs" / "mcp_remoto.log"
LOCALES = {"127.0.0.1", "localhost", "::1"}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def cargar_hashes(valor: str) -> dict[str, str]:
    """`etiqueta:hash,hash2` -> {hash: etiqueta}. Sin etiqueta se usa los 6 primeros del hash."""
    tabla: dict[str, str] = {}
    for parte in filter(None, (p.strip() for p in valor.split(","))):
        etiqueta, _, h = parte.rpartition(":")
        h = h.strip().lower()
        if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
            raise SystemExit(
                "ERP_MCP_TOKEN_HASHES: cada hash debe ser SHA-256 en hexadecimal (64 caracteres)."
            )
        tabla[h] = etiqueta or h[:6]
    return tabla


class AutenticacionBearer:
    """Middleware ASGI puro: 401 sin token valido; registra cada peticion."""

    def __init__(self, app, hashes: dict[str, str]):
        self.app = app
        self.hashes = hashes
        LOG.parent.mkdir(parents=True, exist_ok=True)
        self.log = logging.getLogger("erp_mcp_remoto")
        self.log.setLevel(logging.INFO)
        if not self.log.handlers:
            h = logging.FileHandler(LOG, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(message)s"))
            self.log.addHandler(h)

    def _etiqueta(self, scope) -> str | None:
        for nombre, valor in scope.get("headers", []):
            if nombre == b"authorization":
                esquema, _, token = valor.decode("latin-1").partition(" ")
                if esquema.lower() != "bearer" or not token:
                    return None
                recibido = _hash(token.strip())
                for h, etiqueta in self.hashes.items():
                    if hmac.compare_digest(h, recibido):
                        return etiqueta
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        etiqueta = self._etiqueta(scope)
        ahora = datetime.now().isoformat(timespec="seconds")
        if etiqueta is None:
            self.log.info("%s DENEGADO %s %s", ahora, scope["method"], scope["path"])
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [(b"content-type", b"text/plain"), (b"www-authenticate", b"Bearer")],
                }
            )
            await send({"type": "http.response.body", "body": b"no autorizado"})
            return
        estado = {"codigo": 0}

        async def _send(mensaje):
            if mensaje["type"] == "http.response.start":
                estado["codigo"] = mensaje["status"]
            await send(mensaje)

        try:
            await self.app(scope, receive, _send)
        finally:
            self.log.info(
                "%s %s %s %s -> %s",
                ahora,
                etiqueta,
                scope["method"],
                scope["path"],
                estado["codigo"],
            )


def construir_app(servidor: str, hashes: dict[str, str], hosts_permitidos: list[str]):
    from mcp.server.transport_security import TransportSecuritySettings

    if servidor == "postgres":
        from mcp_postgres_ro import server
    else:
        from mcp_dian_conciliacion import server
    seguridad = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", *hosts_permitidos],
        allowed_origins=[],
    )
    return AutenticacionBearer(server.streamable_http_app(transport_security=seguridad), hashes)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--servidor", choices=("postgres", "dian"), default="postgres")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument(
        "--generar-token", metavar="ETIQUETA", help="genera un token nuevo y muestra su hash"
    )
    ap.add_argument(
        "--permitir-no-local",
        action="store_true",
        help="NO recomendado: escuchar fuera de 127.0.0.1 (use un tunel en su lugar)",
    )
    a = ap.parse_args()

    if a.generar_token:
        token = secrets.token_urlsafe(32)
        print(f"TOKEN (entregar una vez, no se guarda): {token}")
        print(f"ERP_MCP_TOKEN_HASHES={a.generar_token}:{_hash(token)}")
        return 0

    hashes = cargar_hashes(os.environ.get("ERP_MCP_TOKEN_HASHES", ""))
    if not hashes:
        raise SystemExit(
            "Defina ERP_MCP_TOKEN_HASHES (use --generar-token). No se sirve sin autenticacion."
        )
    if a.host not in LOCALES and not a.permitir_no_local:
        raise SystemExit("Solo se escucha en 127.0.0.1; publique el puerto con un tunel privado.")
    hosts = [h.strip() for h in os.environ.get("ERP_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]

    import uvicorn

    uvicorn.run(
        construir_app(a.servidor, hashes, hosts), host=a.host, port=a.puerto, log_level="warning"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
