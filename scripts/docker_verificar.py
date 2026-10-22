"""
Verifica el stack Docker de punta a punta (pendiente desde el paso Redis + Docker).

Uso (desde la raiz del proyecto, con un daemon Docker de contenedores Linux):
    python scripts/docker_verificar.py                 # produccion (docker-compose.yaml)
    python scripts/docker_verificar.py --dev           # + docker-compose.dev.yaml
    python scripts/docker_verificar.py --solo-estatico # sin daemon: compose config + hadolint
    python scripts/docker_verificar.py --bajar         # docker compose down al terminar

Pasos: compose config, hadolint (si esta instalado), build, up -d, migrate termina en 0,
web healthy y /health/ = 200, worker registra todas las tareas que Django conoce,
beat arranca sin errores. Sale con codigo 1 ante el primer fallo.
No usa python de Django: corre con cualquier Python 3.
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
ESPERA_HEALTHY_S = 180

# Imprime los nombres de las tareas registradas en la app Celery, uno por linea.
_TAREAS_DJANGO = (
    "from config.celery import app; app.loader.import_default_modules(); "
    "print('\\n'.join(sorted(t for t in app.tasks if not t.startswith('celery.'))))"
)


def _compose(dev):
    archivos = ["-f", "docker-compose.yaml"]
    if dev:
        archivos += ["-f", "docker-compose.dev.yaml"]
    return ["docker", "compose", *archivos]


def _correr(cmd, capturar=False):
    print("  $", " ".join(cmd))
    res = subprocess.run(cmd, cwd=RAIZ, text=True, capture_output=capturar, check=False)
    return res


def _fallar(msg, res=None):
    print(f"FAIL {msg}")
    if res is not None and res.stdout is not None:
        print((res.stdout or "")[-3000:], (res.stderr or "")[-3000:], sep="\n")
    sys.exit(1)


def _ok(msg):
    print(f"OK   {msg}")


def estatico(dev):
    res = _correr([*_compose(dev), "config", "-q"], capturar=True)
    if res.returncode:
        _fallar("docker compose config", res)
    _ok("compose config")
    hadolint = shutil.which("hadolint")
    if hadolint:
        res = _correr([hadolint, "Dockerfile"], capturar=True)
        if res.returncode:
            _fallar("hadolint Dockerfile", res)
        _ok("hadolint")
    else:
        print("SKIP hadolint no esta en PATH")


def _estado_servicios(compose):
    res = _correr([*compose, "ps", "-a", "--format", "json"], capturar=True)
    if res.returncode:
        _fallar("docker compose ps", res)
    salida = res.stdout.strip()
    # Compose v2+ emite un objeto JSON por linea.
    filas = [json.loads(linea) for linea in salida.splitlines() if linea.strip()]
    return {f["Service"]: f for f in filas}


def _esperar(compose, servicio, condicion):
    limite = time.monotonic() + ESPERA_HEALTHY_S
    while time.monotonic() < limite:
        fila = _estado_servicios(compose).get(servicio)
        if fila and condicion(fila):
            return fila
        time.sleep(3)
    _fallar(f"{servicio} no llego al estado esperado en {ESPERA_HEALTHY_S}s: {fila}")


def _puerto_web(compose):
    res = _correr([*compose, "port", "web", "8000"], capturar=True)
    if res.returncode or not res.stdout.strip():
        _fallar("docker compose port web 8000", res)
    return res.stdout.strip().rsplit(":", 1)[1]


def dinamico(dev, bajar):
    compose = _compose(dev)
    try:
        if _correr([*compose, "build"]).returncode:
            _fallar("docker compose build")
        _ok("build")
        if _correr([*compose, "up", "-d"]).returncode:
            _fallar("docker compose up -d")
        _ok("up -d")

        fila = _esperar(compose, "migrate", lambda f: f.get("State") == "exited")
        if fila.get("ExitCode") != 0:
            _correr([*compose, "logs", "--tail", "80", "migrate"])
            _fallar(f"migrate salio con codigo {fila.get('ExitCode')}")
        _ok("migrate")

        _esperar(compose, "web", lambda f: f.get("Health") == "healthy")
        _ok("web healthy")

        url = f"http://127.0.0.1:{_puerto_web(compose)}/health/"
        # Host + X-Forwarded-Proto: settings.prod redirige a https sin proxy TLS.
        req = urllib.request.Request(
            url, headers={"Host": "localhost", "X-Forwarded-Proto": "https"}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status != 200:
                _fallar(f"{url} respondio {resp.status}")
        _ok(f"{url} = 200 desde el host")

        res = _correr(
            [
                *compose,
                "exec",
                "-T",
                "web",
                "python",
                "-c",
                f"import django, os; os.environ.setdefault('DJANGO_SETTINGS_MODULE', "
                f"'config.settings.prod'); django.setup(); {_TAREAS_DJANGO}",
            ],
            capturar=True,
        )
        if res.returncode:
            _fallar("listar tareas desde web", res)
        esperadas = {t for t in res.stdout.split() if "." in t}

        registradas = set()
        for _ in range(20):  # el worker tarda en unirse al broker
            res = _correr(
                [
                    *compose,
                    "exec",
                    "-T",
                    "worker",
                    "celery",
                    "-A",
                    "config",
                    "inspect",
                    "registered",
                    "--json",
                ],
                capturar=True,
            )
            if res.returncode == 0:
                datos = json.loads(res.stdout.strip().splitlines()[-1])
                registradas = {t.split()[0] for tareas in datos.values() for t in tareas}
                break
            time.sleep(3)
        faltan = esperadas - registradas
        if not esperadas or faltan:
            _fallar(f"worker: esperadas {len(esperadas)}, faltan {sorted(faltan)}")
        _ok(f"worker registra las {len(esperadas)} tareas")

        fila = _estado_servicios(compose).get("beat", {})
        logs = _correr([*compose, "logs", "--tail", "50", "beat"], capturar=True).stdout
        if fila.get("State") != "running" or "ERROR" in logs or "Traceback" in logs:
            print(logs)
            _fallar(f"beat: estado {fila.get('State')}")
        _ok("beat corriendo sin errores")
        print("\nStack verificado: 0 fallos.")
    finally:
        if bajar:
            _correr([*compose, "down"])


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--dev", action="store_true", help="incluir docker-compose.dev.yaml")
    parser.add_argument("--solo-estatico", action="store_true", help="sin daemon")
    parser.add_argument("--bajar", action="store_true", help="docker compose down al final")
    args = parser.parse_args()

    if not shutil.which("docker"):
        _fallar("no se encontro el CLI 'docker' en PATH")
    estatico(args.dev)
    if args.solo_estatico:
        return
    if (
        _correr(["docker", "info", "--format", "{{.OSType}}"], capturar=True).stdout.strip()
        != "linux"
    ):
        _fallar("no hay daemon Docker de contenedores Linux (docker info)")
    dinamico(args.dev, args.bajar)


if __name__ == "__main__":
    main()
