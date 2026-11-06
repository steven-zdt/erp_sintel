"""
Medicion de rendimiento real contra un servidor en marcha -- Etapa 8c / seccion 12
del CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md ("medir, no asumir").

Uso (dentro del contenedor web, comparte la BD real del stack Docker):
    docker compose exec -T web python scripts/rendimiento_carga.py \
        --base-url=http://127.0.0.1:8000 --niveles=1,5,20,50,80 --duracion=8 \
        --salida=/tmp/rendimiento.json

Que hace:
1. Crea un usuario ADMIN temporal (clave aleatoria, nunca se imprime) via el ORM
   y obtiene su JWT contra /api/v1/auth/token/ (mismo patron que scripts/smoke_http.py).
2. Para cada nivel de concurrencia (--niveles), lanza N hilos que durante
   --duracion segundos disparan peticiones GET contra una mezcla fija de endpoints
   reales con filtros (dashboard, facturas, clientes, asientos contables,
   transacciones bancarias, productos de inventario, catalogo del Reporting Hub),
   registrando latencia y status code de cada peticion.
3. En paralelo a cada nivel, un hilo de muestreo cuenta conexiones activas de
   Postgres (`pg_stat_activity`) cada 0.3s y guarda el maximo observado.
4. Mide el cache del dashboard (frio vs caliente: `cache.delete("dashboard:metricas")`
   + 1a peticion vs 2a inmediata).
5. Mide `POST /api/v1/proveedores/import/preview/` (CSV) SOLO en los niveles 1 y 5
   (para no inflar el staging), con un CSV ligeramente distinto por peticion
   (evita que el dedupe por hash de `ProveedorImportBusinessService.preview_batch`
   reutilice el mismo batch y falsee el tiempo de parseo).
6. Calcula p50/p95/p99 y tasa de error 4xx/5xx por endpoint y por nivel.
7. Limpia: borra el usuario temporal y los `ProveedorImportBatch` que creo.

Fuera de alcance de esta corrida (requieren decision/alcance aparte, documentado en
el informe, no en este script):
- Mail Digester con lotes reales de 20 archivos -- tocaria un buzon de correo real
  de produccion (`MailInboxConfig` activo), requiere autorizacion explicita del
  usuario antes de ejecutarse.
- Memoria/CPU del contenedor y estado de Celery/colas -- se miden aparte, desde el
  host, con `docker stats` y `celery -A config inspect active/stats` (ver el
  informe final para los comandos exactos usados).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

import django  # noqa: E402

django.setup()

import requests  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.db import connection  # noqa: E402

CACHE_KEY_DASHBOARD = "dashboard:metricas"

ENDPOINTS_CARGA = [
    ("dashboard", "GET", "/api/v1/dashboard/", None),
    (
        "facturas_filtradas",
        "GET",
        "/api/v1/facturas/?estado=ACEPTADA&fecha_emision__gte=2026-01-01&fecha_emision__lte=2026-12-31",
        None,
    ),
    ("clientes_activos", "GET", "/api/v1/clientes/?activo=true", None),
    (
        "asientos_contables",
        "GET",
        "/api/v1/contabilidad/asientos-contables/?estado=APROBADO",
        None,
    ),
    ("transacciones_bancarias", "GET", "/api/v1/bancos/transacciones/", None),
    ("productos_inventario", "GET", "/api/v1/inventario/productos/", None),
    ("reporting_catalogo", "GET", "/api/v1/reporting/", None),
]

_HEADERS_PROVEEDOR = (
    "Tipo Persona",
    "Tipo Documento",
    "Numero Documento",
    "Razon Social",
    "Nombre Comercial",
    "Regimen Tributario",
    "Email Contacto",
    "Telefono Contacto",
    "Direccion",
    "Ciudad",
    "Departamento",
    "Plazo Pago Dias",
    "Banco",
    "Tipo Cuenta",
    "Numero Cuenta",
)


def _csv_proveedor_unico() -> bytes:
    sufijo = secrets.token_hex(6)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(_HEADERS_PROVEEDOR)
    w.writerow(
        [
            "JURIDICA",
            "NIT",
            f"9{sufijo[:8]}",
            f"RENDCARGA Proveedor {sufijo}",
            "",
            "ORDINARIO",
            "contacto@ejemplo.com",
            "3001234567",
            "Calle 10 # 20-30",
            "Bogota",
            "Bogota D.C.",
            "30",
            "",
            "",
            "",
        ]
    )
    return buf.getvalue().encode("utf-8")


class MuestreadorPostgres:
    """Hilo que cuenta conexiones activas de Postgres cada `intervalo` segundos."""

    def __init__(self, intervalo: float = 0.3):
        self.intervalo = intervalo
        self._detener = threading.Event()
        self.maximo = 0
        self.muestras: list[int] = []
        self._hilo = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._detener.is_set():
            try:
                with connection.cursor() as cur:
                    cur.execute(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    )
                    n = cur.fetchone()[0]
                self.muestras.append(n)
                self.maximo = max(self.maximo, n)
            except Exception:
                pass
            time.sleep(self.intervalo)

    def iniciar(self):
        self._hilo.start()

    def detener(self):
        self._detener.set()
        self._hilo.join(timeout=2)
        connection.close()


def crear_admins_temporales(cantidad: int):
    """Varios ADMIN temporales -- un solo usuario reutilizado en toda la corrida
    choca contra DEFAULT_THROTTLE_RATES (user: 1500/min, config/settings/base.py:214)
    antes de terminar los niveles altos, lo que falsea la tasa de error como si
    fuera un limite de capacidad del servidor. Repartir la carga entre varios
    usuarios (como clientes reales distintos) evita ese artefacto."""
    User = get_user_model()
    usuarios = []
    for _ in range(cantidad):
        clave = secrets.token_urlsafe(24)
        username = f"rend_admin_{secrets.token_hex(4)}"
        user = User.objects.create_user(
            username=username,
            email=f"{username}@rendimiento.local",
            password=clave,
            rol="ADMIN",
            is_staff=True,
        )
        usuarios.append((user, clave))
    return usuarios


def obtener_jwt(base: str, username: str, clave: str) -> str:
    r = requests.post(
        f"{base}/api/v1/auth/token/",
        json={"username": username, "password": clave},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access"]


def peticion(base: str, token: str, metodo: str, ruta: str, **kwargs) -> tuple[float, int]:
    headers = kwargs.pop("headers", {}) or {}
    headers["Authorization"] = f"Bearer {token}"
    t0 = time.perf_counter()
    try:
        r = requests.request(metodo, f"{base}{ruta}", headers=headers, timeout=30, **kwargs)
        return (time.perf_counter() - t0) * 1000, r.status_code
    except requests.RequestException:
        return (time.perf_counter() - t0) * 1000, -1


def percentil(valores: list[float], p: float) -> float:
    if not valores:
        return float("nan")
    s = sorted(valores)
    k = (len(s) - 1) * p
    f, c = int(k), min(int(k) + 1, len(s) - 1)
    if f == c:
        return s[f]
    return s[f] + (k - f) * (s[c] - s[f])


def resumen(latencias: list[float], estados: list[int]) -> dict:
    errores = sum(1 for e in estados if e >= 400 or e == -1)
    errores_429 = sum(1 for e in estados if e == 429)
    return {
        "n": len(latencias),
        "p50_ms": round(percentil(latencias, 0.50), 1) if latencias else None,
        "p95_ms": round(percentil(latencias, 0.95), 1) if latencias else None,
        "p99_ms": round(percentil(latencias, 0.99), 1) if latencias else None,
        "max_ms": round(max(latencias), 1) if latencias else None,
        "tasa_error": round(errores / len(estados), 4) if estados else None,
        "errores": errores,
        "errores_429_throttle": errores_429,
    }


def correr_nivel(base: str, tokens: list[str], concurrencia: int, duracion: float) -> dict:
    fin = time.monotonic() + duracion
    lock = threading.Lock()
    resultados: dict[str, list[tuple[float, int]]] = {nombre: [] for nombre, *_ in ENDPOINTS_CARGA}

    def trabajador(hilo_idx: int):
        token = tokens[hilo_idx % len(tokens)]
        i = 0
        while time.monotonic() < fin:
            nombre, metodo, ruta, _ = ENDPOINTS_CARGA[i % len(ENDPOINTS_CARGA)]
            i += 1
            lat, estado = peticion(base, token, metodo, ruta)
            with lock:
                resultados[nombre].append((lat, estado))

    muestreador = MuestreadorPostgres()
    muestreador.iniciar()
    hilos = [threading.Thread(target=trabajador, args=(idx,)) for idx in range(concurrencia)]
    t_inicio = time.monotonic()
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    duracion_real = time.monotonic() - t_inicio
    muestreador.detener()

    total_req = sum(len(v) for v in resultados.values())
    por_endpoint = {
        nombre: resumen([lat for lat, _ in v], [est for _, est in v])
        for nombre, v in resultados.items()
    }
    return {
        "concurrencia": concurrencia,
        "duracion_real_s": round(duracion_real, 2),
        "total_peticiones": total_req,
        "throughput_req_s": round(total_req / duracion_real, 1) if duracion_real else None,
        "pg_conexiones_max": muestreador.maximo,
        "pg_conexiones_muestras": len(muestreador.muestras),
        "por_endpoint": por_endpoint,
    }


def medir_cache_dashboard(base: str, token: str) -> dict:
    cache.delete(CACHE_KEY_DASHBOARD)
    frio, estado_frio = peticion(base, token, "GET", "/api/v1/dashboard/")
    caliente, estado_caliente = peticion(base, token, "GET", "/api/v1/dashboard/")
    return {
        "frio_ms": round(frio, 1),
        "frio_status": estado_frio,
        "caliente_ms": round(caliente, 1),
        "caliente_status": estado_caliente,
    }


def medir_import_preview(base: str, tokens: list[str], concurrencia: int) -> dict:
    lock = threading.Lock()
    latencias: list[float] = []
    estados: list[int] = []

    def trabajador(hilo_idx: int):
        contenido = _csv_proveedor_unico()
        files = {"file": ("rendcarga.csv", contenido, "text/csv")}
        headers = {"Authorization": f"Bearer {tokens[hilo_idx % len(tokens)]}"}
        t0 = time.perf_counter()
        try:
            r = requests.post(
                f"{base}/api/v1/proveedores/import/preview/",
                files=files,
                headers=headers,
                timeout=30,
            )
            lat, estado = (time.perf_counter() - t0) * 1000, r.status_code
        except requests.RequestException:
            lat, estado = (time.perf_counter() - t0) * 1000, -1
        with lock:
            latencias.append(lat)
            estados.append(estado)

    hilos = [threading.Thread(target=trabajador, args=(idx,)) for idx in range(concurrencia)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    return resumen(latencias, estados)


def limpiar(usuarios) -> int:
    from apps.proveedores.models import ProveedorImportBatch

    total_borrados = 0
    for user, _clave in usuarios:
        borrados, _ = ProveedorImportBatch.objects.filter(created_by__user=user).delete()
        total_borrados += borrados
        user.delete()
    return total_borrados


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--niveles", default="1,5,20,50,80")
    ap.add_argument("--duracion", type=float, default=8.0)
    ap.add_argument("--usuarios", type=int, default=10)
    ap.add_argument("--salida", default=None)
    args = ap.parse_args()

    niveles = [int(n) for n in args.niveles.split(",")]
    base = args.base_url.rstrip("/")

    print(f"Creando {args.usuarios} ADMIN temporales... base={base}")
    usuarios = crear_admins_temporales(args.usuarios)
    try:
        tokens = [obtener_jwt(base, user.username, clave) for user, clave in usuarios]

        print("\n-- Cache del dashboard (frio vs caliente) --")
        cache_info = medir_cache_dashboard(base, tokens[0])
        print(json.dumps(cache_info, indent=2, ensure_ascii=False))

        resultados_por_nivel = []
        for n in niveles:
            print(f"\n-- Nivel de concurrencia: {n} usuarios, {args.duracion}s --")
            r = correr_nivel(base, tokens, n, args.duracion)
            resultados_por_nivel.append(r)
            print(
                f"  total={r['total_peticiones']} throughput={r['throughput_req_s']} req/s "
                f"pg_max_conexiones={r['pg_conexiones_max']}"
            )
            for nombre, s in r["por_endpoint"].items():
                print(
                    f"    {nombre:28s} n={s['n']:5d} p50={s['p50_ms']:>7} p95={s['p95_ms']:>7} "
                    f"p99={s['p99_ms']:>7} err={s['tasa_error']} 429={s['errores_429_throttle']}"
                )

        print("\n-- Importacion por lotes (proveedores, CSV, import/preview) --")
        import_resultados = {}
        for n in (1, 5):
            r = medir_import_preview(base, tokens, n)
            import_resultados[n] = r
            print(f"  concurrencia={n}: {json.dumps(r, ensure_ascii=False)}")

        salida = {
            "base_url": base,
            "cache_dashboard": cache_info,
            "niveles": resultados_por_nivel,
            "import_preview_proveedores": import_resultados,
        }
        if args.salida:
            Path(args.salida).write_text(
                json.dumps(salida, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            print(f"\nJSON crudo escrito en {args.salida}")
    finally:
        borrados = limpiar(usuarios)
        print(
            f"\nLimpieza: {len(usuarios)} usuarios temporales borrados, "
            f"{borrados} ProveedorImportBatch borrados."
        )


if __name__ == "__main__":
    main()
