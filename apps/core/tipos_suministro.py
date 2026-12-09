"""
Tipos de suministro: vocabulario UNICO para decir que le compra el ERP a un proveedor.

Son las mismas categorias del presupuesto de Proyectos (`ItemPresupuestoProyecto.Categoria`), que ya es el destino
oficial del mapa de cotizaciones (PRODUCTO -> EQUIPOS, MATERIAL -> MATERIALES, SERVICIO -> MANO_OBRA), asi un
item de cotizacion, de planeacion o de solicitud de compra se compara con el proveedor sin traducciones. Un test verifica que
no se separen. Vive en `core` para que Proveedores, Compras y Proyectos lo usen sin depender entre si.
"""

import re

MATERIALES = "MATERIALES"
EQUIPOS = "EQUIPOS"
MANO_OBRA = "MANO_OBRA"
OTROS = "OTROS"

TIPOS_SUMINISTRO = (
    (MATERIALES, "Materiales"),
    (EQUIPOS, "Equipos"),
    (MANO_OBRA, "Mano de obra"),
    (OTROS, "Otros / viáticos"),
)
CODIGOS_SUMINISTRO = tuple(codigo for codigo, _ in TIPOS_SUMINISTRO)


def normalizar_tipos_suministro(valor) -> list[str]:
    """Lista sin repetidos y en el orden del catalogo. Lanza ValueError con el codigo desconocido."""
    if valor in (None, ""):
        return []
    if isinstance(valor, str):
        valor = [parte.strip() for parte in valor.split(",") if parte.strip()]
    if not isinstance(valor, (list, tuple, set)):
        raise ValueError("Debe ser una lista de tipos de suministro.")
    pedidos = {str(v).strip().upper() for v in valor if str(v).strip()}
    desconocidos = sorted(pedidos - set(CODIGOS_SUMINISTRO))
    if desconocidos:
        raise ValueError(f"Tipo de suministro desconocido: {', '.join(desconocidos)}.")
    return [c for c in CODIGOS_SUMINISTRO if c in pedidos]


def leer_tipos_suministro(texto) -> list[str]:
    """Celda de un archivo: codigos o nombres separados por coma, punto y coma o «|». ValueError si no existe."""
    por_nombre = {nombre.upper(): codigo for codigo, nombre in TIPOS_SUMINISTRO}
    partes = [p.strip().upper() for p in re.split(r"[,;|]", str(texto or "")) if p.strip()]
    return normalizar_tipos_suministro([por_nombre.get(p, p) for p in partes])


def nombres_suministro(codigos) -> str:
    nombres = dict(TIPOS_SUMINISTRO)
    return " | ".join(nombres.get(c, c) for c in (codigos or []))


COINCIDE = "COINCIDE"
NO_DECLARA = "NO_DECLARA"
SIN_CLASIFICAR = "SIN_CLASIFICAR"


def evaluar_suministro(categoria: str | None, tipos_proveedor) -> str | None:
    """¿El proveedor declara suministrar esta categoria? None si el item no tiene categoria.

    COINCIDE: la declara. NO_DECLARA: tiene tipos pero no incluyen esta. SIN_CLASIFICAR: no declaro ninguno
    (no se infiere). Es un AVISO: nunca bloquea (decision del usuario 2026-12-06)."""
    if not categoria:
        return None
    tipos = list(tipos_proveedor or [])
    if not tipos:
        return SIN_CLASIFICAR
    return COINCIDE if categoria in tipos else NO_DECLARA


ETIQUETA_SUMINISTRO = {
    NO_DECLARA: "El proveedor no declara suministrar este tipo",
    SIN_CLASIFICAR: "El proveedor aún no tiene tipo de suministro clasificado",
}
