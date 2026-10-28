"""
Actualiza las cuentas bancarias de los clientes a partir de los pagos que ya llegaron.

Una cuenta solo se registra cuando el soporte de pago trae TODO lo necesario con certeza: el numero completo
(sin enmascarar), el banco y el tipo de la cuenta de origen, y el cliente queda identificado por el movimiento
ya asignado o por su NIT / nombre. Lo que falta no se adivina: queda listado para completarlo a mano en el
formulario del cliente.
"""

from __future__ import annotations

import re

from django.db import transaction

from apps.bancos.models import MovimientoBancarioAplicacion, SoportePagoCorreo
from apps.bancos.services.emparejamiento_service import (
    _cliente_por_documento,
    _cliente_por_nombre,
    _clientes_activos,
    _solo_digitos,
)
from services.maildigester.soportes_pago import detectar_banco, enmascarar_cuenta

_BANCO_ORIGEN = re.compile(
    r"banco\s+(?:origen|emisor|ordenante|del\s+pagador)\s*:?\s*([^\n\r]+)", re.I
)
_TIPO_ORIGEN = re.compile(
    r"(?:tipo\s+de\s+(?:cuenta|producto)\s+origen|producto\s+origen|cuenta\s+origen)[^\n\r]{0,40}?(ahorros|corriente)",
    re.I,
)
NOMBRES_BANCO = {
    "BANCOLOMBIA": "Bancolombia",
    "DAVIVIENDA": "Davivienda",
    "BANCO_BOGOTA": "Banco de Bogotá",
    "BBVA": "BBVA",
    "BANCO_OCCIDENTE": "Banco de Occidente",
    "BANCO_POPULAR": "Banco Popular",
    "AV_VILLAS": "AV Villas",
    "ITAU": "Itaú",
    "SCOTIABANK_COLPATRIA": "Scotiabank Colpatria",
    "BANCO_CAJA_SOCIAL": "Banco Caja Social",
    "NU_BANK": "Nu",
}


class CuentasClientesService:
    @staticmethod
    def _cliente_de(soporte, clientes):
        """Cliente del soporte: el del movimiento ya asignado; si no, por NIT y luego por nombre."""
        if soporte.transaccion_id:
            tercero = (
                MovimientoBancarioAplicacion.objects.filter(
                    transaccion_id=soporte.transaccion_id, tercero_tipo="CLIENTE"
                )
                .exclude(tercero_uuid=None)
                .values_list("tercero_uuid", flat=True)
                .first()
            )
            for c in clientes:
                if tercero and c.uuid == tercero:
                    return c
        return _cliente_por_documento(clientes, soporte.documento_tercero) or _cliente_por_nombre(
            clientes, soporte.pagador
        )

    @classmethod
    def proponer(cls) -> list[dict]:
        from apps.clientes.models import ClienteCuentaBancaria

        clientes = _clientes_activos()
        propuestas = []
        soportes = SoportePagoCorreo.objects.exclude(
            estado=SoportePagoCorreo.Estado.IGNORADO
        ).exclude(cuenta_origen="")
        for s in soportes.exclude(sentido="SALIDA"):
            cliente = cls._cliente_de(s, clientes)
            if cliente is None:
                continue
            numero = s.cuenta_origen
            faltan = []
            if "*" in numero or "x" in numero.lower() or len(_solo_digitos(numero)) < 6:
                faltan.append("numero completo de la cuenta (el banco la muestra enmascarada)")
            banco_m = _BANCO_ORIGEN.search(s.texto_resumen or "")
            banco = NOMBRES_BANCO.get(detectar_banco(banco_m.group(1)), "") if banco_m else ""
            if not banco:
                faltan.append("banco de origen")
            tipo_m = _TIPO_ORIGEN.search(s.texto_resumen or "")
            tipo = tipo_m.group(1).upper() if tipo_m else ""
            if not tipo:
                faltan.append("tipo de cuenta")
            registrada = ClienteCuentaBancaria.objects.filter(
                numero_cuenta_normalizado=_solo_digitos(numero)
            ).first()
            propuestas.append(
                {
                    "soporte_uuid": str(s.uuid),
                    "cliente": {
                        "uuid": str(cliente.uuid),
                        "nombre": cliente.nombre_comercial or cliente.razon_social,
                    },
                    "banco": banco,
                    "tipo_cuenta": tipo,
                    "numero_cuenta_mascara": enmascarar_cuenta(_solo_digitos(numero)),
                    "_numero": numero,
                    "faltan": faltan,
                    "estado": (
                        "YA_REGISTRADA"
                        if registrada
                        else ("COMPLETA" if not faltan else "INCOMPLETA")
                    ),
                    "registrada_a_otro_cliente": bool(
                        registrada and registrada.cliente.uuid != cliente.uuid
                    ),
                }
            )
        return propuestas

    @classmethod
    def aplicar(cls, propuestas: list[dict]) -> dict:
        from apps.clientes.models import Cliente
        from apps.clientes.services.crud_service import ClienteCuentaBancariaCRUDService

        creadas = 0
        for p in propuestas:
            if p["estado"] != "COMPLETA":
                continue
            with transaction.atomic():
                cliente = Cliente.objects.get(uuid=p["cliente"]["uuid"])
                ClienteCuentaBancariaCRUDService.create_cuenta(
                    {
                        "cliente": cliente,
                        "banco": p["banco"],
                        "tipo_cuenta": p["tipo_cuenta"],
                        "numero_cuenta": p["_numero"],
                        "observaciones": "Aprendida de un soporte de pago del correo.",
                    }
                )
            creadas += 1
        return {"creadas": creadas}

    @staticmethod
    def publico(propuestas: list[dict]) -> list[dict]:
        """Propuestas sin el numero completo (solo enmascarado) para devolver por la API."""
        return [{k: v for k, v in p.items() if k != "_numero"} for p in propuestas]
