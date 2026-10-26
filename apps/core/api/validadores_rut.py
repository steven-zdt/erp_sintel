"""Validacion de los campos sueltos que trae el RUT (DV, CIIU, codigo postal) para los serializers de terceros."""

import re

from rest_framework import serializers

from services.rut_digest.validators import calcular_dv, ciiu_valido, dv_coincide


class CamposRutValidacionMixin:
    """Los metodos `validate_<campo>` solo corren si el serializer declara ese campo (Cliente y Proveedor)."""

    def validate_digito_verificacion(self, valor):
        valor = (valor or "").strip()
        if valor and not re.fullmatch(r"\d", valor):
            raise serializers.ValidationError("El digito de verificacion es un solo numero (0-9).")
        return valor

    def validate_ciiu_principal(self, valor):
        return self._ciiu(valor)

    def validate_ciiu_secundario(self, valor):
        return self._ciiu(valor)

    def validate_otras_actividades_ciiu(self, valor):
        codigos = [c.strip() for c in (valor or "").replace(";", ",").split(",") if c.strip()]
        for codigo in codigos:
            self._ciiu(codigo)
        return ",".join(dict.fromkeys(codigos))

    def validate_codigo_postal(self, valor):
        valor = (valor or "").strip()
        if valor and not re.fullmatch(r"\d{4,10}", valor):
            raise serializers.ValidationError("El codigo postal solo lleva numeros.")
        return valor

    @staticmethod
    def _ciiu(valor):
        valor = (valor or "").strip()
        if valor and not ciiu_valido(valor):
            raise serializers.ValidationError("El CIIU tiene 4 digitos (ej. 8020).")
        return valor


class ResponsabilidadesRutValidacionMixin:
    """`responsabilidades_rut`: codigos DIAN de dos digitos separados por coma (07,48,...)."""

    def validate_responsabilidades_rut(self, valor):
        codigos = [c.strip() for c in (valor or "").replace(";", ",").split(",") if c.strip()]
        for codigo in codigos:
            if not re.fullmatch(r"\d{2}", codigo):
                raise serializers.ValidationError(
                    f"«{codigo}» no es un codigo de responsabilidad (dos digitos, ej. 48)."
                )
        return ",".join(dict.fromkeys(codigos))


class DvDelNitMixin:
    """El DV de un NIT no se pega al numero: `900123456-7` se separa en numero `900123456` + DV `7`, y si hay DV
    debe coincidir con el calculado (modulo 11 de la DIAN). Auditoria clientes #1 (2026-10-24)."""

    def resolver_dv_del_nit(self, attrs):
        tipo = attrs.get("tipo_documento") or getattr(self.instance, "tipo_documento", None)
        if tipo != "NIT":
            return attrs
        numero = attrs.get("numero_documento")
        if numero:
            m = re.fullmatch(r"\s*([\d.\s]+?)\s*-\s*(\d)\s*", str(numero))
            if m:
                attrs["numero_documento"] = re.sub(r"\D", "", m.group(1))
                escrito = (attrs.get("digito_verificacion") or "").strip()
                if escrito and escrito != m.group(2):
                    raise serializers.ValidationError(
                        {
                            "digito_verificacion": f"El DV escrito ({escrito}) no coincide con el del NIT ({m.group(2)})."
                        }
                    )
                attrs["digito_verificacion"] = m.group(2)
        nit = re.sub(r"\D", "", str(attrs.get("numero_documento") or ""))
        dv = (attrs.get("digito_verificacion") or "").strip()
        if nit and dv and not dv_coincide(nit, dv):
            raise serializers.ValidationError(
                {
                    "digito_verificacion": f"No coincide con el calculado para el NIT {nit} ({calcular_dv(nit)})."
                }
            )
        return attrs
