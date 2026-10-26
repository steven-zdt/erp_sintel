@echo off
rem Mantiene viva la distro WSL (si no queda ningun wsl.exe abierto, WSL la apaga y con ella los contenedores).
rem Dejar esta ventana abierta, o lanzarla minimizada:  start "wsl-keepalive" /min scripts\wsl_mantener.cmd
wsl.exe -d Ubuntu-24.04 -u root -- sleep infinity
