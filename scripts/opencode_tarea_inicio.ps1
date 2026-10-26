<#
Registra (o reemplaza) la tarea programada que levanta la UI web de OpenCode al iniciar Windows, sin sesion interactiva.
Igual que ERP-SINTEL-WSL-KeepAlive: disparador de arranque, usuario actual (S4U), sin limite de tiempo, reinicio si falla.

  powershell -File scripts\opencode_tarea_inicio.ps1            # crear/actualizar
  powershell -File scripts\opencode_tarea_inicio.ps1 -Quitar    # eliminar

La UI queda en http://127.0.0.1:4096 ; los scripts opencode_delegar.ps1 y delegar.ps1 se adjuntan a ella
(--attach) cuando detectan el puerto 4096, y la sesion de cada tarea queda visible por URL.
Requiere PowerShell como Administrador.
#>
param([switch]$Quitar, [int]$Puerto = 4096)

$ErrorActionPreference = "Stop"
$nombre = "ERP-SINTEL-OpenCode-Web"

if ($Quitar) {
    Unregister-ScheduledTask -TaskName $nombre -Confirm:$false
    "Tarea $nombre eliminada."
    return
}

$raiz = (Resolve-Path "$PSScriptRoot\..").Path
$shim = (Get-Command opencode -CommandType Application | Select-Object -First 1).Source
$exe = Join-Path (Split-Path $shim -Parent) "node_modules\opencode-ai\bin\opencode.exe"
if (-not (Test-Path $exe)) { $exe = $shim }

$accion = New-ScheduledTaskAction -Execute $exe -Argument "web --port $Puerto --hostname 127.0.0.1" -WorkingDirectory $raiz
$disparador = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERNAME" -LogonType S4U -RunLevel Highest
$config = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 5 `
    -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger $disparador -Principal $principal -Settings $config `
    -Description "UI web de OpenCode (puerto $Puerto) para el ERP SINTEL, al iniciar Windows" -Force | Out-Null
Get-ScheduledTask $nombre | Select-Object TaskName, State
