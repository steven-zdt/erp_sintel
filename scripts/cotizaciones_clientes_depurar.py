"""
Depura los clientes creados por scripts/cotizaciones_clientes.py (typos, duplicados, mayusculas, NIT).

Decisiones del usuario (2026-10-24): "depura los nombres de los 39 clientes". Solo se aplican
correcciones inequivocas (typos, mismo cliente con distinta grafia, NIT escrito en la propia hoja);
los casos dudosos NO se tocan y quedan listados en la salida.

  .\\.venv\\Scripts\\python.exe scripts\\djrun.py --revertir scripts\\cotizaciones_clientes_depurar.py   # prueba
  .\\.venv\\Scripts\\python.exe scripts\\djrun.py scripts\\cotizaciones_clientes_depurar.py              # real

Idempotente: tras correrlo, volver a correrlo no cambia nada. NO volver a correr
cotizaciones_clientes.py despues de depurar (recrearia los nombres antiguos).
"""

from django.db import transaction

from apps.clientes.models import Cliente
from apps.cotizaciones.models import Cotizacion

MARCA = "NIT provisional: importado de cotizaciones Excel 2026"

# nombre final -> (NIT o None, [nombres actuales que se unifican bajo ese nombre])
UNIFICAR = {
    "Focus Electronics Systems": (
        None,
        [
            "Focus Electronics Systems",
            "Focus eletronics Systems",
            "Focus eletronics Syetems",
            "Fcus eletronics Systems",
            "Fpcus eletronics Systems",
            "Seguridad Focus",  # unificado por decision del usuario (2026-10-24)
        ],
    ),
    # Por decision del usuario (2026-10-24): ANTARES y los contactos/genericos sin cliente propio
    # (German Gonzalez, Mauricio Ortiz, cliente final, Conjunto residencial) se asocian a Antares.
    "Seguridad Antares LTDA": (
        None,
        [
            "Seguridad Antares",
            "Seguridad Anatres LTDA",
            "ANTARES",
            "German Gonzalez",
            "Mauricio Ortiz",
            "cliente final",
            "Conjunto residencial",
        ],
    ),
    # Cliente independiente (decision del usuario): Conjunto Azur y Edificio Azur son el mismo.
    "Edificio Azur": (None, ["EDIFICIO AZUR", "Conjunto Azur"]),
    "JM Tracking S.A.S": (
        None,
        ["JM TRACKIGN S.A.S", "JM TRACKIN S.A.S", "Seguridad JM TRACKIGN S.A.S"],
    ),
    "Fortox Tecnologia": (None, ["Fortox Tecnologia", "FORTOX"]),
    "Conjunto Residencial Primavera": (None, ["Cojunto Residencial Primavera"]),
    "Conjunto Residencial Alcala": (None, ["Conjunto Residencial Alcala", "Alcala C R"]),
    "Hoteles Estelar S.A.": (
        "890304099-3",
        ["Hoteles Estelar Cartagena de Indias- Nit: 890304099-3", "Sr.Area Seguridad"],
    ),
    # Solo mayusculas / texto de referencia fuera del nombre.
    "Administración Edificio Kangjai": (None, ["ADMINISTRACION EDIFICIO KANGJAI"]),
    "Administración Santa Paula": (None, ["ADMINISTRACION SANTA PAULA"]),
    "JM Security": ("860.067.378-7", ["JM SECURITY"]),
    "Atlas": (None, ["ATLAS PARTE 241173"]),
}

# Dudosos: no se modifican; se listan para decision del usuario.
DUDOSOS = ["Seguridad Focus/ INVERSIONES SEQUOIA COLOMBIA S.A.S"]

with transaction.atomic():
    base = Cliente.objects.filter(observaciones__startswith=MARCA)
    reasignadas = borrados = renombrados = 0
    for final, (nit, viejos) in UNIFICAR.items():
        orden = [final] + viejos  # el cliente que se conserva es el primero de esta lista
        grupo = sorted(
            base.filter(razon_social__in=orden), key=lambda c: (orden.index(c.razon_social), c.id)
        )
        if not grupo:
            continue
        principal = grupo[0]
        for dup in grupo:
            if dup.pk == principal.pk:
                continue
            reasignadas += Cotizacion.objects.filter(cliente=dup).update(cliente=principal)
            dup.delete()
            borrados += 1
        cambios = []
        if principal.razon_social != final or principal.nombre_comercial != final:
            principal.razon_social = final
            principal.nombre_comercial = final
            cambios += ["razon_social", "nombre_comercial"]
        if nit and principal.numero_documento != nit:
            principal.numero_documento = nit
            cambios.append("numero_documento")
            principal.observaciones = "NIT tomado de la hoja del Excel; revisar. " + MARCA
            cambios.append("observaciones")
        if cambios:
            principal.save(update_fields=cambios)
            renombrados += 1

    total = Cliente.objects.filter(observaciones__contains="importado de cotizaciones Excel 2026")
    print(
        f"clientes: renombrados/actualizados={renombrados} duplicados borrados={borrados} "
        f"cotizaciones reasignadas={reasignadas} | clientes ahora={total.count()}"
    )
    sin_cliente = Cotizacion.objects.filter(cliente__isnull=True).count()
    print(f"cotizaciones sin cliente: {sin_cliente}")
    print("--- DUDOSOS (sin tocar):")
    for n in DUDOSOS:
        c = Cliente.objects.filter(razon_social=n).first()
        if c:
            print(f"  {n!r}: {Cotizacion.objects.filter(cliente=c).count()} cotizaciones")
