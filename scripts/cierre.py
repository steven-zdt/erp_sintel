"""
Criterio de cierre de un paso (CLAUDE.md) en un solo comando, con resumen compacto.

Uso:
    .venv\\Scripts\\python.exe scripts\\cierre.py              # todo (suite completa)
    .venv\\Scripts\\python.exe scripts\\cierre.py apps\\facturas tests\\test_x.py   # pytest acotado

Corre, en orden: ruff check, manage.py check, auditoria de arquitectura (scripts/architecture_audit.py), makemigrations --check,
spectacular --validate (falla si hay warnings) y pytest. Imprime una linea por
verificacion y, si algo falla, las ultimas lineas de su salida. Exit 1 si algo falla.
Los smokes HTTP van aparte: scripts/smoke_http.py scripts/smokes/<app>.py
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PY = sys.executable
RUFF = str(RAIZ / ".venv" / ("Scripts/ruff.exe" if sys.platform == "win32" else "bin/ruff"))


def _correr(cmd: list[str], timeout: int) -> tuple[int, str, float]:
    t0 = time.time()
    p = subprocess.run(
        cmd, cwd=RAIZ, capture_output=True, text=True, errors="replace", timeout=timeout
    )
    return p.returncode, (p.stdout or "") + (p.stderr or ""), time.time() - t0


def _sin_info(texto: str) -> str:
    return "\n".join(ln for ln in texto.splitlines() if "[INFO]" not in ln)


def main(rutas_pytest: list[str]) -> int:
    pasos = [
        ("ruff check", [RUFF, "check", "."], 120, None),
        ("manage.py check", [PY, "manage.py", "check"], 120, None),
        ("architecture audit", [PY, str(RAIZ / "scripts" / "architecture_audit.py")], 120, None),
        (
            "makemigrations --check",
            [PY, "manage.py", "makemigrations", "--check", "--dry-run"],
            120,
            None,
        ),
        (
            "spectacular --validate",
            [
                PY,
                "manage.py",
                "spectacular",
                "--validate",
                "--file",
                "NUL" if sys.platform == "win32" else "/dev/null",
            ],
            300,
            lambda salida: "Warning" not in salida and "Error:" not in salida,
        ),
        (
            "pytest " + (" ".join(rutas_pytest) if rutas_pytest else "(suite completa)"),
            [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-W", "ignore", *rutas_pytest],
            1800,
            None,
        ),
    ]
    fallos = 0
    for nombre, cmd, timeout, extra_ok in pasos:
        try:
            rc, salida, seg = _correr(cmd, timeout)
        except subprocess.TimeoutExpired:
            print(f"FAIL  {nombre}: timeout ({timeout} s)")
            fallos += 1
            continue
        salida = _sin_info(salida)
        ok = rc == 0 and (extra_ok is None or extra_ok(salida))
        resumen = ""
        if nombre.startswith("pytest"):
            m = re.findall(r"^.*\b(?:passed|failed|error)\b.*$", salida, re.MULTILINE)
            resumen = m[-1].strip() if m else ""
        print(
            f"{'OK  ' if ok else 'FAIL'}  {nombre} ({seg:.0f} s){'  ' + resumen if resumen else ''}"
        )
        if not ok:
            fallos += 1
            cola = [ln for ln in salida.splitlines() if ln.strip()][-25:]
            print("      " + "\n      ".join(cola))
    print(f"\n{'CIERRE OK' if not fallos else f'{fallos} verificacion(es) fallaron'}")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
