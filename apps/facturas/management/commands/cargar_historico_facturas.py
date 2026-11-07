"""Carga historica de facturas de un ejercicio por lotes mensuales (PLAN_CARGA_HISTORICA_2025.md §4).

    manage.py cargar_historico_facturas RUTA --anio 2025 [--mes 3] [--ejecutar]
    manage.py cargar_historico_facturas --revertir <uuid-lote> [--ejecutar]

Sin `--ejecutar` es un ensayo (no escribe). Solo carga lo clasificado NUEVO; nunca modifica fechas ni
completa datos del XML. No genera Cartera, CxP ni asientos (Fase 0: corte de saldos iniciales).
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.facturas.services import carga_historica as ch


class Command(BaseCommand):
    help = "Carga historica de facturas por lotes mensuales (ensayo por defecto)."

    def add_arguments(self, parser):
        parser.add_argument("ruta", nargs="?")
        parser.add_argument("--anio", type=int, default=2025)
        parser.add_argument("--mes", type=int, help="Un solo mes (1-12); por defecto todos")
        parser.add_argument("--ejecutar", action="store_true", help="Escribe de verdad")
        parser.add_argument("--revertir", metavar="UUID_LOTE")

    def handle(self, *args, **o):
        if o["revertir"]:
            self.stdout.write(str(ch.revertir_lote(o["revertir"], ejecutar=o["ejecutar"])))
            return
        if not o["ruta"]:
            raise CommandError("Falta la ruta de los XML.")
        from apps.empresa.models import Empresa

        empresa = Empresa.get_solo()
        vistos, por_mes = {}, {}
        for nombre, contenido in ch.archivos(Path(o["ruta"])):
            fila = ch.clasificar(contenido, nombre, o["anio"], empresa.nit, vistos)
            if fila["resultado"] == "NUEVO":
                por_mes.setdefault(int(fila["fecha_emision"][5:7]), []).append(
                    (nombre, contenido, fila)
                )
        meses = [o["mes"]] if o["mes"] else sorted(por_mes)
        modo = "EJECUTAR" if o["ejecutar"] else "ENSAYO"
        for mes in meses:
            r = ch.cargar_lote(
                por_mes.get(mes, []), anio=o["anio"], mes=mes, ejecutar=o["ejecutar"]
            )
            self.stdout.write(
                f"[{modo}] {o['anio']}-{mes:02d}: {r['total']} documentos, creados {r['creados']}, "
                f"fallidos {r['fallidos']}, lote {r.get('batch')}"
            )
            for base, estado, msg in r["filas"]:
                if estado != "CREATED":
                    self.stdout.write(f"    {estado} {base}: {msg}")
