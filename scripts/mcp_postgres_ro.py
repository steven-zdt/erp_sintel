"""
Servidor MCP de SOLO LECTURA sobre la BD PostgreSQL del ERP (stdio).

Se registra en .mcp.json y corre con el venv aislado .venv-mcp (SDK oficial `mcp` 2.x +
psycopg); no importa Django ni el codigo del ERP.

Conexion (en orden):
1. ERP_MCP_PG_DSN (recomendado: rol erp_readonly, ver scripts/sql/crear_rol_solo_lectura.sql;
   se define en .claude/settings.local.json -> "env", que no se versiona).
2. Si no esta: DATABASE_* del .env del proyecto (mismo usuario de la app).

Barreras de solo lectura (aunque el rol tuviera permisos de escritura):
- solo una sentencia, que empiece por SELECT, WITH, EXPLAIN, SHOW, TABLE o VALUES;
  EXPLAIN ANALYZE no (ejecuta la consulta); funciones administrativas con efectos
  (pg_terminate_backend, pg_sleep, lo_*, dblink, set_config, ...) bloqueadas;
- conexion con default_transaction_read_only=on y transaccion READ ONLY que siempre
  se revierte;
- statement_timeout (ERP_MCP_PG_TIMEOUT_MS, 15 s) y tope de filas devueltas.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import psycopg
from mcp.server.mcpserver import MCPServer

RAIZ = Path(__file__).resolve().parents[1]
MAX_FILAS = int(os.environ.get("ERP_MCP_PG_MAX_ROWS", "500"))
TIMEOUT_MS = int(os.environ.get("ERP_MCP_PG_TIMEOUT_MS", "15000"))
_PERMITIDAS = re.compile(r"^\s*(select|with|explain|show|table|values)\b", re.IGNORECASE)
_ANALYZE = re.compile(r"^\s*explain\s*(\(([^)]*\banalyze\b[^)]*)\)|\banalyze\b)", re.IGNORECASE)
# Funciones con efectos que una transaccion READ ONLY no detiene (p. ej. con el mismo
# usuario de la app, pg_terminate_backend cortaria las conexiones del ERP).
_FUNCIONES_PROHIBIDAS = re.compile(
    r"\b(pg_terminate_backend|pg_cancel_backend|pg_signal_backend|pg_reload_conf|"
    r"pg_rotate_logfile|pg_promote|pg_switch_wal|pg_create_restore_point|"
    r"pg_advisory\w*|lo_import|lo_export|lo_unlink|dblink\w*|pg_sleep\w*|"
    r"pg_read_file|pg_read_binary_file|pg_ls_dir|pg_stat_file|set_config)\s*\(",
    re.IGNORECASE,
)


def _leer_env() -> dict[str, str]:
    datos: dict[str, str] = {}
    archivo = RAIZ / ".env"
    if archivo.exists():
        for linea in archivo.read_text(encoding="utf-8-sig").splitlines():
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                clave, valor = linea.split("=", 1)
                datos[clave.strip()] = valor.strip().strip('"').strip("'")
    return datos


def _dsn() -> str:
    if os.environ.get("ERP_MCP_PG_DSN"):
        return os.environ["ERP_MCP_PG_DSN"]
    env = {**_leer_env(), **os.environ}
    return psycopg.conninfo.make_conninfo(
        host=env.get("DATABASE_HOST", "localhost"),
        port=env.get("DATABASE_PORT", "5432"),
        dbname=env.get("DATABASE_NAME", "erp_sintel"),
        user=env.get("DATABASE_USER", "erp_sintel"),
        password=env.get("DATABASE_PASSWORD", ""),
    )


def _validar(sql: str) -> str:
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise ValueError("Consulta vacia.")
    if ";" in sql:
        raise ValueError("Solo se permite una sentencia (sin ';' intermedios).")
    if not _PERMITIDAS.match(sql):
        raise ValueError("Solo lectura: use SELECT, WITH, EXPLAIN, SHOW, TABLE o VALUES.")
    if _ANALYZE.match(sql):
        raise ValueError("EXPLAIN ANALYZE ejecuta la consulta: use EXPLAIN sin ANALYZE.")
    prohibida = _FUNCIONES_PROHIBIDAS.search(sql)
    if prohibida:
        raise ValueError(f"Funcion no permitida en este servidor: {prohibida.group(1)}().")
    return sql


def _ejecutar(sql: str, params: tuple | None = None, limite: int = MAX_FILAS) -> dict[str, Any]:
    with psycopg.connect(
        _dsn(),
        options=f"-c default_transaction_read_only=on -c statement_timeout={TIMEOUT_MS}",
        connect_timeout=5,
    ) as conn:
        conn.read_only = True
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                columnas = [d.name for d in cur.description] if cur.description else []
                filas = cur.fetchmany(limite + 1) if cur.description else []
        finally:
            conn.rollback()
    truncado = len(filas) > limite
    return {
        "columnas": columnas,
        "filas": [[_serializable(v) for v in fila] for fila in filas[:limite]],
        "total_devuelto": min(len(filas), limite),
        "truncado": truncado,
    }


def _serializable(valor: Any) -> Any:
    if valor is None or isinstance(valor, (bool, int, float, str)):
        return valor
    return str(valor)


server = MCPServer(
    name="erp-postgres-ro",
    instructions=(
        "Acceso de SOLO LECTURA a la BD PostgreSQL del ERP SINTEL (dev). Use listar_tablas y "
        "describir_tabla para orientarse y consultar para SELECT. Nunca intenta escribir."
    ),
)


@server.tool(description="Lista las tablas de un esquema con su numero estimado de filas.")
def listar_tablas(esquema: str = "public") -> dict[str, Any]:
    return _ejecutar(
        "SELECT c.relname AS tabla, c.reltuples::bigint AS filas_estimadas "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind IN ('r', 'p') ORDER BY c.relname",
        (esquema,),
        limite=2000,
    )


@server.tool(description="Columnas, tipos, nulabilidad e indices de una tabla.")
def describir_tabla(tabla: str, esquema: str = "public") -> dict[str, Any]:
    columnas = _ejecutar(
        "SELECT column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_schema = %s AND table_name = %s "
        "ORDER BY ordinal_position",
        (esquema, tabla),
        limite=1000,
    )
    indices = _ejecutar(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = %s AND tablename = %s",
        (esquema, tabla),
        limite=200,
    )
    return {"columnas": columnas, "indices": indices}


@server.tool(
    description=(
        "Ejecuta UNA consulta de solo lectura (SELECT/WITH/EXPLAIN/SHOW/TABLE/VALUES) y "
        f"devuelve hasta `limite` filas (maximo {MAX_FILAS})."
    )
)
def consultar(sql: str, limite: int = 100) -> dict[str, Any]:
    return _ejecutar(_validar(sql), limite=max(1, min(limite, MAX_FILAS)))


@server.tool(description="Plan de ejecucion (EXPLAIN, sin ejecutar la consulta) de un SELECT.")
def explicar(sql: str) -> dict[str, Any]:
    consulta = _validar(sql)
    if not re.match(r"^\s*(select|with|table|values)\b", consulta, re.IGNORECASE):
        raise ValueError("explicar() recibe un SELECT/WITH, no un EXPLAIN.")
    return _ejecutar(f"EXPLAIN (FORMAT TEXT) {consulta}", limite=500)


if __name__ == "__main__":
    server.run("stdio")
