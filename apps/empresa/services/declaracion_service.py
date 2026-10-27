"""Declaraciones presentadas ante la DIAN (hoy el F-2593 del Regimen Simple): registro, contraste con el ERP.

- `registrar`: guarda el PDF (storage privado) y su lectura (`services.declaraciones_dian`). Solo se acepta el
  formulario de ESTA empresa (mismo NIT); el mismo PDF, o el mismo numero de formulario, no duplica el registro.
- `contraste`: lo declarado en un bimestre frente a lo que el ERP calcula con sus facturas (`liquidacion_dian`).
  Solo informa diferencias: no corrige ni presenta nada, y avisa cuando el ERP no tiene facturas de ese periodo.
- `resumen_anio`: los seis bimestres de un ano con lo presentado y lo que falta.
"""

from __future__ import annotations

import calendar
import hashlib
import re
from datetime import date
from decimal import Decimal
from typing import Any

from django.core.files.base import ContentFile
from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.empresa.models import DeclaracionDian, Empresa
from apps.empresa.services.liquidacion_dian import liquidacion_periodo
from services.declaraciones_dian import leer_f2593

CERO = Decimal("0.00")
TOLERANCIA = Decimal("1000.00")  # el formulario se diligencia en miles de pesos


class DeclaracionDeOtraEmpresaError(ValidationError):
    """El NIT del formulario no es el de la empresa configurada."""


def rango_bimestre(anio: int, periodo: int) -> tuple[date, date]:
    mes_ini, mes_fin = 2 * periodo - 1, 2 * periodo
    return date(anio, mes_ini, 1), date(anio, mes_fin, calendar.monthrange(anio, mes_fin)[1])


