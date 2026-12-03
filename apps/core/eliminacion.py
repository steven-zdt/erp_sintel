"""
Eliminacion en cascada (decision del usuario 2026-11-30): «Eliminar» borra el registro en cualquier estado,
con todo lo que depende de el y su contabilidad, en una sola transaccion. La vista previa es el mismo borrado
deshecho al final, asi que muestra exactamente lo que va a pasar. Antes de confirmar se guarda una copia JSON
en `PRIVATE_MEDIA_ROOT/eliminados/`.

Django ya sabe seguir las relaciones; lo que no sabe deshacer (saldos, asientos, solicitudes) lo registra cada
app en su `AppConfig.ready()` con `antes_de_eliminar`: core no importa apps de dominio.
"""

import json
import logging
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path

from django.conf import settings
from django.core import serializers
from django.db import models, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

logger = logging.getLogger(__name__)

# Borrarlos arrastraria todo lo que el usuario creo, o dejaria el ERP sin empresa: pendiente de decision.
PROTEGIDOS = frozenset({"usuarios.User", "perfil.Perfil", "empresa.Empresa"})
CUALQUIERA = "*"
MOTIVO = "Eliminado por el usuario"
_SIGUE_LA_CASCADA = (models.CASCADE, models.PROTECT, models.RESTRICT)
_ANTES: dict[str, list[Callable]] = defaultdict(list)
_CONSERVAN: set[str] = set()
_REEMPLAZOS: dict[str, Callable] = {}


def antes_de_eliminar(etiqueta: str, funcion: Callable) -> None:
    """Registra `funcion(objeto, eliminacion)` para el modelo `app.Modelo` (o CUALQUIERA)."""
    if funcion not in _ANTES[etiqueta]:
        _ANTES[etiqueta].append(funcion)


def conservar_al_eliminar(*vinculos: str) -> None:
    """`app.Modelo.campo`: al borrar lo que ese campo apunta, el registro se conserva sin el vinculo
    (decision del usuario 2026-11-30 para las plantillas: cada documento guarda su copia de las reglas)."""
    _CONSERVAN.update(vinculos)


def reemplazar_eliminacion(etiqueta: str, funcion: Callable) -> None:
    """Registra `funcion(objeto, eliminacion)` que borra ese modelo EN LUGAR del recorrido normal. Para los
    registros que solo se pueden borrar completos y por su servicio (p. ej. un asiento contable con sus
    movimientos: borrarlos sueltos descuadra y lo frena la guarda de periodos cerrados)."""
    _REEMPLAZOS[etiqueta] = funcion


def _texto(objeto) -> str:
    try:
        return str(objeto)
    except Exception:  # el __str__ puede leer una relacion que ya no existe
        return f"#{objeto.pk}"


