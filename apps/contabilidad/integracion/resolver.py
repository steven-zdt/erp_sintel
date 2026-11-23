"""
Account code resolver for journal entry lines.

Maps economic concepts (INGRESO_PRINCIPAL, AUXILIO_TRANSPORTE, etc.) to
actual PUC account codes based on ConfiguracionContable rules.

This replaces the hardcoded MAPEO_CUENTAS dictionary with a database-driven lookup.
"""

import re
from datetime import date
from decimal import Decimal

from django.db import models

from ..models import CuentaContable, ReglaContable, TarifaImpuesto
from .excepciones import ReglaContableNoDefinidaError, TarifaNoVigenteError

# Matches RFC 4122 UUID format (version-agnostic)
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


class ResolverCuentas:
    """
    Resolves PUC account codes for transaction lines.

    Stateless resolver that queries ConfiguracionContable models.
    Handles account hints (overrides) for advanced scenarios.
    """

    def __init__(self):
        self._cache_reglas: dict = {}
        self._cache_tarifas: dict = {}

    def resolver_cuenta(
        self,
        concepto: str,
        tipo_transaccion: str,
        cuenta_hint: str | None = None,
        lado: str = "DEBE",
    ) -> str:
        """
        Resolve PUC account code for a transaction line.

        Lookup order:
        1. cuenta_hint if provided (explicit override)
        2. PlantillaContable associated with active ReglaContable (matching tipo_transaccion + concepto)
        3. ReglaContable matching (tipo_transaccion + concepto)
        4. Raise ReglaContableNoDefinidaError

        Args:
            concepto: Economic concept (INGRESO_PRINCIPAL, AUXILIO_TRANSPORTE, etc.)
            tipo_transaccion: Transaction type (VENTA_FACTURA, COMPRA_GASTO, etc.)
            cuenta_hint: Optional explicit account override
            lado: Side of the transaction ('DEBE' or 'HABER')

        Returns:
            PUC account code (e.g., '130505', '413501')

        Raises:
            ReglaContableNoDefinidaError: If no rule found
        """
        if cuenta_hint:
            hint_str = str(cuenta_hint)
            if _UUID_RE.match(hint_str):
                # cuenta_hint es UUID de CuentaContable — resolver a codigo PUC
                row = (
                    CuentaContable.objects.filter(
                        uuid=hint_str,
                    )
                    .values("codigo")
                    .first()
                )
                if row:
                    return row["codigo"]
                # UUID valido pero no encontrado en este tenant — caer a ReglaContable
            else:
                # Codigo PUC directo (ej: '130505') — usar sin lookup adicional
                return hint_str

        lado_norm = "DEBE" if lado.upper() == "DEBE" else "HABER"
        key = (tipo_transaccion, concepto, lado_norm)
        if key in self._cache_reglas:
            return self._cache_reglas[key]

        # Motor de Plantillas (Fase 3): si existe una PlantillaContable activa para el tipo
        # motor, la CUENTA de cada linea la define la plantilla (no la ReglaContable). Asi
        # "cada asiento usa su plantilla" para resolver cuentas, sin cambiar la estructura
        # del asiento ni las columnas estructuradas. Si la plantilla no cubre el concepto,
        # se cae a la ReglaContable (comportamiento previo intacto).
        cuenta_plantilla = self._cuenta_desde_motor_plantilla(tipo_transaccion, concepto, lado_norm)
        if cuenta_plantilla:
            self._cache_reglas[key] = cuenta_plantilla
            return cuenta_plantilla

        regla = ReglaContable.objects.filter(
            tipo_transaccion=tipo_transaccion,
            concepto=concepto,
            activo=True,
        ).first()

        if not regla:
            raise ReglaContableNoDefinidaError(
                f"Regla contable no definida para {tipo_transaccion} + {concepto}"
            )

        from ..models import PlantillaContable

        plantilla = PlantillaContable.objects.filter(regla=regla, activo=True).first()

        if plantilla:
            if lado_norm == "DEBE":
                res = plantilla.cuenta_debe_codigo
            else:
                res = plantilla.cuenta_credito_codigo
        else:
            res = regla.cuenta_codigo

        self._cache_reglas[key] = res
        return res

    # Conceptos tributarios cuyo origen_valor en la plantilla coincide con el concepto.
    _CONCEPTOS_TRIBUTARIOS = frozenset(
        {"IVA_GENERADO", "IVA_DESCONTABLE", "RETEFUENTE", "RETEICA", "RETEIVA"}
    )

    # Unicos conceptos de base/total que define la plantilla de la factura. Los demas (la categoria de un
    # gasto, la del item de inventario...) tienen su propia ReglaContable y la plantilla no los pisa.
    _CONCEPTOS_DE_PLANTILLA = frozenset(
        {"INGRESO_PRINCIPAL", "GASTO_GENERAL", "CXC_CLIENTES", "PASIVO_COMPRA_GASTO"}
    )

    def _cuenta_desde_motor_plantilla(
        self, tipo_transaccion: str, concepto: str, lado_norm: str
    ) -> str | None:
        """Cuenta de la PlantillaContable activa (Motor Fase 3) para este concepto, o None.

        - Conceptos tributarios: se busca la linea con ese origen_valor y el mismo lado.
        - Base / total (resto): base y total van en lados opuestos, asi que por el lado se
          identifica una sola linea SALDO_BASE o TOTAL_DOCUMENTO; si hay ambiguedad, None
          (cae a la ReglaContable).
        """
        # Una nota credito lleva los lados invertidos respecto a su factura: el lado identificaria la
        # linea contraria (base <-> total) y cruzaria las cuentas. Sus cuentas salen de la ReglaContable.
        if tipo_transaccion.endswith("_NOTA_CREDITO"):
            return None
        if concepto not in self._CONCEPTOS_TRIBUTARIOS | self._CONCEPTOS_DE_PLANTILLA:
            return None

        from ..models import LineaPlantilla

        tipo_motor = tipo_transaccion.split("_", 1)[0]  # VENTA_FACTURA->VENTA, COMPRA_GASTO->COMPRA
        lineas = LineaPlantilla.objects.filter(
            plantilla__tipo_transaccion=tipo_motor,
            plantilla__activo=True,
            naturaleza=lado_norm,
        ).select_related("cuenta_contable")

        if concepto in self._CONCEPTOS_TRIBUTARIOS:
            linea = lineas.filter(origen_valor=concepto).first()
        else:
            candidatos = list(lineas.filter(origen_valor__in=("SALDO_BASE", "TOTAL_DOCUMENTO")))
            linea = candidatos[0] if len(candidatos) == 1 else None

        if linea and linea.cuenta_contable and linea.cuenta_contable.codigo:
            return linea.cuenta_contable.codigo
        return None

    def resolver_tarifa(
        self,
        tipo_impuesto: str,
        fecha: date,
    ) -> Decimal:
        """
        Resolve tax rate for a specific date.

        Lookup TarifaImpuesto with:
        - fecha_inicio <= transaction_date
        - fecha_fin >= transaction_date (or NULL for open-ended)
        - vigente=True

        Args:
            tipo_impuesto: Tax type (IVA, RETEFUENTE, SALUD_EMPLEADO, etc.)
            fecha: Transaction date

        Returns:
            Tax rate as Decimal (e.g., Decimal('0.19') for 19% IVA)

        Raises:
            TarifaNoVigenteError: If no rate found for date
        """
        key = (tipo_impuesto, fecha)
        if key in self._cache_tarifas:
            return self._cache_tarifas[key]

        tarifa = (
            TarifaImpuesto.objects.filter(
                tipo=tipo_impuesto,
                fecha_inicio__lte=fecha,
                vigente=True,
            )
            .filter(models.Q(fecha_fin__isnull=True) | models.Q(fecha_fin__gte=fecha))
            .first()
        )

        if not tarifa:
            raise TarifaNoVigenteError(f"Tarifa {tipo_impuesto} no vigente para {fecha}")

        valor = Decimal(str(tarifa.valor_porcentaje / 100))
        self._cache_tarifas[key] = valor
        return valor

    def resolver_tarifa_patron_parafiscal(
        self,
        tipo: str,  # CAJA, ICBF, SENA, ARL
        salario_base: Decimal,
        fecha: date,
    ) -> Decimal:
        """
        Resolve employer payroll tax with exoneration logic (art. 114-1 ET).

        Exoneration applies if monthly salary < 10 SMMLV.
        Returns 0 if exonerated, otherwise returns configured rate.

        Args:
            tipo: Parafiscal type
            salario_base: Employee's monthly salary
            fecha: Payroll date

        Returns:
            Tax rate (0 if exonerated, otherwise configured rate)
        """
        # Get current SMMLV (simplified: hardcode 2026 value)
        # TODO: Link to salary_master.SMMLVHistorico
        SMMLV_2026 = Decimal("1315000")  # Colombian 2026 minimum monthly salary
        UMBRAL_EXONERACION = SMMLV_2026 * 10  # 10 SMMLV

        if salario_base < UMBRAL_EXONERACION:
            return Decimal("0")

        return self.resolver_tarifa(tipo, fecha)
