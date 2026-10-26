#!/usr/bin/env bash
# Respaldo del stack Docker del ERP: base de datos (pg_dump -Fc) + volumenes media_private (PDF de soporte, documentos
# sensibles) y media. Corre DENTRO de WSL desde la raiz del repo; desde Windows usar scripts\respaldo.ps1.
#
#   scripts/respaldo.sh <carpeta_destino> [dias_de_retencion=14] [--probar-restauracion]
#
# Crea <destino>/AAAA-MM-DD_HHMMSS/{erp.dump, archivos.tar.gz, SHA256SUMS, manifest.txt}, verifica que ambos archivos
# se puedan leer (pg_restore -l, tar -t), opcionalmente restaura el dump en una BD temporal para comprobar que sirve, y
# borra los respaldos con mas de <dias> dias. Nunca toca la BD ni los volumenes del stack (solo lectura).
set -euo pipefail

DEST="${1:?uso: respaldo.sh <carpeta_destino> [dias] [--probar-restauracion]}"
DIAS="${2:-14}"
PROBAR=0
for a in "$@"; do [ "$a" = "--probar-restauracion" ] && PROBAR=1; done

FILES=(-f docker-compose.yaml)
[ -z "${DC_PROD:-}" ] && FILES+=(-f docker-compose.dev.yaml)
dc() { docker compose "${FILES[@]}" "$@"; }

SELLO="$(date +%Y-%m-%d_%H%M%S)"
CARPETA="$DEST/$SELLO"
mkdir -p "$CARPETA"
echo "== Respaldo $SELLO -> $CARPETA"

echo "-- base de datos"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$CARPETA/erp.dump"

echo "-- archivos (media_private + media)"
dc exec -T web sh -c 'cd /app && tar -czf - media_private media' > "$CARPETA/archivos.tar.gz"

echo "-- verificacion"
dc exec -T db pg_restore -l < "$CARPETA/erp.dump" > /dev/null
tar -tzf "$CARPETA/archivos.tar.gz" > "$CARPETA/.lista_archivos"
N_PDF=$(grep -c '^media_private/rut/.*\.pdf$' "$CARPETA/.lista_archivos" || true)
N_ARCH=$(grep -vc '/$' "$CARPETA/.lista_archivos" || true)
rm -f "$CARPETA/.lista_archivos"

if [ "$PROBAR" = 1 ]; then
  echo "-- prueba de restauracion (BD temporal erp_restore_test)"
  dc exec -T db sh -c 'dropdb -U "$POSTGRES_USER" --if-exists erp_restore_test 2>/dev/null; createdb -U "$POSTGRES_USER" erp_restore_test'
  dc exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d erp_restore_test --no-owner' < "$CARPETA/erp.dump"
  # El SQL va por stdin: dentro de sh -c, un "$$" se expandiria al PID del shell.
  TABLAS=$(echo "select count(*) from information_schema.tables where table_schema = 'public'" | dc exec -T db sh -c 'psql -U "$POSTGRES_USER" -d erp_restore_test -tA')
  FILAS=$(echo "select count(*) from empresa_empresa" | dc exec -T db sh -c 'psql -U "$POSTGRES_USER" -d erp_restore_test -tA')
  dc exec -T db sh -c 'dropdb -U "$POSTGRES_USER" erp_restore_test'
  echo "   restauracion OK: $TABLAS tablas, $FILAS empresa(s)"
fi

(cd "$CARPETA" && sha256sum erp.dump archivos.tar.gz > SHA256SUMS)
{
  echo "fecha: $SELLO"
  echo "erp.dump: $(stat -c %s "$CARPETA/erp.dump") bytes"
  echo "archivos.tar.gz: $(stat -c %s "$CARPETA/archivos.tar.gz") bytes, $N_ARCH archivos, $N_PDF PDF de RUT"
  [ "$PROBAR" = 1 ] && echo "restauracion de prueba: OK ($TABLAS tablas)"
} > "$CARPETA/manifest.txt"
cat "$CARPETA/manifest.txt"

echo "-- retencion: borrando respaldos con mas de $DIAS dias"
find "$DEST" -mindepth 1 -maxdepth 1 -type d -name '20??-??-??_??????' -mtime "+$DIAS" -print -exec rm -rf {} +
echo "== Respaldo terminado: $CARPETA"
