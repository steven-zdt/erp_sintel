"""Registro de conectores disponibles (analogo al de handlers de document_intake)."""

from __future__ import annotations

from services.conectores.contracts import ConectorFuente


class RegistroConectores:
    def __init__(self) -> None:
        self._conectores: dict[str, ConectorFuente] = {}

    def registrar(self, conector: ConectorFuente) -> None:
        if not isinstance(conector, ConectorFuente):
            raise TypeError("El objeto no cumple el contrato ConectorFuente.")
        if conector.solo_lectura is not True:
            raise ValueError(f"El conector {conector.codigo!r} debe ser de solo lectura.")
        if conector.codigo in self._conectores:
            raise ValueError(f"Ya hay un conector registrado con el codigo {conector.codigo!r}.")
        self._conectores[conector.codigo] = conector

    def obtener(self, codigo: str) -> ConectorFuente | None:
        return self._conectores.get(codigo)

    def listar(self) -> list[dict[str, object]]:
        """Resumen para el tablero de estado de conectores (sin credenciales ni rutas)."""
        filas = []
        for c in self._conectores.values():
            listo, motivo = c.disponible()
            filas.append(
                {
                    "codigo": c.codigo,
                    "nombre": c.nombre,
                    "mecanismo": c.mecanismo.value,
                    "estado_verificacion": c.estado_verificacion.value,
                    "requiere_accion_humana": c.requiere_accion_humana,
                    "disponible": listo,
                    "motivo": motivo,
                }
            )
        return filas


registro = RegistroConectores()
