"""
Ejecuta codigo Python con Django ya configurado (reemplaza `manage.py shell` por stdin,
que en PowerShell agrega un BOM y rompe el script).

Uso:
    .venv\\Scripts\\python.exe scripts\\djrun.py archivo.py [args...]
    .venv\\Scripts\\python.exe scripts\\djrun.py -c "from apps.facturas.models import Factura; print(Factura.objects.count())"

Opciones (antes del archivo o de -c):
    --revertir            todo corre dentro de transaction.atomic() y se revierte al final:
                          sirve para probar sobre la BD dev sin dejar cambios.
    --settings=MODULO     DJANGO_SETTINGS_MODULE (por defecto config.settings.dev).

Dentro del script, `sys.argv` queda como [archivo, args...].
"""

import os
import runpy
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


class _Revertir(Exception):
    """Senal interna para deshacer la transaccion de --revertir."""


def _parsear(argv):
    revertir, settings, resto = False, None, list(argv)
    while resto and resto[0].startswith("--"):
        opcion = resto.pop(0)
        if opcion == "--revertir":
            revertir = True
        elif opcion.startswith("--settings="):
            settings = opcion.split("=", 1)[1]
        else:
            sys.exit(f"djrun: opcion desconocida {opcion}")
    if not resto:
        sys.exit(__doc__)
    # Las opciones de djrun despues del archivo (o del codigo de -c) llegarian al script
    # como argumentos y se ignorarian en silencio: con --revertir los cambios PERSISTIRIAN
    # (incidente 2026-11-18). Se rechazan en vez de correr.
    tardias = [a for a in resto[1:] if a == "--revertir" or a.startswith("--settings=")]
    if tardias:
        sys.exit(
            f"djrun: {', '.join(tardias)} va ANTES del archivo o de -c "
            f"(djrun.py {' '.join(tardias)} {resto[0]} ...). No se ejecuto nada."
        )
    return revertir, settings, resto


def main(argv=None) -> None:
    revertir, settings, resto = _parsear(sys.argv[1:] if argv is None else argv)
    sys.path.insert(0, str(RAIZ))
    os.environ["DJANGO_SETTINGS_MODULE"] = settings or os.environ.get(
        "DJANGO_SETTINGS_MODULE", "config.settings.dev"
    )

    import django

    django.setup()
    from django.db import transaction

    if resto[0] == "-c":
        if len(resto) < 2:
            sys.exit("djrun: falta el codigo despues de -c")
        sys.argv = ["-c", *resto[2:]]

        def ejecutar():
            exec(compile(resto[1], "<djrun -c>", "exec"), {"__name__": "__main__"})

    else:
        archivo = str(Path(resto[0]).resolve())
        sys.argv = [archivo, *resto[1:]]

        def ejecutar():
            runpy.run_path(archivo, run_name="__main__")

    if not revertir:
        ejecutar()
        return
    try:
        with transaction.atomic():
            ejecutar()
            raise _Revertir
    except _Revertir:
        print("djrun: transaccion revertida (BD sin cambios).", file=sys.stderr)


if __name__ == "__main__":
    main()
