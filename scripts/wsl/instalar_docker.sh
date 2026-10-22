#!/usr/bin/env bash
# Instala Docker Engine (docker-ce + compose plugin) dentro de la distro WSL de Ubuntu.
# Lo invoca scripts/wsl_docker.ps1 como root; es idempotente.
set -euo pipefail

if ! grep -q '^systemd=true' /etc/wsl.conf 2>/dev/null; then
    printf '[boot]\nsystemd=true\n' >> /etc/wsl.conf
    echo "systemd habilitado en /etc/wsl.conf (requiere wsl --terminate)"
fi

# /usr/bin/docker y no `command -v`: WSL agrega el PATH de Windows y encontraria el
# docker.exe del host (o el stub de Docker Desktop) y se saltaria la instalacion.
if [ ! -x /usr/bin/docker ]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y -q ca-certificates curl python3
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    . /etc/os-release
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
        > /etc/apt/sources.list.d/docker.list
    apt-get update -q
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

/usr/bin/docker --version
/usr/bin/docker compose version
