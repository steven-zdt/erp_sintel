<#
Lanza una tarea larga de OpenCode en modo headless y deja solo el informe en reportes\opencode\.

  .\scripts\opencode_tarea.ps1 -Tarea auditar   -Objetivo "apps/clientes"
  .\scripts\opencode_tarea.ps1 -Tarea prueba-ui -Objetivo "clientes lista y offcanvas"
  .\scripts\opencode_tarea.ps1 -Tarea auditar-cotizaciones -Objetivo "todas"

Salto de modelo: si uno agota su cuota o se cuelga, pasa al siguiente de -Modelos (por defecto los gratuitos; ver
opencode_modelos.ps1). Codigo 4 = cuota agotada en todos. Requiere credencial configurada en OpenCode (opencode auth login).
Salida: reportes\opencode\AAAA-MM-DD_<tarea>_<objetivo>.md (informe) y .log (traza de la corrida).
Al terminar compara `git status` antes/despues: si la corrida cambio algo del proyecto, lo avisa
y sale con codigo 3 (los agentes de informe nunca deben editar el codigo).
#>
param(
    [Parameter(Mandatory)][ValidateSet("auditar", "prueba-ui", "auditar-cotizaciones")][string]$Tarea,
    [Parameter(Mandatory)][string]$Objetivo,
    [string[]]$Modelos
)

$ErrorActionPreference = "Stop"
. "$PSScriptRoot\opencode_modelos.ps1"
if (-not $Modelos) { $Modelos = $script:ModelosGratuitos }
$Modelos = @($Modelos | ForEach-Object { $_ -split "," } | Where-Object { $_ })
$raiz = Split-Path -Parent $PSScriptRoot
$destino = Join-Path $raiz "reportes\opencode"
New-Item -ItemType Directory -Force $destino | Out-Null

$slug = ($Objetivo -replace "[^A-Za-z0-9]+", "-").Trim("-").ToLower()
if ($slug.Length -gt 40) { $slug = $slug.Substring(0, 40) }
$base = Join-Path $destino ("{0}_{1}_{2}" -f (Get-Date -Format "yyyy-MM-dd"), $Tarea, $slug)
$log = "$base.log"

$argumentos = @("run", "--command", $Tarea, "--format", "json", "--title", "$Tarea $Objetivo", "--dir", $raiz)
$trazas = "$base.trazas"
New-Item -ItemType Directory -Force $trazas | Out-Null

Push-Location $raiz
try {
    $antes = (git status --porcelain) -join "`n"
    $r = Invoke-OpencodeConFallback -Raiz $raiz -Carpeta $trazas -Modelos $Modelos -ArgsBase $argumentos -Mensaje $Objetivo
    $codigo = $r.Codigo
    $r.Intentos | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 $log
    $despues = (git status --porcelain) -join "`n"

    "opencode termino con codigo $codigo (modelo: $($r.Modelo)); intentos en $log, traza en $trazas"
    if ($r.CuotaAgotada) { "CUOTA AGOTADA: todos los modelos alcanzaron su limite. Reintentar mas tarde."; exit 4 }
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
