"""
Sincronizacion posterior a cargar el RUT de la empresa central.

La Empresa es un singleton que facturas, ventas, empleados, cotizaciones y el branding leen en vivo: no hay copias que
replicar. Lo que SI depende de que la empresa exista o cambie de NIT son estos efectos, que corren en paralelo (un hilo
por paso) y publican su avance en la cache para que la UI lo muestre en tiempo real:

  sede_principal  Sede "Principal" con la direccion y el telefono del RUT (solo completa lo que esta vacio).
  contabilidad    Catalogos contables semilla (PUC, tipos de comprobante, reglas, periodos). Es una cadena: cada
                  semilla usa lo que dejo la anterior, asi que dentro del paso corren en orden.
  facturas        Auditoria (solo lectura) de la naturaleza VENTA/COMPRA de las facturas frente al NIT de la empresa.

Estado en cache (`empresa_sync:<id>`, TTL 1 h), visible solo para quien lo inicio. Cada paso es independiente: si uno
falla, los demas terminan y el resumen lo informa. Nada de esto toca facturas ni asientos existentes.
"""

from __future__ import annotations

import io
import logging
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from django.apps import apps as django_apps
from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

logger = logging.getLogger("empresa.sincronizacion")

TTL = 3600
PENDIENTE, EJECUTANDO, OK, AVISO, ERROR, OMITIDO = (
    "PENDIENTE",
    "EJECUTANDO",
    "OK",
    "AVISO",
    "ERROR",
    "OMITIDO",
)
EN_CURSO, TERMINADA = "EN_CURSO", "TERMINADA"

PASOS_PARALELOS = (
    ("sede_principal", "Sede principal"),
    ("contabilidad", "Catálogos contables"),
    ("facturas", "Naturaleza de facturas"),
)
# Verificacion final: depende de lo que dejaron los pasos anteriores (sede, catalogos), asi que corre despues.
PASO_FINAL = ("alineacion", "Alineación de los módulos")
PASOS = (*PASOS_PARALELOS, PASO_FINAL)

_candado = threading.Lock()  # los hilos de un mismo proceso comparten el documento de estado


def _clave(sync_id: str) -> str:
    return f"empresa_sync:{sync_id}"


def iniciar(usuario_id: int) -> dict[str, Any]:
    """Registra una sincronizacion con todos los pasos PENDIENTES y devuelve su estado."""
    estado = {
        "id": str(uuid.uuid4()),
        "usuario_id": usuario_id,
        "estado": EN_CURSO,
        "ok": None,
        "inicio": timezone.now().isoformat(),
        "fin": None,
        "pasos": [
            {"clave": c, "nombre": n, "estado": PENDIENTE, "detalle": "", "items": []}
            for c, n in PASOS
        ],
    }
    cache.set(_clave(estado["id"]), estado, TTL)
    return estado


def leer(sync_id: str, usuario_id: int) -> dict[str, Any] | None:
    """Solo visible para quien la inicio (otro usuario recibe None -> 404)."""
    estado = cache.get(_clave(sync_id))
    return estado if estado and estado.get("usuario_id") == usuario_id else None


def _actualizar(sync_id: str, clave: str | None = None, **cambios: Any) -> None:
    with _candado:
        estado = cache.get(_clave(sync_id))
        if not estado:
            return
        if clave:
            for paso in estado["pasos"]:
                if paso["clave"] == clave:
                    paso.update(cambios)
        else:
            estado.update(cambios)
        cache.set(_clave(sync_id), estado, TTL)


# --------------------------------------------------------------------------- pasos


def _paso_sede_principal() -> tuple[str, str]:
    from apps.empresa.models import Empresa, Sede
    from apps.empresa.services.business_service import asegurar_estructura_organizacional_inicial

    empresa = Empresa.get_solo()
    sede = asegurar_estructura_organizacional_inicial()
    completados = []
    if empresa and not sede.direccion and empresa.direccion:
        sede.direccion = empresa.direccion
        completados.append("dirección")
    if empresa and not sede.telefono and empresa.telefono:
        sede.telefono = empresa.telefono
        completados.append("teléfono")
    if completados:
        sede.save(update_fields=["direccion", "telefono", "updated_at"])
    total = Sede.objects.count()
    texto = f"Sede «{sede.nombre}» lista ({total} en total)"
    return OK, texto + (f"; se completó: {', '.join(completados)}." if completados else ".")


