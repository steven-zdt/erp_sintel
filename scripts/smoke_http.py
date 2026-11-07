"""
Corredor de smokes HTTP contra un runserver real (criterio de cierre de CLAUDE.md).

Uso:
    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\mail_inbox_config.py
    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\*.py      (varios)

Opciones: --port=8765 (por defecto) | --keep-server (no apagar el runserver al final).
          --base-url=URL: no levanta runserver; prueba un servidor ya corriendo (p. ej. el
          contenedor). Debe compartir la BD con este proceso: correrlo dentro del contenedor,
              docker compose exec -T web python scripts/smoke_http.py \
                  --base-url=http://127.0.0.1:8000 --proxy-https scripts/smokes/*.py
          --proxy-https: simula el proxy TLS que esperan los settings de prod
          (X-Forwarded-Proto: https, cookies Secure sobre http, Referer https).

Que hace:
1. Si no hay nada escuchando en el puerto, levanta `manage.py runserver --noreload`
   (settings dev) y espera a /health/. Si ya hay uno, lo reutiliza (y no lo apaga).
2. Crea usuarios temporales ADMIN, OPERADOR y VISOR con clave aleatoria (nunca se imprime).
   `ctx.operador` sirve para los flujos donde lo que crea un ADMIN queda aprobado solo.
3. Por cada archivo, ejecuta su funcion `run(ctx)` (ver SmokeContext).
4. Siempre, en `finally`: corre los cleanups registrados (orden inverso), borra los
   usuarios y apaga el runserver que levanto.
5. Falla (exit 1) si algun check fallo, si alguna respuesta fue 5xx o si el log del
   runserver tiene respuestas 500.

Un smoke es un modulo con:
    def run(ctx):
        r = ctx.api("get", "/api/v1/empresas/mail-inbox-config/", user=ctx.admin)
        ctx.check("lista 200", r.status_code == 200, r.text[:200])
        ctx.cleanup(lambda: Modelo.objects.filter(nombre__startswith="SMK").delete())
"""

from __future__ import annotations

import glob
import os
import runpy
import secrets
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

import django  # noqa: E402

django.setup()

import requests  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402


class _SesionTrasProxy(requests.Session):
    """Detras del proxy TLS simulado las cookies Secure deben viajar por http.

    (Una CookiePolicy no sirve: requests copia el jar a uno con la politica por defecto
    en cada peticion.)
    """

    def request(self, *args, **kwargs):
        respuesta = super().request(*args, **kwargs)
        for cookie in self.cookies:
            cookie.secure = False
        return respuesta


class SmokeContext:
    """Lo que recibe `run(ctx)`."""

    def __init__(
        self, base: str, admin, visor, clave: str, proxy_https: bool = False, operador=None
    ):
        self.base = base
        self.operador = operador
        self.proxy_https = proxy_https
        # Origen que ve Django (Referer de CSRF): https si hay proxy TLS simulado.
        self.origen = base.replace("http://", "https://", 1) if proxy_https else base
        self.errores_5xx: list[str] = []
        self.admin = admin
        self.visor = visor
        self._clave = clave
        self.fallos: list[str] = []
        self.total = 0
        self._cleanups = []
        self._tokens: dict[int, dict] = {}
        self._sesiones: dict[int, requests.Session] = {}

    # --- verificaciones ---
    def check(self, nombre: str, condicion, extra="") -> bool:
        self.total += 1
        ok = bool(condicion)
        print(("OK   " if ok else "FAIL ") + nombre + (f" -> {extra}" if extra and not ok else ""))
        if not ok:
            self.fallos.append(nombre)
        return ok

    def cleanup(self, funcion) -> None:
        """Registra una limpieza que corre al final aunque el smoke falle."""
        self._cleanups.append(funcion)

    # --- HTTP ---
    def url(self, ruta: str) -> str:
        return ruta if ruta.startswith("http") else f"{self.base}{ruta}"

    def _registrar_5xx(self, respuesta, *args, **kwargs):
        if respuesta.status_code >= 500:
            self.errores_5xx.append(
                f"{respuesta.request.method} {respuesta.url} -> {respuesta.status_code}"
            )

    def _kwargs(self, kwargs: dict) -> dict:
        """Hook de 5xx + cabecera del proxy TLS simulado."""
        headers = dict(kwargs.pop("headers", {}) or {})
        if self.proxy_https:
            headers["X-Forwarded-Proto"] = "https"
        # Los smokes prueban reglas de negocio con fechas sinteticas (2096...): sin filtro ni
        # validacion de periodo. Un smoke de ejercicios manda su propia cabecera/parametro.
        headers.setdefault("X-Ejercicio", "todos")
        kwargs["headers"] = headers
        kwargs["hooks"] = {"response": self._registrar_5xx}
        return kwargs

    def headers_jwt(self, user) -> dict:
        if user.pk not in self._tokens:
            r = requests.post(
                self.url("/api/v1/auth/token/"),
                json={"username": user.get_username(), "password": self._clave},
                timeout=30,
                **self._kwargs({}),
            )
            r.raise_for_status()
            self._tokens[user.pk] = {"Authorization": f"Bearer {r.json()['access']}"}
        return self._tokens[user.pk]

    def api(self, metodo: str, ruta: str, user=None, **kwargs) -> requests.Response:
        """Peticion con JWT (user=None -> anonima)."""
        headers = dict(kwargs.pop("headers", {}) or {})
        if user is not None:
            headers.update(self.headers_jwt(user))
        kwargs.setdefault("timeout", 60)
        return requests.request(
            metodo.upper(), self.url(ruta), **self._kwargs({**kwargs, "headers": headers})
        )

    def session(self, user) -> requests.Session:
        """Sesion de navegador (login por formulario) con CSRF listo en `csrf_headers`."""
        if user.pk not in self._sesiones:
            s = _SesionTrasProxy() if self.proxy_https else requests.Session()
            s.hooks["response"].append(self._registrar_5xx)
            s.headers["X-Ejercicio"] = "todos"
            if self.proxy_https:
                s.headers["X-Forwarded-Proto"] = "https"
            s.get(self.url("/login/"), timeout=30)
            s.post(
                self.url("/login/"),
                data={
                    "username": user.get_username(),
                    "password": self._clave,
                    "csrfmiddlewaretoken": s.cookies["csrftoken"],
                },
                headers={"Referer": f"{self.origen}/login/"},
                timeout=30,
            )
            # Periodo de trabajo: como en el navegador, se escoge el ejercicio 2026 tras el login.
            s.post(
                self.url("/ejercicio/seleccionar/"),
                data={
                    "ejercicio": "2026",
                    "next": "/",
                    "csrfmiddlewaretoken": s.cookies["csrftoken"],
                },
                headers={"Referer": f"{self.origen}/login/"},
                timeout=30,
                allow_redirects=False,
            )
            s.csrf_headers = {"X-CSRFToken": s.cookies["csrftoken"], "Referer": self.origen}
            self._sesiones[user.pk] = s
        return self._sesiones[user.pk]

    def _limpiar(self) -> None:
        for funcion in reversed(self._cleanups):
            try:
                funcion()
            except Exception:
                traceback.print_exc()
                self.fallos.append("cleanup")


