"""Aprueba en masa los asientos en BORRADOR de un mes ('AAAA-MM', arg 1; por defecto 2026-11),
con las reglas del servicio (cuadre + periodo abierto). Aprobador: un ADMIN.
Correr dentro del contenedor web (BD real del stack). Dry-run con djrun --revertir.
"""

from __future__ import annotations

import sys

from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.usuarios.models import User

periodo = sys.argv[1] if len(sys.argv) > 1 else "2026-11"

admin = User.objects.filter(rol="ADMIN").order_by("-is_superuser", "id").first()
if admin is None:
    raise SystemExit("No hay usuario ADMIN para aprobar.")
perfil = PerfilCRUDService.perfil_de(admin)

svc = ContabilidadBusinessService()
res = svc.aprobar_asientos_del_mes(periodo, aprobado_por=perfil, confirmar=True)
print(f"Periodo {res['periodo']} (cerrado={res['periodo_cerrado']})")
print(
    f"BORRADOR: {res['borradores']} | aprobados: {res['aprobados']} | fallidos: {len(res['fallidos'])}"
)
print(f"Total (debe): {res['total']:,.0f}")
if res["no_cuadran"]:
    print("NO CUADRAN:", res["no_cuadran"][:20])
for f in res["fallidos"][:20]:
    print("  FALLA", f)
