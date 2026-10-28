"""
Extractor de Clientes para Dashboard — Pull Model.
Usa ClienteSelector, no importa models.py directamente.
"""

import logging

from django.utils import timezone

from apps.dashboard.services.dtos import WidgetClientesDTO
from apps.dashboard.services.extractores._fallos import registrar_fallo

logger = logging.getLogger(__name__)


class ClientesExtractor:
    @staticmethod
    def extraer_metricas() -> WidgetClientesDTO:
        try:
            from apps.clientes.services.selectors import ClienteSelector

            qs = ClienteSelector.get_cliente_list()
            total_clientes = qs.count()
            clientes_activos = qs.filter(activo=True).count()
            personas_juridicas = qs.filter(tipo_persona="JURIDICA").count()
            retenedores = qs.filter(es_retenedor=True).count()

            # Primer dia del mes en hora local (no UTC): las ultimas horas del mes no pasan al siguiente.
            inicio_mes = timezone.localtime().replace(
                day=1, hour=0, minute=0, second=0, microsecond=0
            )
            nuevos_mes = qs.filter(created_at__gte=inicio_mes).count()

            return WidgetClientesDTO(
                total_clientes=total_clientes,
                clientes_activos=clientes_activos,
                nuevos_mes=nuevos_mes,
                personas_juridicas=personas_juridicas,
                retenedores=retenedores,
            )

        except Exception:
            # Hallazgo DASH-02 (mision UI/UX): un fallo real era indistinguible
            # de "0 clientes reales" en el KPI -- ahora queda en logs (ERROR
            # REAL -> ERROR EXPLICITO, nunca $0/0 silencioso).
            logger.exception("ClientesExtractor: fallo calculando metricas")
            registrar_fallo("clientes")
            return WidgetClientesDTO(0, 0, 0, 0, 0)
