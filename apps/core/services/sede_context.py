"""
Resolucion de la Sede activa (single-tenant).

Version reducida de crm_sintel/apps/tenant/core/services/sede_context.py: sin
empresa ni `perfil.sedes_asignadas` (el Perfil del ERP no tiene alcance
organizacional, decision D2). Orden:
  1. request.session['sede_activa_id'], si la sede sigue existiendo (si no,
     se descarta de la sesion por obsoleta).
  2. La Sede "Principal": la primera por nombre.
Retorna None solo si aun no existe ninguna Sede.
"""


def resolve_sede_activa(request=None):
    from apps.empresa.models import Sede

    session = getattr(request, "session", None)
    sesion_sede_id = session.get("sede_activa_id") if session is not None else None
    if sesion_sede_id:
        sede = Sede.objects.filter(id=sesion_sede_id).first()
        if sede:
            return sede
        del session["sede_activa_id"]

    return Sede.objects.order_by("nombre").first()


__all__ = ["resolve_sede_activa"]
