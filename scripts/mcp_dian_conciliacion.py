"""
Servidor MCP de SOLO LECTURA para consultar la conciliacion DIAN del ERP (conector DIAN, Fase 6).

Herramienta de desarrollo para Claude Code, como `mcp_postgres_ro.py` (mismo venv aislado `.venv-mcp`, misma conexion
de solo lectura y mismas barreras: transaccion READ ONLY siempre revertida, statement_timeout y tope de filas). A
diferencia de aquel, NO recibe SQL: cada herramienta ejecuta una consulta fija y parametrizada sobre las tablas de la
conciliacion y sus propuestas. No hay ninguna herramienta que escriba, apruebe o aplique: eso solo se hace en el ERP,
con su API, sus roles y su bitacora.

Que NO expone: contrasenas, buzones, credenciales de la DIAN ni correos de usuarios (de las propuestas solo se ven
estados, motivos y fechas, no quien las creo o resolvio).

Conexion: la de `mcp_postgres_ro` (ERP_MCP_PG_DSN con el rol erp_readonly, o DATABASE_* del .env).
"""

from __future__ import annotations

import uuid as uuid_module
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp_postgres_ro import MAX_FILAS, _ejecutar

ESTADOS_LINEA = ("CONCILIADO", "POR_REVISAR", "CONFLICTO", "SIN_COBERTURA")
ESTADOS_PROPUESTA = ("PENDIENTE", "APROBADA", "RECHAZADA", "CANCELADA", "APLICADA")

server = MCPServer(
    name="erp-dian-conciliacion",
    instructions=(
        "Consulta de SOLO LECTURA de la conciliacion DIAN del ERP SINTEL: conciliaciones, lineas, "
        "propuestas de correccion y su bitacora. No puede aprobar ni aplicar nada: eso se hace en el ERP "
        "(pestana Conciliacion con la DIAN del modulo DIAN). Empiece por pendientes_de_revision."
    ),
)


def _uuid(valor: str) -> str:
    try:
        return str(uuid_module.UUID(str(valor)))
    except ValueError as exc:
        raise ValueError("El identificador no es un uuid valido.") from exc


def _elegir(valor: str | None, permitidos: tuple[str, ...], nombre: str) -> str | None:
    if valor in (None, ""):
        return None
    valor = str(valor).upper()
    if valor not in permitidos:
        raise ValueError(f"{nombre} desconocido: use uno de {', '.join(permitidos)}.")
    return valor


def _limite(valor: int, tope: int = MAX_FILAS) -> int:
    return max(1, min(int(valor), tope))


@server.tool(
    description=(
        "Lo que espera una decision: lineas por revisar o en conflicto sin propuesta viva, propuestas "
        "pendientes de aprobacion y propuestas aprobadas sin aplicar."
    )
)
def pendientes_de_revision() -> dict[str, Any]:
    return _ejecutar(
        "SELECT "
        "(SELECT count(*) FROM facturas_conciliaciondianlinea l "
        " WHERE l.estado IN ('POR_REVISAR', 'CONFLICTO') AND NOT EXISTS ("
        "   SELECT 1 FROM facturas_propuestacorreccion p WHERE p.linea_id = l.id "
        "   AND p.estado IN ('PENDIENTE', 'APROBADA', 'APLICADA'))) AS lineas_sin_propuesta, "
        "(SELECT count(*) FROM facturas_propuestacorreccion WHERE estado = 'PENDIENTE') "
        "  AS propuestas_pendientes_de_aprobar, "
        "(SELECT count(*) FROM facturas_propuestacorreccion WHERE estado = 'APROBADA') "
        "  AS propuestas_aprobadas_sin_aplicar",
        limite=1,
    )


@server.tool(
    description="Ultimas conciliaciones con su alcance (cobertura, periodo) y conteos por estado."
)
def resumen_conciliaciones(limite: int = 10) -> dict[str, Any]:
    return _ejecutar(
        "SELECT c.uuid, c.created_at, c.cobertura, c.periodo_inicio, c.periodo_fin, c.estado, "
        "c.tolerancia_documento, c.conteos, c.avisos, b.filename AS archivo "
        "FROM facturas_conciliaciondian c JOIN facturas_import_batch b ON b.id = c.batch_id "
        "ORDER BY c.created_at DESC LIMIT %s",
        (_limite(limite, 100),),
        limite=100,
    )