def _paso_contabilidad() -> tuple[str, str]:
    if not django_apps.is_installed("apps.contabilidad"):
        return OMITIDO, "La app de contabilidad no está instalada."
    anio = datetime.now().year
    salida = io.StringIO()
    # Orden obligatorio: las reglas usan las cuentas y los periodos usan la empresa.
    for comando, args in (
        ("seed_cuentas_puc_pymes", []),
        ("seed_tipos_comprobante", []),
        ("seed_reglas_contables", []),
        ("seed_periodos_contables", [f"--year={anio}"]),
    ):
        call_command(comando, *args, stdout=salida, stderr=salida)
    return OK, f"Catálogos al día (cuentas PUC, comprobantes, reglas y periodos {anio})."


def _paso_facturas() -> tuple[str, str]:
    if not django_apps.is_installed("apps.facturas"):
        return OMITIDO, "La app de facturas no está instalada."
    from apps.empresa.models import Empresa
    from apps.facturas.models import Factura
    from apps.facturas.services import _norm_nit

    empresa = Empresa.get_solo()
    nit = _norm_nit(getattr(empresa, "nit", None))
    if not nit:
        return OMITIDO, "La empresa no tiene NIT."
    revisadas = distintas = 0
    for f in Factura.objects.only("id", "emisor_nit", "naturaleza").iterator():
        revisadas += 1
        emisor = _norm_nit(f.emisor_nit)
        esperada = "VENTA" if emisor and emisor == nit else "COMPRA"
        if f.naturaleza != esperada:
            distintas += 1
    if distintas:
        return (
            AVISO,
            f"{distintas} de {revisadas} facturas tienen una naturaleza distinta a la que da el NIT "
            f"{empresa.nit}. Revísalas con «manage.py audit_naturaleza_mismatches».",
        )
    return OK, f"{revisadas} facturas revisadas: la naturaleza coincide con el NIT {empresa.nit}."


def _paso_alineacion() -> tuple[str, str, list[dict[str, str]]]:
    """
    Comprueba, modulo por modulo, que lo que depende de la empresa registrada resuelve contra ella. Solo lectura.
    Un hallazgo (AVISO) no revierte nada: indica que corregir para que ese modulo quede alineado.
    """
    from apps.empresa.models import Area, Empresa, Sede
    from apps.empresa.services import EmpresaNotConfiguredError, get_empresa_emisor_data
    from services.rut_digest.validators import calcular_dv, dv_coincide

    items: list[dict[str, str]] = []

    def anotar(modulo: str, ok: bool, bien: str, mal: str) -> None:
        items.append(
            {"modulo": modulo, "estado": OK if ok else AVISO, "detalle": bien if ok else mal}
        )

    empresa = Empresa.get_solo()
    try:
        emisor = get_empresa_emisor_data()
    except EmpresaNotConfiguredError as exc:
        return ERROR, str(exc), items
    anotar(
        "Identidad",
        bool(empresa.dv) and dv_coincide(empresa.nit, empresa.dv),
        f"{empresa.razon_social} · NIT {emisor['nit_completo']} (DV válido).",
        (
            f"La empresa no tiene dígito de verificación (el de {empresa.nit} es {calcular_dv(empresa.nit)}): "
            "complétalo o carga el RUT."
            if not empresa.dv
            else f"El DV de {empresa.nit} no coincide con el calculado ({calcular_dv(empresa.nit)}): "
            "corrígelo o vuelve a cargar el RUT."
        ),
    )
    for modulo, app in (
        ("Facturas", "apps.facturas"),
        ("Cotizaciones", "apps.cotizaciones"),
        ("Empleados y nómina", "apps.empleados"),
    ):
        if django_apps.is_installed(app):
            anotar(modulo, True, "Lee la empresa en vivo: usa el NIT y los datos registrados.", "")
    if django_apps.is_installed("apps.ventas"):
        from apps.ventas.services.business_service import VentaBusinessService

        codigo = VentaBusinessService._tax_level_code_emisor(
            empresa.regimen_tributario, empresa.responsable_iva
        )[0]
        # NO_RESP significa "no responsable de IVA": no puede convivir con responsable_iva = True.
        coherente = not (empresa.regimen_tributario == "NO_RESP" and empresa.responsable_iva)
        anotar(
            "Ventas (emisor de la factura)",
            coherente,
            f"Emisor con nivel tributario {codigo} (régimen {empresa.regimen_tributario or 'sin definir'}, "
            f"responsable de IVA = {empresa.responsable_iva}).",
            "El régimen es «No responsable de IVA» pero la empresa figura como responsable de IVA: "
            "corrige uno de los dos.",
        )
    sedes, areas = Sede.objects.count(), Area.objects.count()
    for modulo, app in (
        ("Compras", "apps.compras"),
        ("Gastos", "apps.gastos"),
        ("Inventario", "apps.inventario"),
        ("Bancos", "apps.bancos"),
    ):
        if django_apps.is_installed(app):
            anotar(
                modulo,
                sedes > 0 and areas > 0,
                f"Documentos ligados a la estructura de la empresa ({sedes} sede(s), {areas} área(s)).",
                "No hay sede o área: sus documentos no se pueden registrar.",
            )
    if django_apps.is_installed("apps.contabilidad"):
        from apps.contabilidad.models import PeriodoContable

        anio = datetime.now().year
        abiertos = PeriodoContable.objects.filter(fecha_inicio__year=anio, estado="ABIERTO").count()
        anotar(
            "Contabilidad",
            abiertos > 0,
            f"{abiertos} periodo(s) abierto(s) en {anio}.",
            f"No hay periodos abiertos en {anio}: no se podrán contabilizar documentos.",
        )
    avisos = [i for i in items if i["estado"] != OK]
    if avisos:
        return AVISO, f"{len(avisos)} de {len(items)} módulos necesitan revisión.", items
    return OK, f"Los {len(items)} módulos están alineados con {empresa.razon_social}.", items


