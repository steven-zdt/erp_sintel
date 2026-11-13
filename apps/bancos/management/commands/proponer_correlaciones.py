"""
Corre el motor de correlacion (extracto primero) y actualiza la bandeja de propuestas. Idempotente: repetirlo
no duplica propuestas. No crea pagos ni cambia saldos (Plan del Agente de Correlacion, Fase 3).

Uso: manage.py proponer_correlaciones [--desde AAAA-MM-DD] [--hasta AAAA-MM-DD]
"""

from datetime import date

from django.core.management.base import BaseCommand

from apps.bancos.services.correlacion_propuestas_service import CorrelacionPropuestasService


class Command(BaseCommand):
    help = "Genera o actualiza las propuestas de correlacion de pagos (no aplica nada)."

    def add_arguments(self, parser):
        parser.add_argument("--desde", type=date.fromisoformat)
        parser.add_argument("--hasta", type=date.fromisoformat)

    def handle(self, *args, **op):
        lote = CorrelacionPropuestasService.proponer(op["desde"], op["hasta"], origen="COMANDO")
        self.stdout.write(f"Lote {lote.uuid}: {lote.resumen}")
