"""Certificado de Existencia y Representacion Legal: registro, aplicacion a la Empresa y alineacion fiscal.

- `registrar`: guarda el PDF (storage privado) y su lectura (`services.camara_comercio`). Solo se acepta el
  certificado de ESTA empresa (mismo NIT); el mismo PDF subido dos veces no duplica el registro.
- `aplicar`: copia a la Empresa los datos que la Camara de Comercio certifica (grupo NIIF, tamano, matricula,
  RIT, representante legal). No toca direccion ni correos: esos son del RUT (DIAN); se comparan en la alineacion.
- `alineacion`: cruza el certificado con el RUT y con la contabilidad (responsabilidades fiscales <-> cuentas,
  reglas y periodos) y devuelve una lista de verificaciones OK / AVISO / ALERTA, cada una con su accion.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any

from django.apps import apps as django_apps
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.empresa.models import CertificadoExistencia, Empresa
from services.camara_comercio import leer_certificado

DIAS_MAXIMO_USO = (
    30  # lo que suelen exigir bancos y entidades (practica general, no una norma unica)
)
OK, AVISO, ALERTA = "OK", "AVISO", "ALERTA"
_GRAVEDAD = {OK: 0, AVISO: 1, ALERTA: 2}


class CertificadoDeOtraEmpresaError(ValidationError):
    """El NIT del certificado no es el de la empresa configurada."""


def _normalizar(texto: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (texto or "").upper())


def _iso(valor: str) -> date | None:
    return date.fromisoformat(valor) if valor else None


class CertificadoExistenciaService:
    @staticmethod
    def vigente() -> CertificadoExistencia | None:
        """El certificado con la fecha de expedicion mas reciente."""
        return CertificadoExistencia.objects.order_by("-fecha_expedicion", "-created_at").first()

    @staticmethod
    @transaction.atomic
    def registrar(contenido: bytes, nombre: str, usuario) -> tuple[CertificadoExistencia, bool]:
        """Lee y guarda el certificado. Devuelve (certificado, creado). Lanza CertificadoError / ValidationError."""
        empresa = Empresa.get_solo()
        if empresa is None:
            raise ValidationError(
                {
                    "empresa": "Configura primero los datos de la empresa (NIT) antes de subir el certificado."
                }
            )
        lectura = leer_certificado(contenido)  # CertificadoError: la vista la traduce a 400/422
        datos = lectura["datos"]
        if datos["nit"] != re.sub(r"\D", "", empresa.nit or ""):
            raise CertificadoDeOtraEmpresaError(
                {
                    "nit": (
                        f"El certificado es del NIT {datos['nit']} ({datos['razon_social']}) y la empresa "
                        f"configurada es el NIT {empresa.nit}."
                    )
                }
            )
        if not datos["fecha_expedicion"]:
            raise ValidationError(
                {"fecha_expedicion": "No se pudo leer la fecha de expedición del certificado."}
            )

        huella = hashlib.sha256(contenido).hexdigest()
        existente = CertificadoExistencia.objects.filter(empresa=empresa, sha256=huella).first()
        if existente is not None:
            return existente, False

        rep = datos.get("representante_legal") or {}
        certificado = CertificadoExistencia(
            empresa=empresa,
            nombre_original=(nombre or "")[:255],
            sha256=huella,
            tamano=len(contenido),
            subido_por=usuario if getattr(usuario, "pk", None) else None,
            fecha_expedicion=_iso(datos["fecha_expedicion"]),
            codigo_verificacion=datos["codigo_verificacion"][:40],
            camara=datos["camara"][:100],
            grupo_niif=datos["grupo_niif"],
            representante_legal_nombre=(rep.get("nombre") or "")[:180],
            representante_legal_documento=(rep.get("documento") or "")[:20],
            datos=datos,
            advertencias=lectura["advertencias"],
        )
        certificado.archivo.save("certificado.pdf", ContentFile(contenido), save=False)
        certificado.save()
        return certificado, True

    @staticmethod
    @transaction.atomic
    def aplicar(certificado: CertificadoExistencia) -> list[dict[str, Any]]:
        """Copia los datos certificados a la Empresa. Devuelve los cambios [{campo, antes, despues}]."""
        empresa = certificado.empresa
        d = certificado.datos
        rep = d.get("representante_legal") or {}
        acta = d.get("nombramiento_acta") or {}
        nuevos = {
            "grupo_niif": d.get("grupo_niif") or "",
            "tamano_empresarial": d.get("tamano_empresarial") or "",
            "matricula_mercantil": d["matricula"]["numero"],
            "fecha_matricula": _iso(d["matricula"]["fecha"]),
            "ultimo_anio_renovado": d["matricula"]["ultimo_anio_renovado"],
            "fecha_renovacion_matricula": _iso(d["matricula"]["fecha_renovacion"]),
            "fecha_inscripcion_rit": _iso(d["rit"]["fecha_inscripcion"]),
        }
        if rep.get("documento"):
            nuevos |= {
                "representante_legal_nombre": rep["nombre"],
                "representante_legal_tipo_documento": rep["tipo_documento"],
                "representante_legal_documento": rep["documento"],
                "representante_legal_desde": _iso(acta.get("fecha_inscripcion", ""))
                or empresa.representante_legal_desde,
            }
        cambios = []
        for campo, valor in nuevos.items():
            if valor in (None, "") and getattr(empresa, campo) not in (None, ""):
                continue  # el certificado no trae el dato: no se borra lo que ya hay
            antes = getattr(empresa, campo)
            if antes != valor:
                cambios.append({"campo": campo, "antes": antes, "despues": valor})
                setattr(empresa, campo, valor)
        if cambios:
            empresa.save()
        certificado.aplicado_en = timezone.now()
        certificado.save(update_fields=["aplicado_en", "updated_at"])
        return cambios

    # ------------------------------------------------------------------ alineacion
    @classmethod
    def alineacion(cls, hoy: date | None = None) -> dict[str, Any]:
        """Cruza certificado <-> RUT <-> contabilidad. `hoy` se puede fijar para probar."""
        hoy = hoy or timezone.localdate()
        empresa = Empresa.get_solo()
        cert = cls.vigente()
        items: list[dict[str, str]] = []

        def add(codigo, area, estado, titulo, detalle, accion=""):
            items.append(
                {
                    "codigo": codigo,
                    "area": area,
                    "estado": estado,
                    "titulo": titulo,
                    "detalle": detalle,
                    "accion": accion,
                }
            )

        if empresa is None:
            add(
                "empresa",
                "Legal",
                ALERTA,
                "Empresa sin configurar",
                "No hay empresa.",
                "Completa los datos de la empresa.",
            )
            return cls._resumen(items, None)

        if cert is None:
            add(
                "certificado",
                "Legal",
                ALERTA,
                "Falta el certificado de existencia y representación legal",
                "Sin él no se puede confirmar quién representa legalmente a la empresa, su marco contable (grupo NIIF) ni "
                "que la matrícula mercantil esté al día. Bancos, DIAN y entidades públicas lo piden.",
                "Súbelo en Empresa → Existencia y representación legal.",
            )
            items += cls._contabilidad(empresa, None, hoy)
            return cls._resumen(items, None)

        d = cert.datos
        dias = (hoy - cert.fecha_expedicion).days
        if dias > 60:
            add(
                "vigencia",
                "Legal",
                ALERTA,
                f"El certificado tiene {dias} días",
                "Su código de verificación en la Cámara ya no se puede consultar (60 días) y las entidades suelen pedirlo con máximo 30.",
                "Descarga uno nuevo en la sede virtual de la Cámara de Comercio y súbelo.",
            )
        elif dias > DIAS_MAXIMO_USO:
            add(
                "vigencia",
                "Legal",
                AVISO,
                f"El certificado tiene {dias} días",
                "Bancos y entidades suelen exigirlo con máximo 30 días de expedido.",
                "Descarga uno nuevo si vas a presentarlo.",
            )
        else:
            add(
                "vigencia",
                "Legal",
                OK,
                f"Certificado vigente ({dias} días)",
                f"Expedido el {cert.fecha_expedicion:%d/%m/%Y}.",
            )

        add(
            "existencia",
            "Legal",
            *(
                (
                    ALERTA,
                    "La sociedad aparece disuelta",
                    "El certificado indica que la sociedad está disuelta o en liquidación.",
                )
                if d["duracion"]["disuelta"]
                else (
                    OK,
                    "Sociedad vigente",
                    "No está disuelta"
                    + (" y su duración es indefinida." if d["duracion"]["indefinida"] else "."),
                )
            ),
            "Revisa el estado de la sociedad con tu abogado." if d["duracion"]["disuelta"] else "",
        )
        if d.get("recursos_en_curso"):
            add(
                "recursos",
                "Legal",
                AVISO,
                "Hay recursos en curso contra una inscripción",
                "El certificado reporta recursos sobre actos de inscripción.",
                "Consulta la situación en la Cámara de Comercio.",
            )

        items += cls._matricula(d, hoy)
        items += cls._representante(empresa, d)
        items += cls._rut(empresa, d)
        items += cls._marco_contable(empresa, d)
        items += cls._contabilidad(empresa, d, hoy)
        return cls._resumen(items, cert)

    @staticmethod
    def _resumen(items, cert) -> dict[str, Any]:
        peor = max((_GRAVEDAD[i["estado"]] for i in items), default=0)
        return {
            "estado": next(k for k, v in _GRAVEDAD.items() if v == peor),
            "alertas": sum(i["estado"] == ALERTA for i in items),
            "avisos": sum(i["estado"] == AVISO for i in items),
            "items": items,
            "certificado_uuid": str(cert.uuid) if cert else None,
        }

    @staticmethod
    def _matricula(d, hoy) -> list[dict[str, str]]:
        anio = d["matricula"]["ultimo_anio_renovado"]
        base = {"codigo": "matricula", "area": "Legal"}
        if not anio:
            return [
                {
                    **base,
                    "estado": AVISO,
                    "titulo": "No se leyó el último año renovado",
                    "detalle": "",
                    "accion": "Revísalo en el PDF.",
                }
            ]
        limite = date(hoy.year, 3, 31)
        if anio >= hoy.year:
            return [
                {
                    **base,
                    "estado": OK,
                    "titulo": f"Matrícula mercantil renovada ({anio})",
                    "detalle": f"La próxima renovación vence el 31 de marzo de {hoy.year + 1}.",
                    "accion": "",
                }
            ]
        if hoy <= limite:
            return [
                {
                    **base,
                    "estado": AVISO,
                    "titulo": f"Renovar la matrícula antes del 31 de marzo de {hoy.year}",
                    "detalle": f"Último año renovado: {anio}.",
                    "accion": "Renueva en la Cámara de Comercio.",
                }
            ]
        return [
            {
                **base,
                "estado": ALERTA,
                "titulo": f"Matrícula mercantil sin renovar desde {anio}",
                "detalle": "El plazo venció el 31 de marzo. La renovación es anual y obligatoria; tras 5 años sin renovar la Cámara puede depurar el registro y la sociedad queda disuelta (Ley 1727 de 2014, art. 31).",
                "accion": "Renueva de inmediato en la Cámara de Comercio.",
            }
        ]

    @staticmethod
    def _representante(empresa: Empresa, d) -> list[dict[str, str]]:
        rep = d.get("representante_legal")
        base = {"codigo": "representante", "area": "Legal"}
        if not rep:
            return [
                {
                    **base,
                    "estado": ALERTA,
                    "titulo": "No se identificó al representante legal",
                    "detalle": "",
                    "accion": "Revisa el certificado.",
                }
            ]
        if not empresa.representante_legal_documento:
            return [
                {
                    **base,
                    "estado": AVISO,
                    "titulo": f"El RUT no trae representante legal ({rep['nombre']})",
                    "detalle": "La Cámara certifica a "
                    + rep["nombre"]
                    + f" (C.C. {rep['documento']}).",
                    "accion": "Aplica el certificado a la empresa o actualiza el RUT en la DIAN.",
                }
            ]
        if _normalizar(empresa.representante_legal_documento) == _normalizar(rep["documento"]):
            return [
                {
                    **base,
                    "estado": OK,
                    "titulo": "Representante legal coincide con el RUT",
                    "detalle": f"{rep['nombre']} (C.C. {rep['documento']}).",
                    "accion": "",
                }
            ]
        return [
            {
                **base,
                "estado": ALERTA,
                "titulo": "El representante legal del RUT no es el de la Cámara",
                "detalle": f"Cámara: {rep['nombre']} (C.C. {rep['documento']}). Empresa/RUT: {empresa.representante_legal_nombre} (documento {empresa.representante_legal_documento}).",
                "accion": "Actualiza el RUT en la DIAN: la facturación electrónica y los bancos exigen que coincida con la Cámara.",
            }
        ]

    @staticmethod
    def _rut(empresa: Empresa, d) -> list[dict[str, str]]:
        out = []
        ub = d["ubicacion"]
        if _normalizar(ub["direccion"]) != _normalizar(empresa.direccion):
            out.append(
                {
                    "codigo": "direccion",
                    "area": "Fiscal",
                    "estado": AVISO,
                    "titulo": "La dirección de la Cámara no coincide con la de la empresa/RUT",
                    "detalle": f"Cámara: {ub['direccion']}. Empresa/RUT: {empresa.direccion}.",
                    "accion": "Unifica la dirección en la Cámara y en el RUT (DIAN).",
                }
            )
        correos = {_normalizar(empresa.email), _normalizar(empresa.email_contacto)} - {""}
        if ub["email"] and correos and _normalizar(ub["email"]) not in correos:
            out.append(
                {
                    "codigo": "correo",
                    "area": "Fiscal",
                    "estado": AVISO,
                    "titulo": "El correo de la Cámara no coincide con el de la empresa/RUT",
                    "detalle": f"Cámara: {ub['email']}. Empresa/RUT: {empresa.email or empresa.email_contacto}.",
                    "accion": "La DIAN notifica al correo del RUT: confirma que sea el que revisas.",
                }
            )
        act = d["actividades"]
        cert_ciiu = {c for c in [act["principal"], act["secundaria"], *act["otras"]] if c}
        rut_ciiu = {
            c
            for c in [
                empresa.ciiu_principal,
                empresa.ciiu_secundario,
                *re.split(r"[,\s]+", empresa.otras_actividades_ciiu or ""),
            ]
            if c
        }
        if (
            empresa.ciiu_principal
            and act["principal"]
            and empresa.ciiu_principal != act["principal"]
        ):
            out.append(
                {
                    "codigo": "ciiu",
                    "area": "Fiscal",
                    "estado": ALERTA,
                    "titulo": "La actividad principal (CIIU) no coincide",
                    "detalle": f"Cámara: {act['principal']}. RUT: {empresa.ciiu_principal}.",
                    "accion": "Actualiza el RUT o el registro mercantil.",
                }
            )
        elif cert_ciiu and rut_ciiu and cert_ciiu != rut_ciiu:
            out.append(
                {
                    "codigo": "ciiu",
                    "area": "Fiscal",
                    "estado": AVISO,
                    "titulo": "Las actividades secundarias (CIIU) difieren entre Cámara y RUT",
                    "detalle": f"Cámara: {', '.join(sorted(cert_ciiu))}. RUT: {', '.join(sorted(rut_ciiu))}.",
                    "accion": "Verifica cuál refleja tu operación y actualiza la otra.",
                }
            )
        else:
            out.append(
                {
                    "codigo": "ciiu",
                    "area": "Fiscal",
                    "estado": OK,
                    "titulo": "Actividad económica (CIIU) coincide con el RUT",
                    "detalle": f"Principal {act['principal']}.",
                    "accion": "",
                }
            )
        return out

    @staticmethod
    def _marco_contable(empresa: Empresa, d) -> list[dict[str, str]]:
        out = []
        grupo, tam = d.get("grupo_niif"), d.get("tamano_empresarial")
        if not grupo:
            return [
                {
                    "codigo": "grupo_niif",
                    "area": "Contable",
                    "estado": AVISO,
                    "titulo": "No se leyó el grupo NIIF",
                    "detalle": "",
                    "accion": "Revísalo en el PDF.",
                }
            ]
        etiqueta = dict(Empresa.GRUPOS_NIIF).get(grupo, grupo)
        if empresa.grupo_niif != grupo:
            out.append(
                {
                    "codigo": "grupo_niif",
                    "area": "Contable",
                    "estado": AVISO,
                    "titulo": f"La empresa aún no tiene el {etiqueta}",
                    "detalle": f"La Cámara certifica {etiqueta}; en la empresa figura «{empresa.grupo_niif or 'sin definir'}».",
                    "accion": "Usa «Aplicar a la empresa» en el certificado.",
                }
            )
        else:
            out.append(
                {
                    "codigo": "grupo_niif",
                    "area": "Contable",
                    "estado": OK,
                    "titulo": f"Marco contable: {etiqueta}",
                    "detalle": "Coincide con el certificado.",
                    "accion": "",
                }
            )
        if grupo == "GRUPO_2" and tam == "MICRO":
            out.append(
                {
                    "codigo": "niif_tamano",
                    "area": "Contable",
                    "estado": AVISO,
                    "titulo": "Microempresa reportada en el Grupo 2",
                    "detalle": "El Decreto 2420 de 2015 ubica a las microempresas, por regla general, en el Grupo 3 (marco simplificado); la Cámara la reporta en el Grupo II (NIIF para Pymes). Es válido aplicar el Grupo 2 si la empresa cumple sus criterios.",
                    "accion": "Confirma con tu contador qué marco aplica y deja constancia.",
                }
            )
        if grupo != "GRUPO_2":
            out.append(
                {
                    "codigo": "niif_catalogo",
                    "area": "Contable",
                    "estado": AVISO,
                    "titulo": "El catálogo de cuentas del ERP es el PUC para Pymes (Grupo 2)",
                    "detalle": f"La empresa está en {etiqueta}.",
                    "accion": "Revisa con tu contador si el catálogo sirve o hay que adaptarlo.",
                }
            )
        return out

    @staticmethod
    def _contabilidad(empresa: Empresa, d, hoy: date) -> list[dict[str, str]]:
        """Responsabilidades fiscales (RUT) <-> catalogo, reglas y periodos de contabilidad."""
        Cuenta = django_apps.get_model("contabilidad", "CuentaContable")
        Regla = django_apps.get_model("contabilidad", "ReglaContable")
        Periodo = django_apps.get_model("contabilidad", "PeriodoContable")
        out: list[dict[str, str]] = []

        def cuenta(prefijo: str) -> bool:
            return Cuenta.objects.filter(codigo__startswith=prefijo).exists()

        def chk(codigo, ok, titulo_ok, titulo_mal, accion, mal=ALERTA):
            out.append(
                {
                    "codigo": codigo,
                    "area": "Contable",
                    "estado": OK if ok else mal,
                    "titulo": titulo_ok if ok else titulo_mal,
                    "detalle": "",
                    "accion": "" if ok else accion,
                }
            )

        if not Cuenta.objects.exists():
            out.append(
                {
                    "codigo": "catalogo",
                    "area": "Contable",
                    "estado": ALERTA,
                    "titulo": "No hay catálogo de cuentas (PUC)",
                    "detalle": "Sin catálogo no se pueden contabilizar documentos.",
                    "accion": "Corre `seed_cuentas_puc_pymes` (o «Sincronizar» desde la empresa).",
                }
            )
            return out
        chk(
            "reglas",
            Regla.objects.exists(),
            "Reglas contables sembradas",
            "No hay reglas contables",
            "Corre `seed_reglas_contables`.",
        )
        chk(
            "periodos",
            Periodo.objects.filter(periodo__startswith=f"{hoy.year}-").exists(),
            f"Periodos contables de {hoy.year} creados",
            f"No hay periodos contables de {hoy.year}",
            f"Corre `seed_periodos_contables --year={hoy.year}`.",
        )

        codigos = {c for c in re.split(r"[,\s]+", empresa.responsabilidades_rut or "") if c}
        if "48" in codigos or empresa.responsable_iva:
            chk(
                "iva",
                cuenta("2408"),
                "Responsable de IVA (48): cuenta 2408 IVA disponible",
                "Responsable de IVA (48) pero falta la cuenta 2408",
                "Siembra el PUC (`seed_cuentas_puc_pymes`).",
            )
        if codigos & {"07", "09"} or empresa.es_retenedor:
            chk(
                "retenciones",
                cuenta("2365") and cuenta("2367"),
                "Agente retenedor (07/09): cuentas 2365 y 2367 disponibles",
                "Agente retenedor (07/09) pero faltan cuentas 2365/2367",
                "Siembra el PUC (`seed_cuentas_puc_pymes`).",
            )
        if "47" in codigos or empresa.regimen_tributario == "SIMPLE":
            chk(
                "simple",
                cuenta("2404"),
                "Régimen Simple (47): cuenta 2404 (impuesto de renta) disponible",
                "Régimen Simple (47) pero falta la cuenta 2404",
                "Siembra el PUC.",
            )
        if "42" in codigos:
            out.append(
                {
                    "codigo": "obligado_contabilidad",
                    "area": "Contable",
                    "estado": OK,
                    "titulo": "Obligado a llevar contabilidad (42)",
                    "detalle": "El ERP lleva contabilidad por partida doble con asientos aprobados.",
                    "accion": "",
                }
            )
        elif codigos:
            out.append(
                {
                    "codigo": "obligado_contabilidad",
                    "area": "Contable",
                    "estado": AVISO,
                    "titulo": "El RUT no marca «Obligado a llevar contabilidad» (42)",
                    "detalle": "Las sociedades comerciales suelen estar obligadas a llevar contabilidad.",
                    "accion": "Confirma con tu contador y actualiza el RUT si aplica.",
                }
            )
        if "52" in codigos:
            out.append(
                {
                    "codigo": "facturador",
                    "area": "Fiscal",
                    "estado": OK,
                    "titulo": "Facturador electrónico (52)",
                    "detalle": "",
                    "accion": "",
                }
            )
        if (
            d
            and d["rit"]["fecha_inscripcion"]
            and "bogot" in (d["ubicacion"]["municipio"] or "").lower()
        ):
            chk(
                "ica",
                cuenta("2412"),
                "Inscrita en el RIT de Bogotá: cuenta 2412 (ICA) disponible",
                "Inscrita en el RIT de Bogotá pero falta la cuenta 2412 (ICA)",
                "Siembra el PUC.",
            )
        return out