class Eliminacion:
    """Estado de una eliminacion: lo ya visitado, la copia, los avisos y las tareas del final."""

    def __init__(self, usuario=None, motivo: str = MOTIVO):
        self.usuario = usuario
        self.motivo = motivo
        self.avisos: list[str] = []
        self._visitados: set[tuple[str, int]] = set()
        self._copia: dict[tuple[str, int], dict] = {}
        self._textos: dict[str, list[str]] = defaultdict(list)
        self._nombres: dict[str, str] = {}
        self._al_terminar: dict = {}
        self._desvinculados: dict[str, list[int]] = defaultdict(list)
        self.datos: dict = {}  # lo que un efecto necesita acumular hasta terminar

    def incluye(self, etiqueta: str, pk) -> bool:
        """Si ese registro ya esta dentro de esta eliminacion."""
        return (etiqueta, pk) in self._visitados

    def marcar(self, objeto) -> None:
        """Da por incluido un registro que una funcion de reemplazo borro por su cuenta."""
        self._visitados.add((objeto._meta.label, objeto.pk))

    def aviso(self, texto: str) -> None:
        if texto not in self.avisos:
            self.avisos.append(texto)

    def al_terminar(self, clave, funcion: Callable) -> None:
        """Se ejecuta una sola vez por `clave`, cuando ya se borro todo."""
        self._al_terminar.setdefault(clave, funcion)

    def anotar(self, objeto) -> None:
        """Cuenta y copia un registro que se esta borrando (antes de borrarlo, o recien borrado)."""
        etiqueta = objeto._meta.label
        clave = (etiqueta, objeto.pk)
        if clave in self._copia:
            return
        self._copia[clave] = json.loads(serializers.serialize("json", [objeto]))[0]
        self._nombres[etiqueta] = str(objeto._meta.verbose_name_plural).capitalize()
        self._textos[etiqueta].append(_texto(objeto))

    def eliminar(self, objeto) -> None:
        """Borra primero lo que depende de `objeto` y despues `objeto`."""
        etiqueta, pk = objeto._meta.label, objeto.pk
        if (etiqueta, pk) in self._visitados:
            return
        if etiqueta in PROTEGIDOS:
            raise ValidationError(
                {"detail": f"No se puede eliminar {objeto._meta.verbose_name}: {_texto(objeto)}."}
            )
        self._visitados.add((etiqueta, pk))
        if etiqueta in _REEMPLAZOS:
            _REEMPLAZOS[etiqueta](objeto, self)
            return
        for relacion in objeto._meta.get_fields(include_hidden=True):
            if not (
                relacion.auto_created
                and not relacion.concrete
                and (relacion.one_to_many or relacion.one_to_one)
            ):
                continue
            hijo = relacion.related_model
            if relacion.on_delete not in _SIGUE_LA_CASCADA or hijo._meta.auto_created:
                continue
            dependientes = hijo._base_manager.filter(**{relacion.field.name: objeto})
            if f"{hijo._meta.label}.{relacion.field.name}" in _CONSERVAN:
                self._desvincular(dependientes, relacion.field.name)
                continue
            for dependiente in dependientes:
                self.eliminar(dependiente)
        actual = type(objeto)._base_manager.filter(pk=pk).first()
        if actual is None:  # lo borro la accion de un dependiente
            return
        for funcion in (*_ANTES[CUALQUIERA], *_ANTES[etiqueta]):
            funcion(actual, self)
        self.anotar(actual)
        actual.delete()

    def _desvincular(self, registros, campo: str) -> None:
        modelo = registros.model
        ids = list(registros.values_list("pk", flat=True))
        if not ids:
            return
        modelo._base_manager.filter(pk__in=ids).update(**{campo: None})
        self._desvinculados[f"{modelo._meta.label}.{campo}"].extend(ids)
        nombre = str(modelo._meta.verbose_name_plural).lower()
        self.aviso(f"Se conservan, sin este vínculo, {len(ids)} registro(s) de {nombre}.")

    def terminar(self) -> None:
        for funcion in list(self._al_terminar.values()):
            funcion()

    def resumen(self) -> dict:
        cantidades = Counter(etiqueta for etiqueta, _ in self._copia)
        # Lo ultimo que se anota es el registro elegido: se muestra primero.
        orden = list(dict.fromkeys(etiqueta for etiqueta, _ in reversed(self._copia)))
        return {
            "total": len(self._copia),
            "registros": [
                {
                    "modelo": etiqueta,
                    "nombre": self._nombres[etiqueta],
                    "cantidad": cantidades[etiqueta],
                    "ejemplos": self._textos[etiqueta][:5],
                }
                for etiqueta in orden
            ],
            "avisos": self.avisos,
        }

    def guardar_copia(self, nombre: str) -> str:
        return guardar_copia(
            nombre, list(self._copia.values()), self.motivo, self.usuario, self._desvinculados
        )


def guardar_copia(nombre: str, objetos: list, motivo: str, usuario=None, desvinculados=None) -> str:
    """Copia JSON de lo borrado. `objetos`: instancias o ya serializados; `desvinculados`: ids de los
    registros que se conservaron sin su vinculo, por `app.Modelo.campo`."""
    if objetos and not isinstance(objetos[0], dict):
        objetos = json.loads(serializers.serialize("json", objetos))
    carpeta = Path(settings.PRIVATE_MEDIA_ROOT) / "eliminados"
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"{timezone.now():%Y%m%d%H%M%S%f}_{nombre}.json"
    quien = getattr(usuario, "user", usuario)
    ruta.write_text(
        json.dumps(
            {
                "eliminado_por": getattr(quien, "email", "") or "",
                "fecha": timezone.now().isoformat(),
                "motivo": motivo,
                "objetos": objetos,
                "desvinculados": desvinculados or {},
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return ruta.name


def _ejecutar(objeto, usuario, motivo: str) -> Eliminacion:
    eliminacion = Eliminacion(usuario, motivo)
    eliminacion.eliminar(objeto)
    eliminacion.terminar()
    return eliminacion


def vista_previa(objeto, usuario=None) -> dict:
    """Lo que borraria `eliminar_en_cascada`, sin borrar nada."""
    objeto = type(objeto)._base_manager.get(pk=objeto.pk)
    with transaction.atomic():
        resumen = _ejecutar(objeto, usuario, MOTIVO).resumen()
        transaction.set_rollback(True)
    return resumen


def eliminar_en_cascada(objeto, usuario=None, motivo: str = "") -> dict:
    """Borra `objeto` con todo lo suyo, o nada si algo falla."""
    motivo = str(motivo or "").strip() or MOTIVO
    objeto = type(objeto)._base_manager.get(pk=objeto.pk)
    nombre = f"{objeto._meta.label_lower.replace('.', '_')}_{objeto.pk}"
    with transaction.atomic():
        eliminacion = _ejecutar(objeto, usuario, motivo)
        resumen = eliminacion.resumen()
        resumen["copia"] = eliminacion.guardar_copia(nombre)
    logger.warning("Eliminacion en cascada de %s: %s registros", nombre, resumen["total"])
    return resumen
