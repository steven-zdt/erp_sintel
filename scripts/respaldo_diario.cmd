@echo off
rem Respaldo diario del stack Docker (lo lanza la tarea programada ERP-SINTEL-Respaldo a las 17:00).
rem Llama directo a WSL (sin PowerShell) y deja el resultado en <destino>\respaldo.log.
rem Destino provisional: G:\respaldos_erp (cambiarlo tambien en scripts\respaldo.ps1). Retencion: 14 dias.
setlocal
set "DESTINO_WIN=G:\respaldos_erp"
set "DESTINO_WSL=/mnt/g/respaldos_erp"
if not exist "%DESTINO_WIN%" mkdir "%DESTINO_WIN%"
pushd "%~dp0.."
echo ===== %date% %time% ===== >> "%DESTINO_WIN%\respaldo.log"
wsl.exe -d Ubuntu-24.04 -u root --cd "%CD%" -- bash scripts/respaldo.sh "%DESTINO_WSL%" 14 >> "%DESTINO_WIN%\respaldo.log" 2>&1
set "RC=%ERRORLEVEL%"
echo codigo de salida: %RC% >> "%DESTINO_WIN%\respaldo.log"
popd
exit /b %RC%
