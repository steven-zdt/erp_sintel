"""G8-02: una linea sin valor propio (historico) se muestra "Incluido", no "$0"."""

from decimal import Decimal
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase


def _item(desc, subtotal):
    return SimpleNamespace(
        tipo_item="SERVICIO", descripcion=desc, cantidad=Decimal("1"), subtotal_linea=subtotal
    )


class DetalleLineaIncluidaTests(SimpleTestCase):
    def test_linea_en_cero_dice_incluido_y_la_valorada_muestra_su_monto(self):
        cot = SimpleNamespace(
            items=SimpleNamespace(
                all=lambda: [
                    _item("Cable", Decimal("0")),
                    _item("Mano de obra", Decimal("3980953")),
                ]
            )
        )
        html = render_to_string(
            "cotizaciones/partials/detalle_grupo.html",
            {
                "cotizacion": cot,
                "tipo": "SERVICIO",
                "titulo": "Servicios",
                "icono": "bi-x",
                "vacio": "-",
            },
        )
        assert html.count("Incluido") == 1
        assert "$3.980.953" in html or "$3,980,953" in html or "$3 980 953" in html
