"""
Auditoria global de tablas/filtros (2026-09-18): el consumidor de
`selectors.qs_list()` que accede a `record.factura_costo.cotizacion_numero`
por fila -- antes `ProyectoTable.render_documentos()` (django-tables2),
ahora `ProyectoListSerializer.cotizacion_numero`
(source='factura_costo.cotizacion_numero', ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md -- listado migrado a
DataTables, ProyectoTable retirada). `selectors.qs_list()` ya tenia
`select_related('factura_costo')` pero no nombraba ningun campo suyo en
`.only()` -- verificado empiricamente (revirtiendo el fix y re-corriendo
este mismo test) que esto NO causaba N+1: Django no aplica deferred loading
a un modelo select_related si `.only()` no lo menciona en absoluto, así que
cargaba TODAS las columnas de Factura via el JOIN. Se agrego
`factura_costo__cotizacion_numero` a `_FACTURA_COSTO_LIST_TRAVERSALS` solo
por el criterio "Zero Waste" (evitar sobre-seleccionar columnas de Factura
que nadie usa aqui), no por un bug de N+1 real. Este test protege la
invariante real (0 queries extra al leer `factura_costo.cotizacion_numero`
por fila), que ya se cumplia antes y se sigue cumpliendo despues -- sin
importar si el consumidor es la tabla vieja o el serializer nuevo, la
invariante vive en el selector, no en la capa de presentacion.
"""

from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.facturas.models import Factura
from apps.proyectos.models import Proyecto
from apps.proyectos.services import selectors
from tests.base import SintelTestCase


class QsListFacturaCostoN1Tests(SintelTestCase):
    def setUp(self):
        super().setUp()
        factura = Factura.objects.create(
            numero="N1-FE-1",
            consecutivo=1,
            fecha_emision="2026-06-01",
            emisor_nit=self.empresa.nit,
            emisor_razon_social=self.empresa.razon_social,
            receptor_nit="900123456",
            receptor_razon_social="Cliente N1",
            naturaleza=Factura.Naturaleza.VENTA,
            estado=Factura.Estado.ACEPTADA,
            cotizacion_numero="COT-N1-001",
        )
        for i in range(3):
            Proyecto.objects.create(
                nombre=f"Proyecto N1 {i}",
                factura_costo=factura,
                factura_costo_numero=factura.numero,
                fase_actual="EJECUCION",
                estado_tarea="EN_PROCESO",
            )

    def test_acceder_factura_costo_no_dispara_query_extra_por_fila(self):
        qs = selectors.qs_list()
        proyectos = list(qs)

        with CaptureQueriesContext(connection) as ctx:
            cotizaciones = [p.factura_costo.cotizacion_numero for p in proyectos]

        for cot in cotizaciones:
            self.assertEqual(cot, "COT-N1-001")

        # 3 filas, cero queries adicionales -- el N+1 real disparaba 1 query
        # POR FILA (una por cada factura_costo.cotizacion_numero deferred).
        self.assertEqual(
            len(ctx.captured_queries),
            0,
            f"Se esperaban 0 queries al leer factura_costo.cotizacion_numero (todo ya "
            f"cargado via select_related+only), se ejecutaron {len(ctx.captured_queries)}: "
            f"{[q['sql'][:120] for q in ctx.captured_queries]}",
        )
