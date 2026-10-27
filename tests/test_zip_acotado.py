"""Expansión de ZIP del Mail Digester: el tamaño real manda, no el declarado en la cabecera."""

import struct
import zipfile
from io import BytesIO

from services.maildigester.archives import expand_archive

LIMITE_ARCHIVO = 50 * 1024 * 1024


def _zip_con_tamano_falso(contenido: bytes, declarado: int) -> bytes:
    """ZIP de un miembro cuyo tamaño declarado (cabecera local y directorio central) es menor que el real."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("grande.xml", contenido)
    datos = bytearray(buf.getvalue())
    # cabecera local: tamaño sin comprimir en el offset 22; directorio central: offset 24 de su registro
    struct.pack_into("<I", datos, 22, declarado)
    central = datos.rfind(b"PK\x01\x02")
    struct.pack_into("<I", datos, central + 24, declarado)
    return bytes(datos)


def test_un_miembro_mas_grande_de_lo_declarado_se_descarta_sin_tumbar_el_resto():
    real = b"\x00" * (LIMITE_ARCHIVO + 1024)
    falso = _zip_con_tamano_falso(real, declarado=10)
    ok = BytesIO()
    with zipfile.ZipFile(ok, "w") as z:
        z.writestr("bueno.xml", b"<x/>")
    # el ZIP con tamaño falso va dentro de otro para comprobar que el resto sigue entrando
    contenedor = BytesIO()
    with zipfile.ZipFile(contenedor, "w") as z:
        z.writestr("bueno.xml", b"<x/>")
        z.writestr("falso.zip", falso)
    archivos = expand_archive(
        {"filename": "lote.zip", "guessed_type": "zip", "content": contenedor.getvalue()}
    )
    assert {a["filename"] for a in archivos} == {"bueno.xml", "falso.zip"}

    directo = expand_archive({"filename": "x.zip", "guessed_type": "zip", "content": falso})
    assert directo == []  # leyó con tope real y lo rechazó: no cargó 50 MB+ en memoria


def test_nombre_con_dos_puntos_no_es_path_traversal():
    import pytest

    from services.maildigester.exceptions import PathTraversalError

    ok = BytesIO()
    with zipfile.ZipFile(ok, "w") as z:
        z.writestr("factura..v2.xml", b"<x/>")
    nombres = [
        f["filename"]
        for f in expand_archive(
            {"filename": "lote.zip", "guessed_type": "zip", "content": ok.getvalue()}
        )
    ]
    assert nombres == ["factura..v2.xml"]

    for malo in ("../x.xml", "a/../../x.xml", r"a\..\x.xml"):
        with pytest.raises(PathTraversalError):
            expand_archive({"filename": malo, "content": b""})
