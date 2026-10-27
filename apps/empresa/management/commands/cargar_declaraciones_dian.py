"""Carga los PDF de formularios DIAN (hoy F-2593) de una carpeta: python manage.py cargar_declaraciones_dian <carpeta>.

Idempotente: el mismo PDF o el mismo numero de formulario no se duplica. Con --dry-run solo lee y muestra.
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.empresa.services.declaracion_service import DeclaracionDianService
from services.declaraciones_dian import DeclaracionError, leer_f2593


class Command(BaseCommand):
    help = "Carga los formularios 2593 (PDF) de una carpeta como declaraciones presentadas."

    def add_arguments(self, parser):
        parser.add_argument("carpeta")
        parser.add_argument("--dry-run", action="store_true", help="Solo lee y muestra, no guarda.")

    def handle(self, *args, **opts):
        carpeta = Path(opts["carpeta"])
        if not carpeta.is_dir():
            raise CommandError(f"No existe la carpeta {carpeta}")
        pdfs = sorted(carpeta.glob("*.pdf"))
        if not pdfs:
            raise CommandError("La carpeta no tiene PDF.")
        creadas = repetidas = fallidas = 0
        for pdf in pdfs:
            contenido = pdf.read_bytes()
            try:
                if opts["dry_run"]:
                    lectura = leer_f2593(contenido)
                    self.stdout.write(
                        f"{pdf.name}: F-2593 {lectura['anio']}-P{lectura['periodo']} "
                        f"ingresos {lectura['valores'].get('ingresos_brutos')} {lectura['advertencias'] or ''}"
                    )
                    continue
                declaracion, creada = DeclaracionDianService.registrar(contenido, pdf.name, None)
            except (DeclaracionError, Exception) as exc:  # noqa: BLE001 - se informa y se sigue con el resto
                fallidas += 1
                self.stderr.write(f"{pdf.name}: ERROR {exc}")
                continue
            creadas += creada
            repetidas += not creada
            self.stdout.write(
                f"{pdf.name}: {'cargada' if creada else 'ya estaba'} -> {declaracion}"
            )
        self.stdout.write(f"Creadas {creadas}, repetidas {repetidas}, con error {fallidas}.")
        if fallidas:
            raise CommandError("Hubo archivos con error.")
