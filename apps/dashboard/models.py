import uuid as uuid_module
from decimal import Decimal

from django.db import models

from apps.core.models import BaseModel


class SnapshotMetricaDiaria(BaseModel):
    """
    Snapshot diario de metricas consolidadas.
    Generado por Celery Beat cada noche para historico/analytics.

    ERP single-tenant: sin FK a Empresa (en el CRM habia un snapshot por
    empresa y por dia); aqui uno por dia -- regenerar el mismo dia lo
    reemplaza (ver tasks.crear_snapshot_metricas_diarias).
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)

    fecha = models.DateField(unique=True)

    # Facturas
    total_facturas = models.IntegerField(default=0)
    facturas_pendientes = models.IntegerField(default=0)
    facturas_vencidas = models.IntegerField(default=0)
    ingresos_mes = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal("0.00"))

    # Inventario
    total_productos = models.IntegerField(default=0)
    productos_bajo_stock = models.IntegerField(default=0)
    valor_inventario = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal("0.00"))

    # Provedores
    total_provedores = models.IntegerField(default=0)
    total_gastos = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal("0.00"))

    cartera_pendiente = models.DecimalField(
        max_digits=15, decimal_places=2, default=Decimal("0.00")
    )

    # Empleados
    total_empleados = models.IntegerField(default=0)
    empleados_activos = models.IntegerField(default=0)
    nominas_pendientes = models.IntegerField(default=0)

    # Metadata
    generado_por = models.CharField(
        max_length=50, default="celery-beat", help_text="Origen del snapshot"
    )

    class Meta(BaseModel.Meta):
        db_table = "dashboard_snapshot_metrica_diaria"
        ordering = ["-fecha"]
        verbose_name = "Snapshot de Métrica Diaria"
        verbose_name_plural = "Snapshots de Métricas Diarias"

    def __str__(self):
        return f"Snapshot {self.fecha}"