@server.tool(
    description=(
        "Lineas de una conciliacion (identidad, regla, estado, diferencias, estado contable y propuesta). "
        "Filtro opcional por estado: CONCILIADO, POR_REVISAR, CONFLICTO o SIN_COBERTURA."
    )
)
def lineas_conciliacion(
    conciliacion_uuid: str, estado: str | None = None, limite: int = 100
) -> dict[str, Any]:
    estado = _elegir(estado, ESTADOS_LINEA, "Estado")
    filtro = "AND l.estado = %s" if estado else ""
    params: tuple = (_uuid(conciliacion_uuid), *((estado,) if estado else ()), _limite(limite))
    return _ejecutar(
        "SELECT l.uuid, l.regla, l.estado, l.naturaleza, l.identidad, l.mensaje, l.contabilidad, "
        "l.diferencias, l.valores_fuente, l.valores_erp, f.numero AS factura_erp, r.row_number AS fila, "
        "(SELECT p.estado FROM facturas_propuestacorreccion p WHERE p.linea_id = l.id "
        "  ORDER BY p.id DESC LIMIT 1) AS propuesta "
        "FROM facturas_conciliaciondianlinea l "
        "JOIN facturas_conciliaciondian c ON c.id = l.conciliacion_id "
        "LEFT JOIN facturas_factura f ON f.id = l.factura_id "
        "LEFT JOIN facturas_import_row r ON r.id = l.fila_id "
        f"WHERE c.uuid = %s {filtro} ORDER BY l.id LIMIT %s",
        params,
    )


@server.tool(
    description=(
        "Propuestas de correccion (tipo, estado, motivo, valores propuestos, resultado). Filtro opcional por "
        "estado: PENDIENTE, APROBADA, RECHAZADA, CANCELADA o APLICADA."
    )
)
def propuestas_dian(estado: str | None = None, limite: int = 50) -> dict[str, Any]:
    estado = _elegir(estado, ESTADOS_PROPUESTA, "Estado")
    filtro = "WHERE p.estado = %s" if estado else ""
    params: tuple = (*((estado,) if estado else ()), _limite(limite))
    return _ejecutar(
        "SELECT p.uuid, p.created_at, p.tipo, p.estado, p.motivo, p.valores_actuales, "
        "p.valores_propuestos, p.advertencias, p.resuelta_en, p.motivo_resolucion, p.resultado, "
        "l.uuid AS linea_uuid, l.identidad "
        "FROM facturas_propuestacorreccion p JOIN facturas_conciliaciondianlinea l ON l.id = p.linea_id "
        f"{filtro} ORDER BY p.created_at DESC LIMIT %s",
        params,
    )


@server.tool(
    description="Una propuesta con su evidencia y su bitacora (acciones, estados y fechas; sin usuarios)."
)
def detalle_propuesta(propuesta_uuid: str) -> dict[str, Any]:
    uid = _uuid(propuesta_uuid)
    propuesta = _ejecutar(
        "SELECT p.uuid, p.created_at, p.tipo, p.estado, p.motivo, p.valores_actuales, p.valores_propuestos, "
        "p.evidencia, p.advertencias, p.resuelta_en, p.motivo_resolucion, p.resultado "
        "FROM facturas_propuestacorreccion p WHERE p.uuid = %s",
        (uid,),
        limite=1,
    )
    eventos = _ejecutar(
        "SELECT e.created_at, e.accion, e.estado_anterior, e.estado_posterior, e.detalle "
        "FROM facturas_propuestacorreccionevento e "
        "JOIN facturas_propuestacorreccion p ON p.id = e.propuesta_id WHERE p.uuid = %s ORDER BY e.id",
        (uid,),
        limite=200,
    )
    return {"propuesta": propuesta, "bitacora": eventos}


if __name__ == "__main__":
    server.run("stdio")