class DeclaracionDianService:
    @staticmethod
    def registrar(contenido: bytes, nombre: str, usuario) -> tuple[DeclaracionDian, bool]:
        """Lee y guarda el formulario. Devuelve (declaracion, creada). Lanza DeclaracionError / ValidationError."""
        empresa = Empresa.get_solo()
        if empresa is None:
            raise ValidationError(
                {
                    "empresa": "Configura primero los datos de la empresa (NIT) antes de subir formularios."
                }
            )
        lectura = leer_f2593(contenido)  # DeclaracionError: la vista la traduce a 400/422
        if lectura["nit"] != re.sub(r"\D", "", empresa.nit or ""):
            raise DeclaracionDeOtraEmpresaError(
                {
                    "nit": (
                        f"El formulario es del NIT {lectura['nit']} ({lectura['razon_social']}) y la empresa "
                        f"configurada es el NIT {empresa.nit}."
                    )
                }
            )
        if not lectura["anio"] or not lectura["periodo"] or not 1 <= lectura["periodo"] <= 6:
            raise ValidationError(
                {"periodo": "No se pudo leer el ano y el bimestre del formulario."}
            )
        if not lectura["numero_formulario"]:
            raise ValidationError(
                {"numero_formulario": "No se pudo leer el numero del formulario."}
            )

        huella = hashlib.sha256(contenido).hexdigest()
        existente = (
            DeclaracionDian.objects.filter(empresa=empresa, sha256=huella).first()
            or DeclaracionDian.objects.filter(
                empresa=empresa, formulario="F-2593", numero_formulario=lectura["numero_formulario"]
            ).first()
        )
        if existente is not None:
            return existente, False

        v = {k: Decimal(x) for k, x in lectura["valores"].items()}
        declaracion = DeclaracionDian(
            empresa=empresa,
            formulario="F-2593",
            anio=lectura["anio"],
            periodo=lectura["periodo"],
            numero_formulario=lectura["numero_formulario"],
            recibo_490=lectura["recibo_490"],
            fecha_pago=date.fromisoformat(lectura["fecha_pago"]) if lectura["fecha_pago"] else None,
            tarifa=Decimal(lectura["tarifa"]) if lectura["tarifa"] else None,
            ingresos_brutos=v.get("ingresos_brutos", CERO),
            anticipo_simple=v.get("anticipo_simple", CERO),
            iva_generado=v.get("iva_generado", CERO),
            iva_descontable=v.get("iva_descontable", CERO),
            valores=lectura["valores"],
            detalle={"ica": lectura["ica"], "filas_sin_nombre": lectura["filas_sin_nombre"]},
            advertencias=lectura["advertencias"],
            nombre_original=(nombre or "")[:255],
            sha256=huella,
            tamano=len(contenido),
            subido_por=usuario if getattr(usuario, "pk", None) else None,
        )
        with transaction.atomic():
            declaracion.archivo.save("declaracion.pdf", ContentFile(contenido), save=False)
            declaracion.save()
        return declaracion, True

    @staticmethod
    def vigente(anio: int, periodo: int, formulario: str = "F-2593") -> DeclaracionDian | None:
        """La declaracion que rige el periodo: la de pago mas reciente (una correccion reemplaza a la anterior)."""
        return (
            DeclaracionDian.objects.filter(formulario=formulario, anio=anio, periodo=periodo)
            .order_by("-fecha_pago", "-created_at")
            .first()
        )

    @staticmethod
    def ultima_tarifa() -> dict[str, Any] | None:
        """Tarifa SIMPLE consolidada de la declaracion mas reciente (solo como referencia para el contador)."""
        d = (
            DeclaracionDian.objects.filter(formulario="F-2593", tarifa__isnull=False)
            .order_by("-anio", "-periodo", "-fecha_pago")
            .first()
        )
        if d is None:
            return None
        return {"tarifa": d.tarifa, "anio": d.anio, "periodo": d.periodo}

    @staticmethod
    def contraste(declaracion: DeclaracionDian) -> dict[str, Any]:
        """Declarado vs calculado por el ERP con las facturas del bimestre."""
        inicio, fin = rango_bimestre(declaracion.anio, declaracion.periodo)
        erp = liquidacion_periodo(inicio, fin, declaracion.tarifa)
        v = {k: Decimal(x) for k, x in declaracion.valores.items()}
        lineas = [
            (
                "Ingresos brutos (ventas)",
                v.get("ingresos_brutos", CERO),
                erp["ventas"]["base_neta"],
            ),
            ("IVA generado", v.get("iva_generado", CERO), erp["iva"]["generado"]),
            (
                "IVA descontable (compras)",
                v.get("iva_descontable", CERO),
                erp["iva"]["descontable_candidato"],
            ),
            (
                "ReteIVA que le practicaron",
                v.get("reteiva_practicada_a_la_empresa", CERO),
                erp["iva"]["reteiva_sufrida"],
            ),
            ("Anticipo SIMPLE", v.get("anticipo_simple", CERO), erp["simple"]["anticipo"] or CERO),
        ]
        filas = []
        for concepto, declarado, calculado in lineas:
            diferencia = calculado - declarado
            filas.append(
                {
                    "concepto": concepto,
                    "declarado": declarado,
                    "erp": calculado,
                    "diferencia": diferencia,
                    "coincide": abs(diferencia) <= TOLERANCIA,
                }
            )
        facturas = erp["ventas"]["facturas"] + erp["compras"]["facturas"]
        avisos = []
        if facturas == 0:
            avisos.append(
                "El ERP no tiene facturas aceptadas de este bimestre: no hay con que contrastar. "
                "Las facturas anteriores a la puesta en marcha del ERP no estan cargadas."
            )
        elif any(not f["coincide"] for f in filas):
            avisos.append(
                "Hay diferencias: pueden venir de facturas que el ERP no tiene cargadas, de IVA no descontable "
                "o de ajustes que el contador hizo al declarar. Se informan, no se corrigen."
            )
        empresa = declaracion.empresa
        ciiu = (declaracion.detalle or {}).get("ica", {}).get("ciiu", "")
        if ciiu and empresa.ciiu_principal and ciiu != empresa.ciiu_principal:
            avisos.append(
                f"La actividad del ICA del formulario (CIIU {ciiu}) no es la principal de la empresa "
                f"({empresa.ciiu_principal})."
            )
        return {
            "declaracion": str(declaracion.uuid),
            "formulario": declaracion.formulario,
            "anio": declaracion.anio,
            "periodo": declaracion.periodo,
            "fecha_inicio": inicio,
            "fecha_fin": fin,
            "tarifa": declaracion.tarifa,
            "facturas_erp": facturas,
            "lineas": filas,
            "avisos": avisos,
        }

    @staticmethod
    def resumen_anio(anio: int) -> dict[str, Any]:
        """Los seis bimestres del ano: presentado (declaracion vigente) o pendiente de cargar."""
        bimestres = []
        for periodo in range(1, 7):
            d = DeclaracionDianService.vigente(anio, periodo)
            inicio, fin = rango_bimestre(anio, periodo)
            bimestres.append(
                {
                    "periodo": periodo,
                    "fecha_inicio": inicio,
                    "fecha_fin": fin,
                    "declaracion": str(d.uuid) if d else None,
                    "numero_formulario": d.numero_formulario if d else None,
                    "fecha_pago": d.fecha_pago if d else None,
                }
            )
        return {"anio": anio, "bimestres": bimestres}
