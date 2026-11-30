"""
El editor de cotizacion no interpreta como HTML lo que escribio una persona (descripcion, marca,
referencia...): la fila se arma con marcado fijo y los valores entran por `.value`; el formateador
de la tabla escapa tambien las comillas porque su salida va dentro de atributos.
"""

import re
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "static" / "cotizaciones" / "js"


def test_la_fila_del_editor_no_interpola_datos_en_el_html():
    editor = (JS / "features" / "cotizacion_editor.js").read_text(encoding="utf-8")
    plantilla = re.search(r"row\.innerHTML = `(.*?)`;", editor, re.S).group(1)
    assert set(re.findall(r"\$\{(.*?)\}", plantilla)) == {"secNum", "index"}


def test_el_formateador_de_la_tabla_escapa_las_comillas():
    tabla = (JS / "cotizaciones.table.js").read_text(encoding="utf-8")
    cuerpo = re.search(r"function escapeHtml.*?\n  }", tabla, re.S).group(0)
    assert "&quot;" in cuerpo and "&#39;" in cuerpo