_FUNCIONES: dict[str, Callable[[], tuple]] = {
    "sede_principal": _paso_sede_principal,
    "contabilidad": _paso_contabilidad,
    "facturas": _paso_facturas,
    "alineacion": _paso_alineacion,
}


def _correr_paso(sync_id: str, clave: str) -> None:
    _actualizar(sync_id, clave, estado=EJECUTANDO, detalle="")
    try:
        resultado = _FUNCIONES[clave]()
        estado, detalle = resultado[0], resultado[1]
        items = resultado[2] if len(resultado) > 2 else []
    except Exception as exc:  # noqa: BLE001 - un paso fallido no debe frenar a los demas
        logger.exception("sincronizacion %s: fallo el paso %s", sync_id, clave)
        estado, detalle, items = ERROR, f"No se pudo completar: {exc}"[:300], []
    finally:
        if threading.current_thread().name.startswith("empresa-sync"):
            connection.close()  # cada hilo del pool abre (y cierra) su propia conexion; el hilo llamador conserva la suya
    _actualizar(sync_id, clave, estado=estado, detalle=detalle, items=items)


def ejecutar(sync_id: str, paralelo: bool | None = None) -> dict[str, Any] | None:
    """Corre los pasos (en paralelo salvo `paralelo=False`) y deja el resumen en la cache."""
    if cache.get(_clave(sync_id)) is None:
        return None
    if paralelo is None:
        paralelo = getattr(settings, "EMPRESA_SYNC_PARALELO", True)
    claves = [c for c, _ in PASOS_PARALELOS]
    if paralelo:
        with ThreadPoolExecutor(max_workers=len(claves), thread_name_prefix="empresa-sync") as pool:
            list(pool.map(lambda c: _correr_paso(sync_id, c), claves))
    else:
        for c in claves:
            _correr_paso(sync_id, c)
    _correr_paso(
        sync_id, PASO_FINAL[0]
    )  # la verificacion usa lo que acaban de dejar los pasos anteriores
    final = cache.get(_clave(sync_id)) or {}
    # Un AVISO (hallazgo de la auditoria) no es un fallo: solo un paso con ERROR deja la sincronizacion como no ok.
    ok = all(p["estado"] != ERROR for p in final.get("pasos", []))
    _actualizar(sync_id, estado=TERMINADA, ok=ok, fin=timezone.now().isoformat())
    return cache.get(_clave(sync_id))


def lanzar(sync_id: str) -> str:
    """Encola la sincronizacion en Celery; sin broker la corre en un hilo del proceso. Devuelve el modo usado."""
    from apps.empresa.tasks import sincronizar_rut_task

    try:
        sincronizar_rut_task.delay(sync_id)
        return "celery"
    except Exception:  # noqa: BLE001 - sin broker (desarrollo) la cola no acepta trabajos
        logger.warning("sin cola de trabajos: la sincronizacion %s corre en un hilo local", sync_id)
        threading.Thread(
            target=ejecutar, args=(sync_id,), daemon=True, name="empresa-sync-local"
        ).start()
        return "hilo"
