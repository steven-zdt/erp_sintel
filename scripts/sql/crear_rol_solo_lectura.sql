-- Rol de SOLO LECTURA para el servidor MCP (scripts/mcp_postgres_ro.py).
-- Ejecutar como superusuario (postgres), reemplazando la clave:
--   & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -d erp_sintel -v clave="'UNA-CLAVE-LARGA'" -f scripts\sql\crear_rol_solo_lectura.sql
-- Luego, en .claude/settings.local.json (no versionado):
--   { "env": { "ERP_MCP_PG_DSN": "postgresql://erp_readonly:UNA-CLAVE-LARGA@localhost:5432/erp_sintel" } }
-- y reiniciar Claude Code. Sin ERP_MCP_PG_DSN el servidor usa el usuario de la app (.env).

CREATE ROLE erp_readonly LOGIN PASSWORD :clave
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
    CONNECTION LIMIT 3;
ALTER ROLE erp_readonly SET default_transaction_read_only = on;
ALTER ROLE erp_readonly SET statement_timeout = '15s';

GRANT CONNECT ON DATABASE erp_sintel TO erp_readonly;
GRANT USAGE ON SCHEMA public TO erp_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO erp_readonly;
-- Tablas que creen las migraciones futuras (las crea el usuario de la app).
ALTER DEFAULT PRIVILEGES FOR ROLE erp_sintel IN SCHEMA public GRANT SELECT ON TABLES TO erp_readonly;
