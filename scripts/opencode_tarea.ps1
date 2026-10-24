<#
Lanza una tarea larga de OpenCode en modo headless y deja solo el informe en reportes\opencode\.

  .\scripts\opencode_tarea.ps1 -Tarea auditar   -Objetivo "apps/clientes"
  .\scripts\opencode_tarea.ps1 -Tarea prueba-ui -Objetivo "clientes lista y offcanvas"
  .\scripts\opencode_tarea.ps1 -Tarea auditar-cotizaciones -Objetivo "todas"

Requiere credencial de proveedor configurada en OpenCode (opencode auth login).
Salida: reportes\opencode\AAAA-MM-DD_<tarea>_<objetivo>.md (informe) y .log (traza de la corrida).
Al terminar compara `git status` antes/despues: si la corrida cambio algo del proyecto, lo avisa
y sale con codigo 3 (los agentes de informe nunca deben editar el codigo).
#>
param(
    [Parameter(Mandatory)][ValidateSet("auditar", "prueba-ui", "auditar-cotizaciones")][string]$Tarea,
    [Parameter(Mandatory)][string]$Objetivo,
    [string]$Modelo
)

$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $PSScriptRoot
$destino = Join-Path $raiz "reportes\opencode"
New-Item -ItemType Directory -Force $destino | Out-Null

$slug = ($Objetivo -replace "[^A-Za-z0-9]+", "-").Trim("-").ToLower()
if ($slug.Length -gt 40) { $slug = $slug.Substring(0, 40) }
$base = Join-Path $destino ("{0}_{1}_{2}" -f (Get-Date -Format "yyyy-MM-dd"), $Tarea, $slug)
$log = "$base.log"

$argumentos = @("run", "--command", $Tarea, "--title", "$Tarea $Objetivo", "--dir", $raiz)
if ($Modelo) { $argumentos += @("-m", $Modelo) }
$argumentos += $Objetivo

Push-Location $raiz
try {
    $antes = (git status --porcelain) -join "`n"
    & opencode @argumentos *> $log
    $codigo = $LASTEXITCODE
    $despues = (git status --porcelain) -join "`n"

    "opencode termino con codigo $codigo; traza en $log"
    Get-ChildItem $destino -Filter "*.md" | Sort-Object LastWriteTime -Descending |
        Select-Object -First 1 | ForEach-Object { "informe: $($_.FullName)" }

    if ($antes -ne $despues) {
        "ALERTA: la corrida cambio archivos del proyecto (revisar con git status / git diff):"
        git status --porcelain
        exit 3
    }
    "git sin cambios: el proyecto no fue modificado."
}
finally { Pop-Location }
