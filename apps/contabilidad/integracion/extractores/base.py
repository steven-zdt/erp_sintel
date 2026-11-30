import functools
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db import transaction

from apps.contabilidad.models import ErrorIntegracion
from apps.core.corte_saldos import fecha_corte_saldos_iniciales

from ..contabilizador import Contabilizador
from ..dtos import TransaccionEconomica
from ..excepciones import AsientoYaExisteError


def _motivo(exc: Exception) -> str:
    """El error en texto legible (una ValidationError de Django trae sus mensajes en lista)."""
    mensajes = getattr(exc, "messages", None)
    texto = "; ".join(str(m) for m in mensajes) if mensajes else str(exc)
    return (texto or type(exc).__name__)[:500]


@dataclass
class CuentaAsignada:
    """Cuenta contable ya definida en el documento de origen (antes de contabilizar)."""

    concepto: str  # 'cuenta_gasto', 'cuenta_pasivo_proveedor', 'cuenta_ingreso', etc.
    uuid: str  # UUID original del campo en el modelo
    codigo_puc: str  # Código PUC resuelto (ej: '513505')
    nombre: str  # Nombre de la cuenta (ej: 'Gastos de personal')
    monto: Decimal  # Monto que se espera registrar en esta cuenta


@dataclass
class MovimientoResumen:
    """Resumen de un movimiento del asiento ya generado."""

    cuenta_codigo: str
    cuenta_nombre: str
    debe: Decimal
    haber: Decimal


@dataclass
class ParaRevision:
    """Documento que el extractor no contabiliza solo: queda para revision manual."""

    documento: str
    fecha: date
    motivo: str


@dataclass
class DocumentoEnriquecido:
    """DTO que representa un documento en cualquier estado del ciclo contable."""

    # Identificación
    app_label: str  # 'facturas', 'gastos', 'empleados', 'inventario'
    app_display: str  # 'Ventas', 'Compras', 'Nómina', 'Inventario'
    modelo: str  # 'Factura', 'DocumentoSoporte', etc.
    documento_id: int  # PK interna
    numero: str  # Número legible del documento
    fecha: date

    # Tipo de comprobante (normativa colombiana)
    tipo_comprobante: str  # 'CI', 'CE', 'CN', 'CD', 'NC'
    tipo_comprobante_display: str  # 'Comprobante de Ingreso', etc.

    # Tercero (snapshot sin FK — Código de Comercio Art. 59)
    tercero_nit: str
    tercero_nombre: str

    # Valores financieros
    subtotal: Decimal
    impuestos: Decimal
    total: Decimal

    # Cuentas ya asignadas en el documento origen (antes de contabilizar)
    cuentas_asignadas: list[CuentaAsignada] = field(default_factory=list)

    # Estado contable
    estado_contable: str = (
        "PENDIENTE"  # 'PENDIENTE' | 'CONTABILIZADO' | 'REVERTIDO' | 'ANTERIOR_AL_CORTE'
    )
    asiento_uuid: str | None = None
    asiento_numero: str | None = None

    # Solo si ya contabilizado
    movimientos: list[MovimientoResumen] = field(default_factory=list)
    cuadra: bool = False

    def to_dict(self) -> dict:
        return {
            "app_label": self.app_label,
            "app_display": self.app_display,
            "modelo": self.modelo,
            "documento_id": self.documento_id,
            "numero": self.numero,
            "fecha": str(self.fecha),
            "tipo_comprobante": self.tipo_comprobante,
            "tipo_comprobante_display": self.tipo_comprobante_display,
            "tercero_nit": self.tercero_nit,
            "tercero_nombre": self.tercero_nombre,
            "subtotal": str(self.subtotal),
            "impuestos": str(self.impuestos),
            "total": str(self.total),
            "cuentas_asignadas": [
                {
                    "concepto": c.concepto,
                    "uuid": c.uuid,
                    "codigo_puc": c.codigo_puc,
                    "nombre": c.nombre,
                    "monto": str(c.monto),
                }
                for c in self.cuentas_asignadas
            ],
            "estado_contable": self.estado_contable,
            "asiento_uuid": self.asiento_uuid,
            "asiento_numero": self.asiento_numero,
            "movimientos": [
                {
                    "cuenta_codigo": m.cuenta_codigo,
                    "cuenta_nombre": m.cuenta_nombre,
                    "debe": str(m.debe),
                    "haber": str(m.haber),
                }
                for m in self.movimientos
            ],
            "cuadra": self.cuadra,
        }


