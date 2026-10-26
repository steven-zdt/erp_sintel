@echo off
rem docker compose del ERP desde Windows (cmd o PowerShell). El motor Docker vive en WSL (Ubuntu-24.04):
rem este envoltorio entra a la distro, se ubica en la raiz del repo y agrega los -f del override de dev.
rem   scripts\dc ps | scripts\dc logs --tail=50 web | scripts\dc up -d --build | scripts\dc exec -T web python manage.py check
rem Sin override de dev (stack prod, exige HTTPS):  set DC_PROD=1
setlocal
pushd "%~dp0.."
set "DC_FILES=-f docker-compose.yaml -f docker-compose.dev.yaml"
if defined DC_PROD set "DC_FILES=-f docker-compose.yaml"
wsl.exe -d Ubuntu-24.04 -u root --cd "%CD%" -- docker compose %DC_FILES% %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
