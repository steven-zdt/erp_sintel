"""
Prueba de interfaz de la ficha de alcance de Proyectos (Fase 1) en Chrome real (Playwright).

Cubre: llenar la ficha y guardar con «Continuar» (listas de casillas, selects Si/No, hora y fecha,
verificados en BD), alcance confirmado bloqueado, «Registrar cambio» (sin motivo se rechaza; con
motivo crea la version 2 y aparece en el historial) y ausencia de errores JS y 5xx.
El navegador corre en un python con playwright (variable UI_PLAYWRIGHT_PYTHON o
%TEMP%/pw-ui/Scripts/python.exe); sin el, este smoke se omite con aviso.

Uso: .venv/Scripts/python.exe scripts/smoke_http.py scripts/smokes/ui_proyectos_alcance.py
Limpieza por nombre `UIALC`.
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path

TAG = "UIALC"
RAIZ = Path(__file__).resolve().parents[2]
DRIVER = RAIZ / "scripts" / "ui" / "proyectos_alcance_navegador.py"


def _python_navegador() -> Path | None:
    for c in (
        os.environ.get("UI_PLAYWRIGHT_PYTHON", ""),
        str(Path(tempfile.gettempdir()) / "pw-ui" / "Scripts" / "python.exe"),
    ):
        if c and Path(c).exists():
            return Path(c)
    return None


def run(ctx):
    py = _python_navegador()
    if py is None:
        print("SIN NAVEGADOR: defina UI_PLAYWRIGHT_PYTHON (python con playwright). Se omite.")
        ctx.check("navegador disponible (omitido si falta)", True)
        return
    from apps.proyectos.models import Proyecto
    from apps.proyectos.services import alcance_service as svc

    ctx.cleanup(lambda: Proyecto.objects.filter(nombre__startswith=TAG).delete())
    a = Proyecto.objects.create(
        nombre=f"{TAG} edicion",
        fase_actual="INICIO",
        cliente_nombre="Cliente UI",
        responsable_comercial_id=1,
        responsable_tecnico_id=2,
    )
    salida = Path(tempfile.mkdtemp(prefix="ui-proyectos-alcance-"))

    def navegador(modo):
        env = {
            **os.environ,
            "UI_BASE": ctx.base,
            "UI_ADMIN": ctx.admin.get_username(),
            "UI_PASS": ctx._clave,
            "UI_OUT": str(salida),
            "UI_PROXY_HTTPS": "1" if ctx.proxy_https else "",
            "UI_TAG": TAG,
            "UI_MODO": modo,
        }
        p = subprocess.run(
            [str(py), "-I", str(DRIVER)], env=env, capture_output=True, text=True, timeout=400
        )
        n = 0
        for linea in p.stdout.splitlines():
            if linea.startswith("CHECK "):
                d = json.loads(linea[6:])
                n += 1
                ctx.check(d["nombre"], d["ok"], d["detalle"])
        if not n:
            print(p.stderr[-2500:])

    navegador("editar")
    a.refresh_from_db()
    ctx.check("BD: direccion guardada", a.sitio_direccion == "Calle 100 # 15-20", a.sitio_direccion)
    ctx.check(
        "BD: listas guardadas",
        a.tipos_trabajo == ["INSTALACION", "MANTENIMIENTO_PREVENTIVO"]
        and a.dias_autorizados == ["LUN", "MIE"],
        f"{a.tipos_trabajo} {a.dias_autorizados}",
    )
    ctx.check(
        "BD: booleanos y hora",
        a.requiere_permisos_especiales is False
        and str(a.horario_inicio) == "08:00:00"
        and a.horario_por_coordinar is False,
        f"{a.requiere_permisos_especiales} {a.horario_inicio}",
    )
    ctx.check(
        "BD: fecha fin guardada",
        str(a.fecha_fin_estimada) == "2027-06-30",
        str(a.fecha_fin_estimada),
    )

    # Alcance confirmado: se completa lo que falte por ORM y se fija la linea base
    for k, v in {
        "actividades_comprometidas": "x",
        "responsabilidades_cliente": "x",
        "exclusiones": "Ninguna",
        "criterios_aceptacion": "x",
        "contacto_sitio_nombre": "x",
        "contacto_sitio_telefono": "1",
        "modalidad_trabajo": "NORMAL",
        "alcance_vendido": "x",
        "sitio_municipio": "Bogota",
        "sitio_departamento": "Cundinamarca",
        "sitio_direccion": "Calle 100 # 15-20",
    }.items():
        setattr(a, k, v)
    a.fase_actual = "PLANEACION"
    a.save()
    svc.confirmar_linea_base(a)
    navegador("confirmado")
    a.refresh_from_db()
    ctx.check(
        "BD: cambio desde la pantalla creo la version 2",
        a.alcance_version == 2 and a.exclusiones == "Obra civil y pintura",
        f"v{a.alcance_version} {a.exclusiones}",
    )
    print(f"Capturas: {salida}")