class AbstractExtractor(ABC):
    """
    Abstract base class for all accounting extractors.

    Extractors implement the 'Pull Model' by reading data from source apps
    (facturas, gastos, etc.) and converting them into TransaccionEconomica DTOs.
    """

    def __init_subclass__(cls, **kwargs):
        """Corte de saldos iniciales para TODO extractor (actual o futuro).

        Envuelve el `extraer_pendientes` que defina cada subclase para que solo devuelva documentos
        con fecha posterior al corte: lo anterior o igual ya esta resumido en el asiento de apertura y
        contabilizarlo lo contaria dos veces. Un DTO sin fecha se conserva (el Contabilizador lo rechaza
        y queda para revision manual: no se asume ni se descarta en silencio).
        """
        super().__init_subclass__(**kwargs)
        original = cls.__dict__.get("extraer_pendientes")
        if original is None or getattr(original, "_con_corte", False):
            return

        @functools.wraps(original)
        def con_corte(self, *args, **kw):
            corte = fecha_corte_saldos_iniciales()
            return [d for d in original(self, *args, **kw) if d.fecha is None or d.fecha > corte]

        con_corte._con_corte = True
        cls.extraer_pendientes = con_corte

    # Al generar de nuevo un asiento, la fecha que ya tenia: la usan los extractores que, con el periodo del
    # documento cerrado, fechan el asiento en un dia distinto al del documento.
    fecha_previa: date | None = None

    def __init__(self):
        self.contabilizador = Contabilizador()

    @abstractmethod
    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        """
        Identify and extract transactions that have not been journalized yet.

        Returns:
            List of TransaccionEconomica DTOs ready for processing.
        """
        pass

    @abstractmethod
    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        """
        Retorna todos los documentos del período (pendientes + contabilizados)
        con sus cuentas PUC resueltas y estado contable.
        Según normativa colombiana: base para el Libro Diario.
        """
        raise NotImplementedError

    def revision_manual(self) -> list[ParaRevision]:
        """Documentos sin asiento que `extraer_pendientes` deja fuera. No bloquean el cierre (decision del
        usuario 2026-11-29): el informe del periodo los avisa."""
        return []

    def extraer_pendientes_contabilizables(self) -> list[TransaccionEconomica]:
        """Pendientes con fecha posterior al corte de saldos iniciales.

        Lo anterior o igual al corte ya esta resumido en el asiento de apertura: contabilizarlo
        lo contaria dos veces. Aplica a TODOS los extractores (Fase 0 de ejercicios anuales).
        """
        corte = fecha_corte_saldos_iniciales()
        return [dto for dto in self.extraer_pendientes() if dto.fecha > corte]

    def simular_pendientes(self) -> dict:
        """Dry-run real: contabiliza los pendientes dentro de una transaccion que se revierte.

        Resuelve periodo, reglas y cuadre como el flujo real, sin persistir nada.
        """
        resultados = {"contabilizables": 0, "errores": [], "total": 0}
        pendientes = self.extraer_pendientes_contabilizables()
        resultados["total"] = len(pendientes)
        with transaction.atomic():
            for dto in pendientes:
                try:
                    with transaction.atomic():
                        self.contabilizador.contabilizar(dto)
                    resultados["contabilizables"] += 1
                except AsientoYaExisteError:
                    continue
                except Exception as e:
                    resultados["errores"].append(
                        {
                            "documento": dto.documento_origen.numero,
                            "error": str(e),
                            "ref": f"{dto.documento_origen.app_label}.{dto.documento_origen.modelo}[{dto.documento_origen.id}]",
                        }
                    )
            transaction.set_rollback(True)
        return resultados

    def contabilizar_pendientes(self) -> dict:
        """
        Process all pending transactions and materialize them as journal entries.

        Returns:
            Dictionary with execution summary (count, errors, etc.)
        """
        resultados = {"contabilizados": 0, "errores": [], "omitidos": 0, "total": 0}

        pendientes = self.extraer_pendientes_contabilizables()
        resultados["total"] = len(pendientes)
        fallidos = {}

        for dto in pendientes:
            try:
                self.contabilizador.contabilizar(dto)
                resultados["contabilizados"] += 1
            except AsientoYaExisteError:
                resultados["omitidos"] += 1
            except Exception as e:
                origen = dto.documento_origen
                fallidos[(origen.app_label, origen.modelo, origen.id)] = (origen.numero, _motivo(e))
                resultados["errores"].append(
                    {
                        "documento": dto.documento_origen.numero,
                        "error": str(e),
                        "ref": f"{dto.documento_origen.app_label}.{dto.documento_origen.modelo}[{dto.documento_origen.id}]",
                    }
                )

        self._guardar_motivos(fallidos)
        return resultados

    def _guardar_motivos(self, fallidos: dict) -> None:
        """Deja en la base por que fallo cada documento en esta corrida; lo que ya no falla se borra."""
        nombre = type(self).__name__
        vigentes = []
        for (app, modelo, pk), (numero, motivo) in fallidos.items():
            fila, _ = ErrorIntegracion.objects.update_or_create(
                extractor=nombre,
                documento_origen_app=app,
                documento_origen_modelo=modelo,
                documento_origen_id=pk,
                defaults={"numero": str(numero or "")[:120], "motivo": motivo},
            )
            vigentes.append(fila.pk)
        ErrorIntegracion.objects.filter(extractor=nombre).exclude(pk__in=vigentes).delete()