def _escuchando(base: str, proxy_https: bool = False) -> bool:
    headers = {"X-Forwarded-Proto": "https"} if proxy_https else {}
    try:
        return requests.get(f"{base}/health/", headers=headers, timeout=2).status_code == 200
    except requests.RequestException:
        return False


def main(argv: list[str]) -> int:
    puerto, mantener, archivos = 8765, False, []
    base_url, proxy_https = None, False
    for arg in argv:
        if arg.startswith("--port="):
            puerto = int(arg.split("=", 1)[1])
        elif arg.startswith("--base-url="):
            base_url = arg.split("=", 1)[1].rstrip("/")
        elif arg == "--proxy-https":
            proxy_https = True
        elif arg == "--keep-server":
            mantener = True
        else:
            archivos.extend(sorted(glob.glob(arg)) or [arg])
    if not archivos:
        print(__doc__)
        return 2

    base = base_url or f"http://127.0.0.1:{puerto}"
    servidor, log = None, None
    if base_url and not _escuchando(base, proxy_https):
        print(f"{base}/health/ no responde 200")
        return 1
    if not base_url and not _escuchando(base):
        log = tempfile.NamedTemporaryFile("w+", suffix="-runserver.log", delete=False)
        servidor = subprocess.Popen(
            [sys.executable, "manage.py", "runserver", f"127.0.0.1:{puerto}", "--noreload"],
            cwd=RAIZ,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        for _ in range(120):
            if _escuchando(base):
                break
            if servidor.poll() is not None:
                print(f"El runserver termino al arrancar; ver {log.name}")
                return 1
            time.sleep(0.5)
        else:
            print(f"El runserver no respondio /health/ en 60 s; ver {log.name}")
            servidor.terminate()
            return 1

    User = get_user_model()
    sufijo = secrets.token_hex(4)
    clave = secrets.token_urlsafe(18)
    admin = User.objects.create_user(
        email=f"smk-{sufijo}-admin@sintel.local", password=clave, rol="ADMIN"
    )
    visor = User.objects.create_user(
        email=f"smk-{sufijo}-visor@sintel.local", password=clave, rol="VISOR"
    )
    operador = User.objects.create_user(
        email=f"smk-{sufijo}-operador@sintel.local", password=clave, rol="OPERADOR"
    )
    ctx = SmokeContext(base, admin, visor, clave, proxy_https, operador=operador)
    try:
        for archivo in archivos:
            print(f"\n== {archivo}")
            try:
                runpy.run_path(archivo)["run"](ctx)
            except Exception:
                traceback.print_exc()
                ctx.fallos.append(f"{archivo}: excepcion")
    finally:
        ctx._limpiar()
        User.objects.filter(email__startswith=f"smk-{sufijo}-").delete()
        if servidor is not None:
            if not mantener:
                servidor.terminate()
                servidor.wait(timeout=30)
            log.flush()
            errores_500 = [
                ln
                for ln in Path(log.name).read_text(errors="replace").splitlines()
                if '" 500 ' in ln
            ]
            ctx.check(
                "sin respuestas 500 en el log del runserver", not errores_500, errores_500[:3]
            )
            print(f"Log del runserver: {log.name}")
        ctx.check("sin respuestas 5xx", not ctx.errores_5xx, ctx.errores_5xx[:3])

    print(
        f"\n{ctx.total} checks, {len(ctx.fallos)} fallos"
        + (f": {ctx.fallos}" if ctx.fallos else "")
    )
    return 1 if ctx.fallos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
