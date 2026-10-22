<#
Prepara Docker (contenedores Linux) en este Windows Server via WSL2 y verifica el stack.
Docker Desktop no tiene soporte en Windows Server: se usa docker-ce dentro de Ubuntu en WSL.

Requisitos (una vez): VT-x en BIOS, rol Hyper-V + VirtualMachinePlatform y reinicio.

Uso (desde la raiz del proyecto):
    powershell -File scripts\wsl_docker.ps1               # instala si falta + verifica (prod)
    powershell -File scripts\wsl_docker.ps1 -Dev          # verifica el override de dev
    powershell -File scripts\wsl_docker.ps1 -SoloInstalar
#>
param([switch]$Dev, [switch]$SoloInstalar, [string]$Distro = "Ubuntu-24.04")

$ErrorActionPreference = "Stop"
$env:WSL_UTF8 = "1"

if (-not (Get-CimInstance Win32_ComputerSystem).HypervisorPresent) {
    throw "El hipervisor no esta cargado: falta reiniciar tras instalar Hyper-V (o VT-x apagado en BIOS)."
}

$instaladas = (wsl.exe --list --quiet) -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ }
if ($instaladas -notcontains $Distro) {
    wsl.exe --install -d $Distro --no-launch
    if ($LASTEXITCODE -ne 0) { throw "wsl --install fallo ($LASTEXITCODE)" }
}

$raiz = (Resolve-Path "$PSScriptRoot\..").Path
$raizWsl = (wsl.exe -d $Distro -u root -- wslpath -a ($raiz -replace '\\', '/')).Trim()

wsl.exe -d $Distro -u root -- bash "$raizWsl/scripts/wsl/instalar_docker.sh"
if ($LASTEXITCODE -ne 0) { throw "instalar_docker.sh fallo ($LASTEXITCODE)" }

# Reinicia la distro para que arranque con systemd (y con el servicio docker).
wsl.exe --terminate $Distro | Out-Null
wsl.exe -d $Distro -u root -- systemctl is-active docker
if ($LASTEXITCODE -ne 0) { throw "El servicio docker no quedo activo dentro de WSL" }

if ($SoloInstalar) { return }

$args_ = @("scripts/docker_verificar.py", "--bajar")
if ($Dev) { $args_ += "--dev" }
wsl.exe -d $Distro -u root --cd $raizWsl -- python3 @args_
exit $LASTEXITCODE
