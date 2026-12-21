"""
Datos privados que no se versionan (commit 76fbc1c, 2026-11-22): el RUT, el certificado de la
Camara de Comercio y los estados financieros presentados de la empresa. Siguen en el disco del
servidor y del equipo de desarrollo, donde estas pruebas corren completas; en una copia limpia del
repositorio (CI) la prueba que los necesita se salta y dice cual archivo falta, en vez de fallar
con FileNotFoundError o con cifras distintas.
"""

import json
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
EEFF_PRESENTADOS = RAIZ / "apps" / "contabilidad" / "data" / "eeff_presentados.json"


def _nombre(ruta: Path) -> str:
    try:
        return str(Path(ruta).resolve().relative_to(RAIZ))
    except ValueError:
        return str(ruta)


def falta(*rutas: Path) -> list[str]:
    return [_nombre(r) for r in rutas if not Path(r).exists()]


def requerir(*rutas: Path) -> None:
    """Salta la prueba en curso si falta alguno de los archivos privados."""
    faltantes = falta(*rutas)
    if faltantes:
        pytest.skip("Dato privado no versionado: " + ", ".join(faltantes))


def leer_json(ruta: Path):
    requerir(ruta)
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def si_falta(*rutas: Path):
    """Marca para saltar una prueba o un modulo completo si falta alguno de los archivos."""
    faltantes = falta(*rutas)
    return pytest.mark.skipif(
        bool(faltantes), reason="Dato privado no versionado: " + ", ".join(faltantes)
    )
