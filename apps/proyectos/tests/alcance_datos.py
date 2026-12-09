"""Ficha de alcance completa (Fase 1) para las pruebas que deben pasar el gate a Planeacion."""

import datetime as dt

ALCANCE_COMPLETO = {
    "alcance_vendido": "Cableado estructurado. Excluye obra civil.",
    "actividades_comprometidas": "Tender 40 puntos y certificarlos.",
    "responsabilidades_cliente": "Entregar acceso y ductos libres.",
    "exclusiones": "Obra civil.",
    "criterios_aceptacion": "Certificacion de los 40 puntos.",
    "trabajo_presencial": True,
    "sitio_direccion": "Calle 1 # 2-3",
    "sitio_municipio": "Bogota",
    "sitio_departamento": "Cundinamarca",
    "contacto_sitio_nombre": "Ana Encargada",
    "contacto_sitio_telefono": "3001112233",
    "fecha_fin_estimada": dt.date.today() + dt.timedelta(days=30),
    "horario_por_coordinar": True,
    "tipos_trabajo": ["INSTALACION"],
    "modalidad_trabajo": "NORMAL",
    "requiere_permisos_especiales": False,
}
