<#
.SYNOPSIS
  Respaldo del stack Docker del ERP (base de datos + PDF de soporte y demas archivos) desde Windows.
.DESCRIPTION
  Envuelve scripts/respaldo.sh dentro de WSL (Ubuntu-24.04). Requiere el stack Docker arriba (scripts\dc ps).
  Deja <Destino>\AAAA-MM-DD_HHMMSS\{erp.dump, archivos.tar.gz, SHA256SUMS, manifest.txt}.
  Para que sirva ante la falla de un disco, -Destino debe estar en OTRO disco o en la red.
.EXAMPLE
  .\scripts\respaldo.ps1 -ProbarRestauracion
  .\scripts\respaldo.ps1 -Destino 'E:\respaldos_erp' -Dias 30
#>
param(
    # Provisional: G:\ por ahora; se cambiara a futuro (editar aqui o pasar -Destino).
    [string]$Destino = 'G:\respaldos_erp',
    [int]$Dias = 14,
    [switch]$ProbarRestauracion
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
New-Item -ItemType Directory -Force -Path $Destino | Out-Null
$wslDestino = (wsl.exe -d Ubuntu-24.04 -u root -- wslpath -a $Destino.Replace('\', '/')).Trim()
$args2 = @($wslDestino, $Dias)
if ($ProbarRestauracion) { $args2 += '--probar-restauracion' }
wsl.exe -d Ubuntu-24.04 -u root --cd $repo -- bash scripts/respaldo.sh @args2
if ($LASTEXITCODE -ne 0) { throw "El respaldo fallo (codigo $LASTEXITCODE)" }
