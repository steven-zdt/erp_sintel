"""
Conector de SIIGO (proveedor de facturacion electronica), SOLO LECTURA, por su API REST oficial.

Fuente: developers.siigo.com/docs/siigoapi (autenticacion, listar facturas, listar notas credito),
leida el 2026-12-03. Lo que la documentacion NO confirma queda marcado:
- formato exacto del encabezado `Authorization` (se envia `Bearer <access_token>`, como indica `token_type`);
  por eso `estado_verificacion` es NO_VERIFICADO hasta la primera llamada real;
- tamano maximo de `page_size` (la doc solo usa 25) y si `Partner-Id` es obligatorio en `/auth` (se envia);
- NOTAS DEBITO: la API de Siigo no las expone como recurso; este conector avisa y no las trae.

Reglas: nunca escribe en Siigo (solo GET, salvo el POST /auth del token); las credenciales salen del
entorno (`SIIGO_USERNAME`, `SIIGO_ACCESS_KEY`, `SIIGO_PARTNER_ID`) y no se escriben en logs ni en errores;
limite de la API: 100 peticiones por minuto por empresa (se usa 90); un 401 renueva el token una vez.
El tipo documental no se declara: los documentos van a revision y el contador valida contra el ERP.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable, Iterator
from datetime import date, datetime
from typing import Any

from services.conectores.contracts import (
    Cobertura,
    EstadoVerificacion,
    Mecanismo,
    Periodo,
    ResultadoTraida,
)
from services.document_intake.contracts import DocumentSource, ReceivedDocument

logger = logging.getLogger("services.conectores.siigo")

BASE_URL = "https://api.siigo.com"
LIMITE_POR_MINUTO = 90  # la API permite 100 por empresa
TIMEOUT_SEGUNDOS = 120  # la doc recomienda 120 s o mas
PAGE_SIZE = 25  # el unico valor que muestra la doc; el maximo no esta documentado
MAX_PAGINAS = 400
HOLGURA_TOKEN = 300  # se renueva 5 min antes de vencer (vive 24 h)
RECURSOS = (("/v1/invoices", "FACTURA"), ("/v1/credit-notes", "NOTA_CREDITO"))


class SiigoError(Exception):
    """Fallo de la API de Siigo. El mensaje nunca incluye credenciales ni tokens."""


class SiigoCliente:
    def __init__(
        self,
        username: str,
        access_key: str,
        partner_id: str,
        *,
        base_url: str = BASE_URL,
        sesion: Any = None,
        reloj: Callable[[], float] = time.monotonic,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self._username = username
        self._access_key = access_key
        self._partner_id = partner_id
        self._base = base_url.rstrip("/")
        if sesion is None:
            import requests

            sesion = requests.Session()
        self._sesion = sesion
        self._reloj = reloj
        self._dormir = dormir
        self._token: str | None = None
        self._vence: float = 0.0
        self._peticiones: deque[float] = deque()

    # -- limite de tasa -------------------------------------------------------------------------
    def _esperar_cupo(self) -> None:
        ahora = self._reloj()
        while self._peticiones and ahora - self._peticiones[0] >= 60:
            self._peticiones.popleft()
        if len(self._peticiones) >= LIMITE_POR_MINUTO:
            self._dormir(max(0.0, 60 - (ahora - self._peticiones[0])) + 0.1)
            self._peticiones.clear()
        self._peticiones.append(self._reloj())

    # -- token ----------------------------------------------------------------------------------
    def _autenticar(self) -> None:
        self._esperar_cupo()
        resp = self._sesion.post(
            f"{self._base}/auth",
            json={"username": self._username, "access_key": self._access_key},
            headers={"Content-Type": "application/json", "Partner-Id": self._partner_id},
            timeout=TIMEOUT_SEGUNDOS,
        )
        if resp.status_code not in (200, 201):
            raise SiigoError(f"Siigo rechazo la autenticacion (HTTP {resp.status_code}).")
        datos = resp.json()
        token = datos.get("access_token")
        if not token:
            raise SiigoError("La respuesta de autenticacion de Siigo no trae access_token.")
        tipo = datos.get("token_type") or "Bearer"
        self._token = f"{tipo} {token}"
        self._vence = self._reloj() + max(60, int(datos.get("expires_in") or 86400) - HOLGURA_TOKEN)

    def _encabezados(self) -> dict[str, str]:
        if self._token is None or self._reloj() >= self._vence:
            self._autenticar()
        return {"Authorization": self._token or "", "Partner-Id": self._partner_id}

    # -- GET con reintentos ---------------------------------------------------------------------
    def get(self, ruta: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        renovado = False
        for intento in range(4):
            self._esperar_cupo()
            resp = self._sesion.get(
                f"{self._base}{ruta}",
                params=params,
                headers=self._encabezados(),
                timeout=TIMEOUT_SEGUNDOS,
            )
            codigo = resp.status_code
            if codigo == 200:
                return resp.json()
            if codigo == 401 and not renovado:
                renovado = True
                self._token = None  # vencio o fue restablecido: una sola renovacion
                continue
            if codigo in (429, 500, 502, 503, 504) and intento < 3:
                self._dormir(2.0 * (intento + 1) if codigo != 429 else 15.0)
                continue
            raise SiigoError(f"Siigo respondio HTTP {codigo} en {ruta}.")
        raise SiigoError(f"Siigo no respondio de forma estable en {ruta}.")

    def paginar(self, ruta: str, filtros: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """Recorre `results` pagina a pagina (`pagination.total_results`)."""
        pagina = 1
        vistos = 0
        while pagina <= MAX_PAGINAS:
            datos = self.get(ruta, {**filtros, "page": pagina, "page_size": PAGE_SIZE})
            resultados = datos.get("results") or []
            yield from resultados
            vistos += len(resultados)
            total = (datos.get("pagination") or {}).get("total_results")
            if not resultados or (total is not None and vistos >= int(total)):
                return
            pagina += 1
        raise SiigoError(f"Se alcanzo el limite de {MAX_PAGINAS} paginas en {ruta}.")


class ConectorSiigo:
    codigo = "siigo.api"
    nombre = "Siigo (facturas y notas credito emitidas)"
    mecanismo = Mecanismo.API_PROVEEDOR
    estado_verificacion = EstadoVerificacion.NO_VERIFICADO
    requiere_accion_humana = False
    solo_lectura = True

    def __init__(self, cliente: SiigoCliente | None = None) -> None:
        self._cliente = cliente

    def _cliente_o_none(self) -> SiigoCliente | None:
        if self._cliente is not None:
            return self._cliente
        usuario = os.environ.get("SIIGO_USERNAME", "").strip()
        clave = os.environ.get("SIIGO_ACCESS_KEY", "").strip()
        socio = os.environ.get("SIIGO_PARTNER_ID", "").strip()
        if not (usuario and clave and socio):
            return None
        return SiigoCliente(usuario, clave, socio)

    def disponible(self) -> tuple[bool, str]:
        if self._cliente is None and self._cliente_o_none() is None:
            return False, (
                "Faltan SIIGO_USERNAME, SIIGO_ACCESS_KEY o SIIGO_PARTNER_ID en el entorno "
                "(credencial de API: Siigo Nube > Alianzas > Mi credencial API)."
            )
        return True, ""

    def traer(self, periodo: Periodo) -> ResultadoTraida:
        res = ResultadoTraida()
        cliente = self._cliente_o_none()
        if cliente is None:
            res.errores.append("Siigo: sin credenciales.")
            return res
        filtros = {
            "date_start": periodo.desde.isoformat(),
            "date_end": periodo.hasta.isoformat(),
        }
        completo = True
        for ruta, tipo in RECURSOS:
            try:
                for item in cliente.paginar(ruta, filtros):
                    res.documentos.append(self._documento(item, tipo))
            except SiigoError as exc:
                completo = False
                res.errores.append(f"Siigo {tipo}: {exc}")
            except Exception as exc:  # red, JSON invalido: nunca se propaga ni expone secretos
                completo = False
                logger.warning(
                    "siigo.traer.fallo", extra={"tipo": tipo, "error": type(exc).__name__}
                )
                res.errores.append(f"Siigo {tipo}: fallo de conexion o respuesta invalida.")
        res.avisos.append(
            "Las notas debito no estan disponibles en la API de Siigo: validelas por la DIAN o el portal."
        )
        res.cobertura = Cobertura(
            periodo=periodo,
            fecha_corte=date.today(),
            parcial=not completo,
            descripcion="Facturas y notas credito de Siigo con fecha de documento en el periodo.",
        )
        return res

    @staticmethod
    def _documento(item: dict[str, Any], tipo: str) -> ReceivedDocument:
        sello = item.get("stamp") or {}
        cliente = item.get("customer") or {}
        nombre = str(item.get("name") or item.get("id") or "sin-nombre")
        seguro = "".join(c if c.isalnum() or c in "-_" else "_" for c in nombre)
        return ReceivedDocument(
            source=DocumentSource.API,
            content=json.dumps(item, ensure_ascii=False, sort_keys=True).encode("utf-8"),
            filename=f"siigo_{tipo.lower()}_{seguro}.json",
            mime_type="application/json",
            document_type=None,  # no se infiere: va a revision
            received_at=datetime.now(),
            metadata={
                "conector": "siigo.api",
                "tipo": tipo,
                "siigo_id": item.get("id"),
                "name": item.get("name"),
                "number": item.get("number"),
                "fecha": item.get("date"),
                "cliente_nit": cliente.get("identification"),
                "total": item.get("total"),
                "estado_dian": sello.get("status"),
                "cufe": sello.get("cufe") or sello.get("cude"),
                "anulada": item.get("annulled"),
            },
        )
