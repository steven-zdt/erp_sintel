<#
Pipeline de delegacion Claude Code -> OpenCode (orquestador -> trabajador).

Claude Code redacta el prompt; este script lo entrega a OpenCode (agente `delegado`, modelo
gratuito por defecto), espera, recoge el resultado en una carpeta por tarea y verifica que el
proyecto no haya sido modificado. Claude Code revisa despues la carpeta (y la sesion en la UI).

  .\scripts\opencode_delegar.ps1 -Prompt "Lista los viewsets de apps/ventas sin ServiceErrorMixin"
  .\scripts\opencode_delegar.ps1 -PromptFile C:\ruta\prompt.md -Id auditoria-ventas
  .\scripts\opencode_delegar.ps1 -Prompt "..." -Modelo anthropic/claude-sonnet-5-5   # datos sensibles

Carpeta: reportes\opencode\tareas\<id>\  (ignorada por git)
  prompt.md      prompt enviado
  resultado.md   lo que escribe el trabajador (entregable principal)
  respuesta.md   texto final de la sesion
  eventos.jsonl  traza completa (--format json)
  meta.json      estado, modelo, duracion, sesion, URL en la UI, git_limpio
Codigos de salida: 0 ok | 1 fallo de opencode | 3 el proyecto cambio (alerta).
#>
param(
    [string]$Prompt,
    [string]$PromptFile,
    [string]$Id = (Get-Date -Format "yyyyMMdd-HHmmss"),
    [string]$Agente = "delegado",
    [string]$Modelo = "opencode/big-pickle",
    [string]$Servidor = "http://127.0.0.1:4096"
)

$ErrorActionPreference = "Stop"
if (-not $Prompt -and -not $PromptFile) { throw "Indica -Prompt o -PromptFile." }
if ($Id -notmatch "^[A-Za-z0-9._-]+$") { throw "Id invalido: use letras, numeros, . _ -" }

$raiz = Split-Path -Parent $PSScriptRoot
$rel = "reportes/opencode/tareas/$Id"
$carpeta = Join-Path $raiz ($rel -replace "/", "\")
New-Item -ItemType Directory -Force $carpeta | Out-Null

$texto = if ($PromptFile) { Get-Content -Raw -Encoding utf8 $PromptFile } else { $Prompt }
$texto += "`n`n---`nCarpeta de la tarea: $rel/ . Escribe ahi resultado.md (y solo ahi)."
$promptPath = Join-Path $carpeta "prompt.md"
[IO.File]::WriteAllText($promptPath, $texto, (New-Object Text.UTF8Encoding($false)))

# Si la UI web esta corriendo, la sesion se adjunta a ella y queda visible por URL.
$adjuntar = $null -ne (Get-NetTCPConnection -LocalPort 4096 -State Listen -ErrorAction SilentlyContinue)

$argumentos = @("run", "--agent", $Agente, "-m", $Modelo, "--format", "json",
    "--title", "delegado $Id", "--dir", $raiz, "--file", $promptPath)
if ($adjuntar) { $argumentos += @("--attach", $Servidor) }
$argumentos += "Ejecuta la tarea descrita en el archivo adjunto prompt.md."

$eventos = Join-Path $carpeta "eventos.jsonl"
Push-Location $raiz
try {
    $antes = (git status --porcelain) -join "`n"
    $inicio = Get-Date
    & opencode @argumentos 2>(Join-Path $carpeta "errores.log") | Out-File -Encoding utf8 $eventos
    $codigo = $LASTEXITCODE
    $fin = Get-Date
    $despues = (git status --porcelain) -join "`n"
}
finally { Pop-Location }

# Extrae sesion y texto final de los eventos JSON (una linea por evento).
$sesion = $null
$partes = New-Object System.Collections.Generic.List[string]
foreach ($linea in Get-Content -Encoding utf8 $eventos) {
    if (-not $linea.Trim().StartsWith("{")) { continue }
    try { $ev = $linea | ConvertFrom-Json } catch { continue }
    if (-not $sesion) {
        if ($ev.sessionID) { $sesion = $ev.sessionID }
        elseif ($ev.part.sessionID) { $sesion = $ev.part.sessionID }
    }
    if ($ev.type -eq "text" -and $ev.part.text) { $partes.Add($ev.part.text) }
}
[IO.File]::WriteAllText((Join-Path $carpeta "respuesta.md"), ($partes -join "`n`n"),
    (New-Object Text.UTF8Encoding($false)))

$url = $null
if ($adjuntar -and $sesion) {
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($raiz)).TrimEnd("=").Replace("+", "-").Replace("/", "_")
    $url = "$Servidor/$b64/session/$sesion"
}

$gitLimpio = $antes -eq $despues
$meta = [ordered]@{
    id         = $Id
    agente     = $Agente
    modelo     = $Modelo
    inicio     = $inicio.ToString("s")
    segundos   = [int]($fin - $inicio).TotalSeconds
    codigo     = $codigo
    sesion     = $sesion
    url        = $url
    git_limpio = $gitLimpio
    resultado  = Test-Path (Join-Path $carpeta "resultado.md")
    archivos   = @(Get-ChildItem $carpeta -File | ForEach-Object Name)
}
$meta | ConvertTo-Json | Set-Content -Encoding utf8 (Join-Path $carpeta "meta.json")
$meta | ConvertTo-Json

if (-not $gitLimpio) {
    "ALERTA: la tarea cambio archivos del proyecto:"
    git -C $raiz status --porcelain
    exit 3
}
if ($codigo -ne 0 -or -not $sesion) {
    "FALLO: opencode no abrio sesion o devolvio error. Ver errores.log:"
    Get-Content (Join-Path $carpeta "errores.log") -Tail 10
    exit 1
}
