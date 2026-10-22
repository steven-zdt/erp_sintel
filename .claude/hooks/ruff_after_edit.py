"""
Hook PostToolUse (Write|Edit): ruff check --fix + ruff format sobre el .py recien editado.

- Solo archivos .py dentro del proyecto (no toca el scratchpad ni el CRM origen).
- --unfixable F401,F841: no borra imports/variables "sin uso" a mitad de una
  secuencia de ediciones (el import llega en un Edit y su uso en el siguiente).
- Si quedan errores de lint, se devuelven a Claude como contexto adicional.
- Nunca bloquea: cualquier fallo del hook sale con codigo 0.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    try:
        datos = json.load(sys.stdin)
    except ValueError:
        return 0
    entrada = datos.get("tool_input") or {}
    respuesta = datos.get("tool_response") or {}
    ruta = entrada.get("file_path") or respuesta.get("filePath")
    if not ruta or not ruta.endswith(".py"):
        return 0

    proyecto = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
    archivo = Path(ruta).resolve()
    if not archivo.is_file() or proyecto.resolve() not in archivo.parents:
        return 0

    ruff = proyecto / ".venv" / "Scripts" / "ruff.exe"
    if not ruff.exists():
        ruff = proyecto / ".venv" / "bin" / "ruff"
    if not ruff.exists():
        return 0

    def correr(*args):
        return subprocess.run(
            [str(ruff), *args, str(archivo)],
            cwd=proyecto,
            capture_output=True,
            text=True,
            timeout=30,
        )

    correr("check", "--fix", "--unfixable", "F401,F841", "--quiet")
    correr("format", "--quiet")
    pendientes = correr("check", "--quiet", "--output-format", "concise")
    if pendientes.returncode != 0 and pendientes.stdout.strip():
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "additionalContext": "ruff check (tras formatear) reporta:\n"
                        + pendientes.stdout.strip()[:2000],
                    }
                }
            )
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
