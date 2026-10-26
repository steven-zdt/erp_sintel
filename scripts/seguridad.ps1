<#
Escaneo de seguridad periodico (solo lectura): bandit sobre el codigo y pip-audit sobre las dependencias.

  powershell -File scripts\seguridad.ps1              # bandit (severidad media o mayor) + pip-audit del lock
  powershell -File scripts\seguridad.ps1 -SoloCodigo  # sin pip-audit (no necesita red)

Safety no se usa: exige cuenta y su base no cubre Python 3.15; pip-audit consulta PyPI/OSV con el lock real.
Codigos de salida: 0 sin hallazgos | 1 hallazgos (revisar y decidir; no se corrige nada solo).
#>
param([switch]$SoloCodigo)

$raiz = Split-Path -Parent $PSScriptRoot
$py = Join-Path $raiz ".venv\Scripts\python.exe"
$fallos = 0

"== bandit (apps y services, sin tests ni migraciones, severidad media o mayor)"
& $py -m bandit -r (Join-Path $raiz "apps") (Join-Path $raiz "services") -ll -q -x "*/tests/*,*/migrations/*"
if ($LASTEXITCODE -ne 0) { $fallos++ }

if (-not $SoloCodigo) {
    "== pip-audit (requirements\lock-py315.txt)"
    & $py -m pip_audit -r (Join-Path $raiz "requirements\lock-py315.txt") --progress-spinner off
    if ($LASTEXITCODE -ne 0) { $fallos++ }
}
if ($fallos) { "HALLAZGOS: $fallos escaneo(s) con resultados" ; exit 1 }
"OK: sin hallazgos"
