"""
G7-03 / D5 (auditoria UI/UX 2026-11-07): depura de la BD real los residuos de un smoke:
la solicitud de aprobacion CANCELADA del solicitante `smk-b6256391-admin` (con su historial) y los
3 usuarios `smk-b6256391-*` con sus perfiles. Cada borrado va en su propio punto de guarda: si algun
registro protegido (PROTECT) todavia referencia al usuario o al perfil, NO se borra y se informa.
Muestra antes que se llevaria por delante cada borrado.

    python scripts/djrun.py --revertir scripts/depurar_residuos_smoke.py          # simulacion
    DEPURAR_APLICAR=1 python scripts/djrun.py scripts/depurar_residuos_smoke.py   # escribe
"""

import os
from collections import Counter

from django.contrib.auth import get_user_model
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models import ProtectedError, RestrictedError
from django.db.models.deletion import Collector

from apps.approvals.models import SolicitudAprobacion
from apps.perfil.models import Perfil

APLICAR = os.environ.get("DEPURAR_APLICAR") == "1"
PREFIJO = "smk-b6256391-"
User = get_user_model()


def resumen(obj) -> str:
    c = Collector(using=DEFAULT_DB_ALIAS)
    try:
        c.collect([obj])
    except (ProtectedError, RestrictedError) as e:
        bloqueo = Counter(type(o).__name__ for o in getattr(e, "protected_objects", [])) or Counter(
            type(o).__name__ for o in getattr(e, "restricted_objects", [])
        )
        return f"BLOQUEADO por {dict(bloqueo)}"
    cuenta = Counter()
    for modelo, instancias in c.data.items():
        cuenta[modelo.__name__] += len(instancias)
    return str(dict(cuenta))


def borrar(obj, etiqueta) -> bool:
    antes = resumen(obj)
    print(f"  {etiqueta}: {antes}")
    if antes.startswith("BLOQUEADO") or not APLICAR:
        return False
    try:
        with transaction.atomic():
            obj.delete()
        print("    -> borrado")
        return True
    except (ProtectedError, RestrictedError) as e:
        print(f"    -> NO borrado: {e.__class__.__name__}")
        return False


usuarios = list(User.objects.filter(username__startswith=PREFIJO).order_by("id"))
print(f"Usuarios {PREFIJO}*: {[u.username for u in usuarios]}")
perfiles = list(Perfil.objects.filter(user__in=usuarios))

print("Solicitudes CANCELADAS de esos solicitantes:")
for s in SolicitudAprobacion.objects.filter(solicitante__in=perfiles, estado="CANCELADA"):
    borrar(s, f"solicitud {s.id} ({s.tipo_documento})")

print("Usuarios (al borrar el usuario se borra su perfil en cascada):")
for u in usuarios:
    borrar(User.objects.get(pk=u.pk), f"usuario {u.username}")
print("LISTO." if APLICAR else "SIMULACION -- nada escrito (DEPURAR_APLICAR=1 para escribir).")
if not APLICAR:
    print("(En la simulacion el admin aparece bloqueado por la solicitud, que aun no se borro.)")
