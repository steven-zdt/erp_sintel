"""
Modelo de Proyectos v3.3 - Stand-Alone Module (SSoT Strict)
-------------------------------------------------------------------
ARQUITECTURA V2.40 (Zero-Coupling con otras apps de negocio):
- [ERROR] NO hay ForeignKeys a Clientes, Proveedores, Empleados o Inventario.
- [OK] Uso estricto del Patron "Snapshot" (ID referencial + CharField) para que
     el modulo no se rompa si otros servicios no estan disponibles.
- [OK] Modelo Anemico: Solo estructura de datos. Toda validacion de IDs
     y calculos financieros viviran en services.py.
-------------------------------------------------------------------
NOTA (PLAN_PROYECTOS_FASE_2_COTIZACION_RECURSOS_PRESUPUESTO): el "unica
dependencia externa" de arriba ya no es literal -- `factura_costo` y
`servicio_asociado` son FKs reales preexistentes, y esta mision agrega
`cotizacion` (FK real a cotizaciones.Cotizacion) como excepcion
deliberada, documentada en el campo mismo. El principio de "no snapshot
para todo" se mantiene para los demas vinculos (cliente, proveedor,
responsables), que siguen siendo soft-reference.
-------------------------------------------------------------------
"""

import uuid as uuid_module

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel
from apps.proyectos import catalogos_alcance
from apps.proyectos.choices.ambito_plantilla import AMBITOS_PLANTILLA_PROYECTO

# Storage privado para el expediente documental (DocumentoProyecto). NO usa el
# storage por defecto (MEDIA_ROOT) porque nginx sirve /media/ publicamente sin
# autenticacion (ver PRIVATE_MEDIA_ROOT en config/settings.py). Solo se accede
# via el endpoint de descarga autenticado en api/viewsets.py.
documentos_storage = FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def _documentos_storage() -> FileSystemStorage:
    """Callable para los FileField: la migracion guarda esta referencia y no
    la ruta absoluta de PRIVATE_MEDIA_ROOT (cambia segun el despliegue)."""
    return documentos_storage


class PlantillaProyecto(BaseModel):
    """
    Plantilla de gobernanza de un tipo de proyecto (`Proyecto.tipo_servicio`): que debe traer el
    proyecto al registrarse, los limites del contrato y lo que se exige para pasar de fase. Sus
    `parametros` (JSON, ver services/plantilla_parametros.py) se editan desde la UI sin tocar codigo.

    Una plantilla activa por ambito (GENERAL o un tipo de servicio). Duplicar crea una version
    nueva; cada proyecto guarda una copia (`Proyecto.plantilla_snapshot`), asi editarla no altera
    los proyectos ya creados.
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    nombre = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    descripcion = models.TextField(blank=True, default="")
    ambito = models.CharField(max_length=30, choices=AMBITOS_PLANTILLA_PROYECTO, default="GENERAL")
    parametros = models.JSONField(default=dict)
    activa = models.BooleanField(default=False, db_index=True)
    vigente_desde = models.DateField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Plantilla de proyecto")
        verbose_name_plural = _("Plantillas de proyecto")
        ordering = ["-activa", "nombre", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["nombre", "version"], name="uniq_plantilla_proyecto_nombre_version"
            ),
            models.UniqueConstraint(
                fields=["ambito"],
                condition=models.Q(activa=True),
                name="uniq_plantilla_proyecto_activa_por_ambito",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} v{self.version}"


class Proyecto(BaseModel):
    """
    Entidad Maestra de Proyectos.
    Funciona autonomamente almacenando snapshots de los responsables y clientes.
    """

    TIPO_SERVICIO = [
        ("PROYECTO_INTEGRAL", _("Proyecto Integral")),
        ("INSTALACION", _("Instalacion Tecnica")),
        ("MANTENIMIENTO", _("Mantenimiento")),
        ("SUPERVISION", _("Supervision/Interventoria")),
        ("CONSULTORIA", _("Consultoria")),
    ]

    FASES = [
        ("BORRADOR", _("0. Borrador / Oportunidad")),
        ("INICIO", _("1. Inicio (Comercial y Legal)")),
        ("PLANEACION", _("2. Planeacion (Diseno y Tecnica)")),
        ("EJECUCION", _("3. Ejecucion (Operativa)")),
        ("CIERRE", _("4. Cierre (Administrativa)")),
    ]

    ESTADO_TAREA = [
        ("PENDIENTE", _("Pendiente de Gestion")),
        ("EN_PROCESO", _("En Proceso")),
        ("DETENIDO", _("Detenido / Bloqueado")),
        ("COMPLETADO", _("Fase Finalizada")),
    ]

    # UUID Lookup Field (AGENTS.md section 14 - expone UUID en URLs, no pk secuencial)
    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    # --- DATOS BaSICOS ---
    nombre = models.CharField(_("Nombre del Proyecto"), max_length=200)
    codigo = models.CharField(_("Codigo"), max_length=50, blank=True)
    tipo_servicio = models.CharField(
        _("Tipo de Servicio"), max_length=30, choices=TIPO_SERVICIO, default="PROYECTO_INTEGRAL"
    )
    descripcion = models.TextField(_("Descripcion"), blank=True)

    # --- RELACIONES DESACOPLADAS (Loose Coupling / Snapshots) ---
    cliente_id = models.IntegerField(
        _("ID Cliente"),
        null=True,
        blank=True,
        help_text=_("ID referencial del sistema de clientes (Soft Reference)"),
    )
    cliente_nombre = models.CharField(
        _("Nombre Cliente"),
        max_length=200,
        blank=True,
        help_text=_("Snapshot del nombre del cliente para evitar FK"),
    )

    factura_ref = models.CharField(
        _("Referencia Factura"),
        max_length=50,
        blank=True,
        help_text=_("Numero o Codigo de la factura asociada"),
    )

    factura_costo = models.ForeignKey(
        "facturas.Factura",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proyectos_asociados",
        verbose_name=_("Factura (Centro de Costos)"),
        help_text=_("Factura que actua como centro de costos para este proyecto"),
    )
    factura_costo_numero = models.CharField(
        _("Numero Factura (Snapshot)"),
        max_length=50,
        blank=True,
        help_text=_("Snapshot del numero de la factura para evitar FK en listados"),
    )

    # --- COTIZACION (PLAN_PROYECTOS_FASE_2_COTIZACION_RECURSOS_PRESUPUESTO,
    # Decision A): vinculo DIRECTO Proyecto -> Cotizacion, reemplaza como SSoT
    # de Planeacion el vinculo indirecto historico Proyecto -> Factura ->
    # cotizacion_uuid (factura_costo arriba, que se conserva solo por
    # compatibilidad). Excepcion deliberada al principio Zero-Coupling del
    # encabezado de este archivo -- el plan la pide explicitamente como FK
    # real, no como soft-reference, por la misma razon que OrdenCompra.
    # proyecto es FK real desde Compras: PROTECT evita que una Cotizacion
    # usada como base de Planeacion se elimine por accidente. `unique=True`
    # impone la regla "una Cotizacion APROBADA no puede ser la cotizacion
    # principal de mas de un Proyecto" (Fase 1 del plan).
    # OneToOneField == ForeignKey(unique=True) en BD (el CRM usaba la FK y
    # Django avisaba fields.W342); el accesor inverso no se usa en ningun lado.
    cotizacion = models.OneToOneField(
        "cotizaciones.Cotizacion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="proyecto_asociado",
        verbose_name=_("Cotizacion"),
        help_text=_(
            "Cotizacion APROBADA vinculada como fuente de recursos/presupuesto "
            "de la fase de Planeacion. Solo se asigna via las acciones "
            "vincular-cotizacion/desvincular-cotizacion (nunca PATCH directo)."
        ),
    )

    # --- ViNCULO CON INVENTARIO (Pull Model / DSV) ---
    servicio_asociado = models.ForeignKey(
        "inventario.Servicio",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="proyectos_ejecucion",
        verbose_name=_("Servicio Asociado"),
        help_text=_(
            "Servicio del catalogo/portafolio (campo legacy, no usar en formularios nuevos)"
        ),
    )
    movimiento_inventario_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("Movimiento de Inventario"),
        help_text=_("UUID del MovimientoInventario vinculado (Soft Reference Kardex)."),
    )

    valor_contrato_proyectado = models.DecimalField(
        _("Valor Contrato Proyectado"), max_digits=15, decimal_places=2, default=0
    )

    # --- RESPONSABLES (WORKFLOW - Referencias Desacopladas) ---
    responsable_comercial_id = models.IntegerField(
        null=True, blank=True, help_text=_("ID referencial comercial (Fase: Inicio)")
    )
    responsable_comercial_nombre = models.CharField(
        max_length=150, blank=True, help_text=_("Snapshot responsable comercial")
    )

    responsable_tecnico_id = models.IntegerField(
        null=True, blank=True, help_text=_("ID referencial tecnico (Fase: Planeacion)")
    )
    responsable_tecnico_nombre = models.CharField(
        max_length=150, blank=True, help_text=_("Snapshot responsable tecnico")
    )

    responsable_operativo_id = models.IntegerField(
        null=True, blank=True, help_text=_("ID referencial operativo (Fase: Ejecucion)")
    )
    responsable_operativo_nombre = models.CharField(
        max_length=150, blank=True, help_text=_("Snapshot responsable operativo")
    )

    responsable_administrativo_id = models.IntegerField(
        null=True, blank=True, help_text=_("ID referencial administrativo (Fase: Cierre)")
    )
    responsable_administrativo_nombre = models.CharField(
        max_length=150, blank=True, help_text=_("Snapshot responsable administrativo")
    )

    responsable_actual_id = models.IntegerField(
        null=True, blank=True, help_text=_("ID referencial del responsable actual")
    )
    responsable_actual_nombre = models.CharField(
        max_length=150, blank=True, help_text=_("Snapshot responsable actual")
    )

    # --- PROVEEDOR / CONTRATISTA PRINCIPAL (Snapshot - Zero-Coupling) ---
    # PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION, Decision 02:
    # "Contratista/Proveedor Principal" de Fase 1 REUTILIZA este campo ya
    # existente (uno principal por proyecto) -- no se crea una FK/modelo
    # nuevo. El nombre interno se conserva por compatibilidad; la UI/label
    # de Fase 1 lo presenta como "Contratista / Proveedor Principal".
    proveedor_id = models.IntegerField(
        _("ID Proveedor"),
        null=True,
        blank=True,
        help_text=_("ID referencial del sistema de proveedores (Soft Reference)"),
    )
    proveedor_nombre = models.CharField(
        _("Nombre Proveedor"),
        max_length=200,
        blank=True,
        help_text=_("Snapshot del nombre del proveedor para evitar FK"),
    )

    # --- SUPERVISOR DEL PROYECTO (Snapshot - Zero-Coupling) ---
    # PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION, Decision 01:
    # viene de apps.empleados, limitado a empleados activos (DSV via
    # EmpleadoSelector, mismo patron que responsable_*). Concepto distinto de
    # responsable_operativo_id/responsable_tecnico_id -- no se reutilizan
    # esos campos (Seccion 6.2 del plan).
    supervisor_id = models.IntegerField(
        _("ID Supervisor"),
        null=True,
        blank=True,
        help_text=_("ID referencial del empleado supervisor (Soft Reference)"),
    )
    supervisor_nombre = models.CharField(
        _("Nombre Supervisor"),
        max_length=200,
        blank=True,
        help_text=_("Snapshot del nombre del supervisor para evitar FK"),
    )

    # --- DOCUMENTACIoN ---
    contrato_archivo = models.FileField(upload_to="proyectos/contratos/", null=True, blank=True)
    acta_inicio_archivo = models.FileField(upload_to="proyectos/actas/", null=True, blank=True)
    cronograma_archivo = models.FileField(upload_to="proyectos/cronogramas/", null=True, blank=True)

    fecha_inicio = models.DateField(_("Fecha de Inicio"), null=True, blank=True)
    fecha_fin_estimada = models.DateField(_("Fecha Fin Estimada"), null=True, blank=True)

    # --- INDICADORES FINANCIEROS (Modelo Anemico) ---
    costo_mano_obra_real = models.DecimalField(
        max_digits=15, decimal_places=2, default=0, help_text=_("Calculado por services.py")
    )
    costo_materiales_real = models.DecimalField(
        max_digits=15, decimal_places=2, default=0, help_text=_("Calculado por services.py")
    )
    costo_gastos_real = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0,
        help_text=_(
            "Calculado por services.py -- suma de DocumentoSoporte.subtotal asociados (GASTOS_PROYECTOS_01)"
        ),
    )
    utilidad_estimada = models.DecimalField(
        max_digits=15, decimal_places=2, default=0, help_text=_("Calculado por services.py")
    )
    margen_rentabilidad = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, help_text=_("Calculado por services.py")
    )

    # --- INDICADORES PLANEADOS (v3.5.2 - Presupuesto Manual) ---
    costo_planeado_total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0,
        help_text=_("Suma de ItemPresupuestoProyecto - Zero Waste cache"),
    )
    utilidad_planeada = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0,
        help_text=_("valor_contrato - costo_planeado_total"),
    )
    margen_planeado = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        help_text=_("utilidad_planeada / valor_contrato * 100"),
    )

    # --- ENTREGABLES FINALES ---
    porcentaje_avance = models.PositiveIntegerField(_("Porcentaje Avance"), default=0)
    fecha_cierre_real = models.DateField(_("Fecha Cierre Real"), null=True, blank=True)
    acta_entrega_archivo = models.FileField(upload_to="proyectos/entregas/", null=True, blank=True)
    informe_final_archivo = models.FileField(upload_to="proyectos/finales/", null=True, blank=True)

    # --- FASE 1: ALCANCE VENDIDO (plan de reestructuracion del flujo) ---
    alcance_vendido = models.TextField(
        _("Alcance vendido"),
        blank=True,
        default="",
        help_text=_("Que se vendio exactamente y que exclusiones aplica."),
    )

    # --- FASE 1: FICHA DE ALCANCE Y CONDICIONES DE EJECUCION (PLAN_ALCANCE_PROYECTO_ERP_SINTEL) ---
    # Todo nullable/vacio: los proyectos existentes no se rellenan con datos supuestos. Las fechas del
    # compromiso son `fecha_inicio` y `fecha_fin_estimada` (decision del usuario 2026-12-09: una sola
    # fecha, sin duplicarlas). `alcance_vendido` es el «alcance detallado y limites» (la columna no
    # se renombra). Las reglas viven en services/alcance_service.py; nunca en serializer/JS/template.
    # Quien recibe la instalacion (dato del proyecto: no crea ningun cliente maestro).
    receptor_tipo = models.CharField(
        _("Quien recibe la instalacion"),
        max_length=15,
        choices=catalogos_alcance.RECEPTOR_TIPOS,
        blank=True,
        default="",
        help_text=_("Vacio = el cliente contractual."),
    )
    receptor_nombre = models.CharField(_("Nombre de quien recibe"), max_length=200, blank=True)
    contacto_sitio_nombre = models.CharField(_("Encargado en sitio"), max_length=150, blank=True)
    contacto_sitio_cargo = models.CharField(_("Cargo del encargado"), max_length=100, blank=True)
    contacto_sitio_telefono = models.CharField(
        _("Telefono del encargado"), max_length=30, blank=True
    )
    contacto_sitio_email = models.EmailField(_("Correo del encargado"), blank=True)
    # Ubicacion de la instalacion: una sola por proyecto. Es dato del proyecto (queda congelado aunque
    # luego cambie la direccion maestra del cliente) y NO es la sede de SINTEL (`sede`).
    trabajo_presencial = models.BooleanField(_("Trabajo presencial"), default=True)
    sitio_motivo_no_presencial = models.TextField(_("Por que no es presencial"), blank=True)
    sitio_direccion = models.CharField(
        _("Direccion exacta de la instalacion"), max_length=255, blank=True
    )
    sitio_complemento = models.CharField(
        _("Complemento de la direccion"), max_length=255, blank=True
    )
    sitio_municipio = models.CharField(_("Municipio del sitio"), max_length=100, blank=True)
    sitio_departamento = models.CharField(_("Departamento del sitio"), max_length=100, blank=True)
    sitio_pais = models.CharField(
        _("Pais del sitio"), max_length=60, blank=True, default="Colombia"
    )
    sitio_area = models.CharField(_("Area o punto de intervencion"), max_length=255, blank=True)
    sitio_instrucciones_ingreso = models.TextField(_("Instrucciones de ingreso"), blank=True)
    # Horario autorizado por el cliente.
    horario_inicio = models.TimeField(_("Hora de inicio autorizada"), null=True, blank=True)
    horario_fin = models.TimeField(_("Hora de fin autorizada"), null=True, blank=True)
    dias_autorizados = models.JSONField(_("Dias autorizados"), default=list, blank=True)
    horario_por_coordinar = models.BooleanField(_("Horario por coordinar"), default=False)
    horario_restricciones = models.TextField(_("Restricciones y ventanas de trabajo"), blank=True)
    requiere_coordinacion_previa = models.BooleanField(
        _("Requiere coordinacion previa para ingresar"), default=False
    )
    aviso_previo_horas = models.PositiveSmallIntegerField(
        _("Aviso previo (horas)"), null=True, blank=True
    )
    # Tipo de trabajo y condiciones CONOCIDAS al vender. No reemplaza ATS, permisos diligenciados, EPP
    # ni el checklist SST de la Fase 2; el nivel de riesgo lo valida SST alla (no se pide aqui).
    tipos_trabajo = models.JSONField(_("Tipos de trabajo"), default=list, blank=True)
    tipo_trabajo_otro = models.CharField(_("Otro tipo de trabajo"), max_length=200, blank=True)
    modalidad_trabajo = models.CharField(
        _("Modalidad de trabajo"),
        max_length=10,
        choices=catalogos_alcance.MODALIDADES_TRABAJO,
        blank=True,
        default="",
    )
    condiciones_alturas = models.TextField(_("Condiciones del trabajo en alturas"), blank=True)
    requiere_permisos_especiales = models.BooleanField(
        _("Requiere permisos especiales"), null=True, blank=True
    )
    permisos_especiales = models.JSONField(_("Permisos especiales"), default=list, blank=True)
    permiso_otro = models.CharField(_("Otro permiso"), max_length=200, blank=True)
    observaciones_riesgo = models.TextField(_("Observaciones de riesgo"), blank=True)
    # Compromisos.
    actividades_comprometidas = models.TextField(_("Actividades comprometidas"), blank=True)
    responsabilidades_cliente = models.TextField(
        _("Responsabilidades del cliente o tercero"), blank=True
    )
    exclusiones = models.TextField(_("Exclusiones expresas"), blank=True)
    criterios_aceptacion = models.TextField(_("Criterios de aceptacion"), blank=True)
    supuestos_alcance = models.TextField(_("Condiciones y supuestos"), blank=True)
    # Linea base: se crea al pasar a Planeacion (version 1); despues cada cambio es otra version.
    alcance_version = models.PositiveIntegerField(
        _("Version del alcance"), default=0, editable=False
    )
    alcance_confirmado_en = models.DateTimeField(
        _("Alcance confirmado en"), null=True, blank=True, editable=False
    )

    # --- FASE 4: CIERRE, BALANCE Y MEJORA (plan de reestructuracion del flujo) ---
    observaciones_cierre = models.TextField(_("Observaciones de cierre"), blank=True, default="")
    resumen_administrativo = models.TextField(_("Resumen administrativo"), blank=True, default="")
    retroalimentacion = models.TextField(
        _("Retroalimentacion del proyecto"),
        blank=True,
        default="",
        help_text=_("Que salio bien, desviaciones de presupuesto/tiempo y causas raiz."),
    )
    acciones_mejora = models.JSONField(
        _("Acciones de mejora"),
        default=list,
        blank=True,
        help_text=_('Lista de compromisos: [{"accion": str, "responsable": str, "tipo": str}].'),
    )
    tiempo_real_dias = models.PositiveIntegerField(_("Tiempo real (dias)"), null=True, blank=True)
    cierre_definitivo_en = models.DateTimeField(
        _("Cierre definitivo"),
        null=True,
        blank=True,
        editable=False,
        help_text=_("Momento en que se cerro definitivamente (Fase 4). Despues es solo lectura."),
    )

    # --- ESTADO ---
    fase_actual = models.CharField(
        _("Fase Actual"), max_length=20, choices=FASES, default="BORRADOR"
    )
    estado_tarea = models.CharField(
        _("Estado de Tarea"), max_length=20, choices=ESTADO_TAREA, default="PENDIENTE"
    )

    # Gobernanza: plantilla del tipo de servicio con la que nacio el proyecto y copia congelada de
    # sus reglas (editar la plantilla no cambia los proyectos ya creados). Nullable solo por el
    # historico: la obligatoriedad se exige en serializer + servicio.
    plantilla = models.ForeignKey(
        "proyectos.PlantillaProyecto",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proyectos",
        verbose_name=_("Plantilla de gobernanza"),
    )
    plantilla_snapshot = models.JSONField(null=True, blank=True, editable=False)

    # Sede: vinculacion para indicadores y KPIs por sede (DT-SEDE-03).
    sede = models.ForeignKey(
        "empresa.Sede",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proyectos",
        verbose_name=_("Sede"),
        help_text=_(
            "Sede de la empresa donde se ejecuta el proyecto. "
            "Opcional: si no se asigna aplica a toda la empresa."
        ),
        db_index=True,
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Proyecto")
        verbose_name_plural = _("Proyectos")
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["codigo"],
                condition=models.Q(codigo__gt=""),
                name="uniq_proyecto_codigo",
            )
        ]
        indexes = [
            models.Index(fields=["fase_actual"]),
            models.Index(fields=["cliente_id"]),
            models.Index(fields=["responsable_actual_id"]),
            models.Index(fields=["proveedor_id"]),
        ]

    # Estado general de cara al usuario, DERIVADO de la fase (decision del usuario 2026-11-15, D3
    # del PLAN_ACCION_CORRECCION_APP_PROYECTOS): se mapea sobre los estados existentes, sin columna
    # nueva. "Por iniciar" mientras es borrador/oportunidad; "En proceso" desde que arranca (INICIO)
    # hasta Ejecucion; "Cerrado" al llegar a la fase de Cierre.
    ESTADO_GENERAL_LABELS = {
        "POR_INICIAR": _("Por iniciar"),
        "EN_PROCESO": _("En proceso"),
        "CERRADO": _("Cerrado"),
    }

    @property
    def estado_general(self) -> str:
        if self.fase_actual == "BORRADOR":
            return "POR_INICIAR"
        if self.fase_actual == "CIERRE" and self.cierre_definitivo_en:
            return "CERRADO"
        return "EN_PROCESO"

    @property
    def estado_general_display(self) -> str:
        return str(self.ESTADO_GENERAL_LABELS.get(self.estado_general, self.estado_general))

    @property
    def movimiento_referencia(self):
        if not self.movimiento_inventario_uuid:
            return None
        try:
            from apps.inventario.services.selectors import MovimientoInventarioSelector

            mov = MovimientoInventarioSelector.get_detail(
                movimiento_uuid=self.movimiento_inventario_uuid
            )
            item_nombre = ""
            item_codigo = ""
            item_tipo = ""
            if mov.producto:
                item_nombre = mov.producto.nombre
                item_codigo = mov.producto.codigo
                item_tipo = "PRODUCTO"
            elif mov.activo_fijo:
                item_nombre = mov.activo_fijo.nombre
                item_codigo = mov.activo_fijo.codigo
                item_tipo = "ACTIVO_FIJO"
            return {
                "tipo": mov.tipo,
                "tipo_display": mov.get_tipo_display(),
                "item_tipo": item_tipo,
                "item_nombre": item_nombre,
                "item_codigo": item_codigo,
                "cantidad": float(mov.cantidad or 0),
            }
        except Exception:
            return None

    def __str__(self):
        return f"{self.nombre} ({self.codigo})"


class DocumentoProyecto(BaseModel):
    """
    Expediente documental del proyecto (Ciclo de Vida Controlado v4.0).

    Un proyecto puede tener multiples documentos por tipo a lo largo de su
    ciclo de vida. Para los tipos de "unico vigente" (todos salvo
    DOCUMENTO_EJECUCION), subir uno nuevo del mismo tipo desactiva
    (activo=False) el anterior en la misma transaccion -- nunca se duplica
    silenciosamente el requisito de un gate de fase, y el archivo viejo se
    conserva (no se borra fisicamente).

    Archivo almacenado en `documentos_storage` (PRIVATE_MEDIA_ROOT), NUNCA en
    MEDIA_ROOT -- nginx sirve /media/ publicamente sin autenticacion, y estos
    documentos (ordenes de compra, autorizaciones, actas) son mas sensibles
    que el resto de archivos del sistema. Solo se sirven via el endpoint de
    descarga autenticado que valida proyecto_id + uuid.
    """

    class TipoDocumento(models.TextChoices):
        ORDEN_COMPRA = "ORDEN_COMPRA", _("Orden de Compra")
        ORDEN_PEDIDO = "ORDEN_PEDIDO", _("Orden de Pedido")
        AUTORIZACION = "AUTORIZACION", _("Autorizacion")
        COTIZACION_APROBADA = "COTIZACION_APROBADA", _("Cotizacion Aprobada")
        ACTA_INICIO = "ACTA_INICIO", _("Acta de Inicio")
        CRONOGRAMA = "CRONOGRAMA", _("Cronograma")
        DOCUMENTO_EJECUCION = "DOCUMENTO_EJECUCION", _("Documento de Ejecucion")
        ACTA_ENTREGA = "ACTA_ENTREGA", _("Acta de Entrega")
        INFORME_FINAL = "INFORME_FINAL", _("Informe Final")

    # Tipos que admiten multiples documentos activos simultaneamente. El resto
    # son de "unico vigente": subir uno nuevo desactiva el anterior.
    TIPOS_MULTIPLES = {TipoDocumento.DOCUMENTO_EJECUCION}

    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="documentos",
        verbose_name=_("Proyecto"),
    )

    fase = models.CharField(
        _("Fase"),
        max_length=20,
        choices=Proyecto.FASES,
        help_text=_("Fase del ciclo de vida a la que corresponde este documento"),
    )
    tipo_documento = models.CharField(
        _("Tipo de Documento"),
        max_length=30,
        choices=TipoDocumento.choices,
    )
    nombre = models.CharField(_("Nombre"), max_length=200, blank=True)
    archivo = models.FileField(
        _("Archivo"),
        upload_to="proyectos/documentos/%Y/%m/",
        storage=_documentos_storage,
    )
    fecha_documento = models.DateField(_("Fecha del Documento"), null=True, blank=True)
    observaciones = models.TextField(_("Observaciones"), blank=True)
    subido_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="documentos_proyecto_subidos",
        verbose_name=_("Subido por"),
    )
    activo = models.BooleanField(_("Activo"), default=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Documento de Proyecto")
        verbose_name_plural = _("Documentos de Proyecto")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["proyecto", "tipo_documento", "activo"]),
        ]

    def __str__(self):
        return f"{self.get_tipo_documento_display()} - {self.proyecto.nombre}"


class HistorialFaseProyecto(BaseModel):
    """
    Historial append-only de cambios de fase del proyecto (Ciclo de Vida
    Controlado v4.0). Clon del patron ya probado en produccion:
    apps.cotizaciones.models.CotizacionHistorialEstado.

    Se crea EXCLUSIVAMENTE dentro de la misma transaccion atomica que el
    cambio de fase real (ver services/business_service.py::cambiar_fase_proyecto).
    No existe ningun update/delete expuesto para esta tabla en el Service
    Layer -- solo creacion y lectura.
    """

    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="historial_fases",
        verbose_name=_("Proyecto"),
    )

    fase_anterior = models.CharField(_("Fase Anterior"), max_length=20, blank=True, default="")
    fase_nueva = models.CharField(_("Fase Nueva"), max_length=20)
    usuario = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cambios_fase_proyecto",
        verbose_name=_("Usuario"),
    )
    motivo = models.TextField(_("Motivo"), blank=True, default="")

    class Meta(BaseModel.Meta):
        verbose_name = _("Historial de Fase")
        verbose_name_plural = _("Historial de Fases")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["proyecto", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.proyecto.nombre}: {self.fase_anterior} -> {self.fase_nueva}"


class AlcanceProyectoVersion(BaseModel):
    """
    Historial append-only del alcance confirmado del proyecto (PLAN_ALCANCE_PROYECTO_ERP_SINTEL §7).

    La version 1 (CONFIRMACION) se crea al pasar a Planeacion y es la linea base; despues, cada cambio
    del alcance crea otra version con el motivo, el tipo de cambio, la referencia de aprobacion del
    cliente (cuando aplica: el sistema nunca la da por hecha) y el antes/despues de cada campo.
    No existe update ni delete en el Service Layer.
    """

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="versiones_alcance",
        verbose_name=_("Proyecto"),
    )
    version = models.PositiveIntegerField(_("Version"))
    tipo_cambio = models.CharField(
        _("Tipo de cambio"), max_length=20, choices=catalogos_alcance.TIPOS_CAMBIO_ALCANCE
    )
    motivo = models.TextField(_("Motivo"), blank=True, default="")
    referencia_aprobacion = models.CharField(
        _("Referencia de aprobacion del cliente"), max_length=255, blank=True, default=""
    )
    usuario = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="versiones_alcance_proyecto",
        verbose_name=_("Usuario"),
    )
    cambios = models.JSONField(
        _("Cambios"),
        default=dict,
        blank=True,
        help_text=_('{campo: {"antes": ..., "despues": ...}}; vacio en la linea base.'),
    )
    contenido = models.JSONField(
        _("Contenido completo del alcance en esta version"), default=dict, blank=True
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Version del alcance")
        verbose_name_plural = _("Versiones del alcance")
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["proyecto", "version"], name="uniq_alcance_version_por_proyecto"
            )
        ]

    def __str__(self):
        return f"{self.proyecto_id} v{self.version} ({self.tipo_cambio})"


class ProyectoFacturaVenta(BaseModel):
    """
    Vinculo 1:N entre Proyecto y Factura de Venta (PLAN_AJUSTE_CICLO_
    PROYECTOS_FASE_1_VIABILIDAD_APROBACION, Secciones 8-11). Reemplaza como
    SSoT del "valor vendido" al vinculo singular historico `factura_costo`
    (que se conserva intacto, solo por compatibilidad -- Seccion 9 del plan:
    "NO repurposear factura_costo").

    Soft-reference a Factura via `factura_uuid` (Pull Model, mismo patron
    que `DocumentoSoporte.proyecto_uuid`/`cotizacion_item_uuid`) -- Proyectos
    nunca FK directa a Facturas aqui. `factura_numero` es snapshot solo para
    listados rapidos; los datos reales (estado, total, cliente) se resuelven
    en vivo desde Facturas en el Service Layer, nunca se cachean en esta
    tabla (evita que una Factura anulada/editada despues de vincularse quede
    con datos obsoletos aqui).
    """

    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="facturas_venta_proyecto",
        verbose_name=_("Proyecto"),
    )

    factura_uuid = models.UUIDField(
        db_index=True,
        verbose_name=_("Factura de Venta"),
        help_text=_("Soft reference a facturas.Factura (naturaleza=VENTA, estado=ACEPTADA)."),
    )
    factura_numero = models.CharField(
        _("Numero Factura (Snapshot)"),
        max_length=200,
        blank=True,
        help_text=_("Snapshot del numero de factura para listados rapidos."),
    )

    vinculado_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="facturas_venta_vinculadas",
        verbose_name=_("Vinculado por"),
    )
    fecha_vinculacion = models.DateTimeField(auto_now_add=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Factura de Venta del Proyecto")
        verbose_name_plural = _("Facturas de Venta del Proyecto")
        ordering = ["-fecha_vinculacion"]
        constraints = [
            models.UniqueConstraint(
                fields=["proyecto", "factura_uuid"],
                name="uniq_proyecto_factura_venta",
            )
        ]
        indexes = [
            models.Index(fields=["proyecto"]),
            models.Index(fields=["factura_uuid"]),
        ]

    def __str__(self):
        return f"{self.proyecto.nombre}: {self.factura_numero or self.factura_uuid}"


class AsignacionPersonal(BaseModel):
    """
    Registro de Talento Humano asignado al proyecto.
    Desacoplado del modulo de Empleados.
    """

    ROLES = [
        ("TECNICO", _("Tecnico Operativo")),
        ("AYUDANTE", _("Ayudante / Auxiliar")),
        ("RESIDENTE", _("Ingeniero Residente")),
        ("SISOMA", _("Inspector SST")),
    ]

    proyecto = models.ForeignKey(Proyecto, on_delete=models.CASCADE, related_name="equipo_trabajo")

    # --- Referencia desacoplada ---
    empleado_id = models.IntegerField(
        _("ID Empleado"), null=True, blank=True, help_text=_("ID referencial del empleado")
    )
    nombre_colaborador = models.CharField(
        _("Nombre Colaborador"), max_length=150, help_text=_("Snapshot al momento de asignar")
    )

    rol = models.CharField(_("Rol"), max_length=20, choices=ROLES, default="TECNICO")

    fecha_asignacion = models.DateField(_("Fecha Asignacion"))
    fecha_fin_asignacion = models.DateField(_("Fecha Fin Asignacion"), null=True, blank=True)

    # --- Financieros ---
    horas_totales_registradas = models.DecimalField(
        _("Horas Totales"), max_digits=10, decimal_places=2, default=0
    )
    costo_hora = models.DecimalField(
        _("Costo por Hora"), max_digits=12, decimal_places=2, default=0
    )
    costo_total_asignacion = models.DecimalField(
        _("Costo Total"), max_digits=15, decimal_places=2, default=0
    )

    activo = models.BooleanField(_("Activo"), default=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Asignacion Personal")
        verbose_name_plural = _("Equipo de Trabajo")
        indexes = [
            models.Index(fields=["proyecto"]),
            models.Index(fields=["empleado_id"]),
        ]

    def __str__(self):
        return f"{self.nombre_colaborador} - {self.get_rol_display()}"


class PedidoProyecto(BaseModel):
    """
    Encabezado de Solicitud de Recursos.
    Desacoplado de Proveedores e Inventario.
    """

    TIPO = [
        ("MATERIALES", _("Materiales")),
        ("EQUIPOS", _("Equipos")),
        ("HERRAMIENTAS", _("Herramientas")),
    ]
    FUENTE = [
        ("PROVEEDOR", _("Proveedor")),
        ("EMPLEADO", _("Reembolso")),
        ("ALMACEN", _("Interno")),
    ]
    ESTADO = [
        ("BORRADOR", _("Borrador")),
        ("SOLICITADO", _("Solicitado")),
        ("APROBADO", _("Aprobado")),
        ("RECHAZADO", _("Rechazado")),
    ]

    proyecto = models.ForeignKey(Proyecto, on_delete=models.CASCADE, related_name="pedidos")

    # Solicitante: operador que solicita los recursos
    solicitante = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos_realizados",
        verbose_name=_("Solicitante"),
        help_text=_("Operador que solicita los recursos"),
    )

    tipo_recurso = models.CharField(_("Tipo de Recurso"), max_length=20, choices=TIPO)
    fuente_suministro = models.CharField(
        _("Fuente de Suministro"), max_length=20, choices=FUENTE, default="PROVEEDOR"
    )

    # --- Referencias Desacopladas ---
    proveedor_id = models.IntegerField(
        _("ID Proveedor"),
        null=True,
        blank=True,
        help_text=_("ID referencial si existe modulo de proveedores"),
    )
    proveedor_nombre = models.CharField(
        _("Nombre Proveedor/Tienda"),
        max_length=200,
        blank=True,
        help_text=_("Snapshot del proveedor"),
    )
    empleado_encargado_nombre = models.CharField(
        _("Encargado"), max_length=150, blank=True, help_text=_("Quien gestiona el recurso")
    )

    fecha_solicitud = models.DateField(_("Fecha Solicitud"), auto_now_add=True)
    estado = models.CharField(_("Estado"), max_length=20, choices=ESTADO, default="BORRADOR")
    observaciones = models.TextField(_("Observaciones"), blank=True)
    archivo_adjunto = models.FileField(upload_to="proyectos/pedidos/", null=True, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Pedido de Proyecto")
        verbose_name_plural = _("Pedidos de Proyecto")
        ordering = ["-fecha_solicitud"]
        indexes = [
            models.Index(fields=["proyecto"]),
            models.Index(fields=["proveedor_id"]),
        ]

    def __str__(self):
        return f"Pedido #{self.id} - {self.proyecto.nombre}"


class ItemPedido(BaseModel):
    """
    Detalle de linea de pedido. Estrictamente datos, sin relaciones a Inventario.
    """

    pedido = models.ForeignKey(PedidoProyecto, on_delete=models.CASCADE, related_name="items")

    # --- Referencia Desacoplada ---
    material_ref = models.CharField(
        _("Referencia/SKU"),
        max_length=50,
        blank=True,
        help_text=_("SKU o ID del material referencial"),
    )
    nombre_material = models.CharField(_("Nombre Material"), max_length=200)

    cantidad = models.DecimalField(_("Cantidad"), max_digits=10, decimal_places=2)
    unidad_medida = models.CharField(_("Unidad de Medida"), max_length=20)
    precio_unitario = models.DecimalField(
        _("Precio Unitario"), max_digits=15, decimal_places=2, default=0
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Item de Pedido")
        verbose_name_plural = _("Items de Pedido")
        constraints = [
            models.UniqueConstraint(
                fields=["pedido", "material_ref"],
                condition=models.Q(material_ref__gt=""),
                name="uniq_itempedido_pedido_material_ref",
            )
        ]
        indexes = [
            models.Index(fields=["pedido"]),
            models.Index(fields=["material_ref"]),
        ]

    def __str__(self):
        return f"{self.cantidad} {self.unidad_medida} - {self.nombre_material}"


class ItemPresupuestoProyecto(BaseModel):
    """
    Linea de Presupuesto Manual para Fase 2 (Planeacion).
    Permite desglosar costos planeados por categoria.

    Patron: 1-a-N sobre Proyecto.
    Service Layer gestiona recalculo de totales en proyecto padre.
    """

    class Categoria(models.TextChoices):
        MANO_OBRA = "MANO_OBRA", _("Mano de Obra")
        EQUIPOS = "EQUIPOS", _("Equipos")
        MATERIALES = "MATERIALES", _("Materiales")
        OTROS = "OTROS", _("Otros / Viaticos")

    # WARNING: [ARQ-A1] UUID Lookup Field (AGENTS.md §25)
    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    # --- Relaciones ---
    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="items_presupuesto",
        verbose_name=_("Proyecto"),
    )

    # --- Datos del item ---
    categoria = models.CharField(
        _("Categoria"),
        max_length=20,
        choices=Categoria.choices,
        help_text=_("Mano de Obra, Equipos o Materiales"),
    )
    descripcion = models.CharField(
        _("Descripcion"),
        max_length=300,
        blank=True,
        help_text=_("Ej: Instalacion de cableado, Alquiler de grua, etc."),
    )
    cantidad = models.DecimalField(
        _("Cantidad"), max_digits=10, decimal_places=2, default=1, help_text=_("Cantidad planeada")
    )
    valor_unitario = models.DecimalField(
        _("Valor Unitario"),
        max_digits=15,
        decimal_places=2,
        default=0,
        help_text=_("Valor por unidad"),
    )
    subtotal = models.DecimalField(
        _("Subtotal"),
        max_digits=15,
        decimal_places=2,
        default=0,
        help_text=_("cantidad x valor_unitario (calculado en service layer)"),
    )

    # --- Trazabilidad de origen (PLAN_PROYECTOS_FASE_2_COTIZACION_RECURSOS_
    # PRESUPUESTO, Fase 12/18): un item puede venir de captura manual o de
    # la sincronizacion con la Cotizacion vinculada al Proyecto. Nunca se
    # mezclan en el mismo registro -- `sincronizar_desde_cotizacion()`
    # (presupuesto_service.py) hace upsert SOLO sobre origen=COTIZACION,
    # dejando origen=MANUAL siempre intacto.
    class Origen(models.TextChoices):
        MANUAL = "MANUAL", _("Manual")
        COTIZACION = "COTIZACION", _("Cotizacion")

    origen = models.CharField(
        _("Origen"),
        max_length=20,
        choices=Origen.choices,
        default=Origen.MANUAL,
        db_index=True,
        help_text=_("MANUAL (captura directa) o COTIZACION (sincronizado)."),
    )
    # Soft reference (sin FK, mismo patron que requisicion_item_uuid en
    # compras) al CotizacionItem origen -- solo tiene valor cuando
    # origen=COTIZACION. Permite upsert idempotente por linea en la
    # sincronizacion sin acoplar este modelo a CotizacionItem.
    cotizacion_item_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text=_("UUID del CotizacionItem origen cuando origen=COTIZACION."),
    )

    # --- Fase 2 (Planeacion operativa): abastecimiento. Referencias blandas (sin FK) a
    # proveedores y compras, mismo patron zero-coupling del resto del modelo.
    proveedor_asignado_id = models.IntegerField(
        _("Proveedor sugerido (ID)"), null=True, blank=True, db_index=True
    )
    proveedor_asignado_nombre = models.CharField(
        _("Proveedor sugerido"), max_length=255, blank=True, default=""
    )
    costo_planeado_fecha = models.DecimalField(
        _("Costo estimado a la fecha"),
        max_digits=15,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=_("Valor unitario cotizado/estimado hoy, para comparar con el valor vendido."),
    )
    requisicion_uuid = models.UUIDField(
        _("Requisicion generada"),
        null=True,
        blank=True,
        db_index=True,
        help_text=_("UUID de la RequisicionCompra creada desde la planeacion."),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Item de Presupuesto")
        verbose_name_plural = _("items de Presupuesto")
        ordering = ["categoria", "id"]
        indexes = [
            models.Index(fields=["proyecto"]),
            models.Index(fields=["categoria"]),
            models.Index(fields=["proyecto", "origen"]),
        ]
        constraints = [
            # Idempotencia de la sincronizacion (Fase 13/19 del plan): nunca
            # puede haber 2 items de presupuesto apuntando al mismo
            # CotizacionItem dentro del mismo proyecto -- el upsert de
            # sincronizar_desde_cotizacion() depende de esta unicidad para
            # decidir UPDATE vs INSERT sin condicion de carrera.
            models.UniqueConstraint(
                fields=["proyecto", "cotizacion_item_uuid"],
                condition=models.Q(cotizacion_item_uuid__isnull=False),
                name="uniq_item_presupuesto_proyecto_cotizacion_item",
            ),
        ]

    def __str__(self):
        return f"{self.get_categoria_display()} - {self.descripcion} ({self.cantidad})"


class CotizacionCostoProyecto(BaseModel):
    """
    Cotizacion de COSTO de Fase 1 (PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_
    VIABILIDAD_APROBACION, Secciones 15-19). NO debe confundirse con
    `cotizaciones.Cotizacion` (oferta comercial al CLIENTE, vinculada
    en Fase 2/Planeacion via `Proyecto.cotizacion`) -- esta representa
    cuanto cuesta EJECUTAR el proyecto segun un PROVEEDOR/contratista,
    capturada manualmente con evidencia en PDF. Permite varias por
    categoria (comparar proveedores) -- no se obliga una unica cotizacion.
    """

    # Mismas categorias que ItemPresupuestoProyecto.Categoria (Seccion 16.1
    # del plan: "Estas son las categorias oficiales" -- se reutiliza el
    # enum existente en vez de duplicarlo).
    Categoria = ItemPresupuestoProyecto.Categoria

    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="cotizaciones_costo",
        verbose_name=_("Proyecto"),
    )

    categoria = models.CharField(_("Categoria"), max_length=20, choices=Categoria.choices)
    descripcion = models.CharField(_("Descripcion"), max_length=300, blank=True)

    # Proveedor (Snapshot - Zero-Coupling, mismo patron que Proyecto.proveedor_*)
    proveedor_id = models.IntegerField(
        _("ID Proveedor"), null=True, blank=True, help_text=_("Soft Reference")
    )
    proveedor_nombre = models.CharField(_("Nombre Proveedor"), max_length=200, blank=True)

    fecha = models.DateField(_("Fecha"), null=True, blank=True)
    numero_documento = models.CharField(_("Numero de Documento"), max_length=100, blank=True)
    valor = models.DecimalField(
        _("Valor"),
        max_digits=15,
        decimal_places=2,
        default=0,
        help_text=_("Valor antes de IVA segun la cotizacion del proveedor."),
    )
    moneda = models.CharField(_("Moneda"), max_length=3, default="COP")

    # PDF en storage privado (mismo PRIVATE_MEDIA_ROOT que DocumentoProyecto
    # -- es evidencia documental de valores comerciales, no un dato publico).
    # Seccion 19 del plan: evidencia documental, NUNCA fuente automatica de
    # valores (sin OCR/IA en esta primera version).
    archivo_pdf = models.FileField(
        upload_to="proyectos/cotizaciones_costo/%Y/%m/",
        storage=_documentos_storage,
        null=True,
        blank=True,
        verbose_name=_("PDF de la cotizacion"),
    )

    observaciones = models.TextField(_("Observaciones"), blank=True)
    activo = models.BooleanField(default=True, db_index=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Cotizacion de Costo")
        verbose_name_plural = _("Cotizaciones de Costo")
        ordering = ["categoria", "-created_at"]
        indexes = [
            models.Index(fields=["proyecto"]),
            models.Index(fields=["proyecto", "categoria"]),
        ]

    def __str__(self):
        return (
            f"{self.proyecto.nombre}: {self.categoria} - {self.proveedor_nombre or 's/proveedor'}"
        )


class InversionProyectoInicio(BaseModel):
    """
    Inversion REAL (costo/compromiso ya incurrido, Decision 06 del plan --
    NO necesariamente desembolsado) registrada en Fase 1 para el analisis
    de viabilidad previo a Planeacion (PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_
    VIABILIDAD_APROBACION, Secciones 20-22).

    Conceptualmente distinta del "Gasto No Facturable" de Fase 3
    (DocumentoSoporte, Seccion 45 del plan): esta representa el analisis
    economico INICIAL que condiciona la aprobacion de Inicio; el gasto de
    Fase 3 es el costo operativo real durante la Ejecucion. No escriben
    sobre la misma tabla.
    """

    Categoria = ItemPresupuestoProyecto.Categoria

    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="inversiones_inicio",
        verbose_name=_("Proyecto"),
    )

    categoria = models.CharField(_("Categoria"), max_length=20, choices=Categoria.choices)
    descripcion = models.CharField(_("Descripcion"), max_length=300, blank=True)
    fecha = models.DateField(_("Fecha"), null=True, blank=True)
    valor = models.DecimalField(_("Valor"), max_digits=15, decimal_places=2, default=0)

    proveedor_id = models.IntegerField(
        _("ID Proveedor"), null=True, blank=True, help_text=_("Soft Reference")
    )
    proveedor_nombre = models.CharField(_("Nombre Proveedor"), max_length=200, blank=True)

    documento_referencia = models.CharField(_("Documento / Referencia"), max_length=200, blank=True)
    observaciones = models.TextField(_("Observaciones"), blank=True)
    activo = models.BooleanField(default=True, db_index=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Inversion de Inicio")
        verbose_name_plural = _("Inversiones de Inicio")
        ordering = ["categoria", "-created_at"]
        indexes = [
            models.Index(fields=["proyecto"]),
            models.Index(fields=["proyecto", "categoria"]),
        ]

    def __str__(self):
        return f"{self.proyecto.nombre}: {self.categoria} - {self.valor}"


class TareaDiariaProyecto(BaseModel):
    """
    Seguimiento de Tareas Diarias (Fase 3 - Ejecucion) v3.5.4

    Permite registrar tareas por periodo (fecha_inicio a fecha_fin) asociadas a un proyecto.
    Validaciones criticas:
    - fecha_inicio <= fecha_fin (rango coherente)
    - [fecha_inicio, fecha_fin] DEBE intersectar con [proyecto.fecha_inicio, proyecto.fecha_fin_estimada]
    - Si proyecto.fase_actual == 'CIERRE', tareas son inmutables (read-only)

    Patron: 1-a-N sobre Proyecto.
    Service Layer gestiona validaciones y persistencia.
    """

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente")
        EN_PROCESO = "EN_PROCESO", _("En Proceso")
        COMPLETADA = "COMPLETADA", _("Completada")
        CANCELADA = "CANCELADA", _("Cancelada")

    class Prioridad(models.TextChoices):
        BAJA = "BAJA", _("Baja")
        NORMAL = "NORMAL", _("Normal")
        ALTA = "ALTA", _("Alta")

    # WARNING: [ARQ-A1] UUID Lookup Field (AGENTS.md §25)
    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    # --- Relaciones ---
    proyecto = models.ForeignKey(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="tareas_diarias",
        verbose_name=_("Proyecto"),
    )

    # --- Datos de la Tarea ---
    fecha_inicio = models.DateField(
        _("Fecha Inicio"),
        help_text=_(
            "Primer dia de la tarea. DEBE estar entre fecha_inicio y fecha_fin_estimada del proyecto"
        ),
    )
    fecha_fin = models.DateField(
        _("Fecha Fin"),
        help_text=_(
            "ultimo dia de la tarea. DEBE ser >= fecha_inicio y dentro del rango del proyecto"
        ),
    )
    titulo = models.CharField(
        _("Titulo"), max_length=200, help_text=_("Descripcion breve de la tarea")
    )
    descripcion = models.TextField(
        _("Descripcion"), blank=True, help_text=_("Detalles completos de la tarea")
    )
    estado = models.CharField(
        _("Estado"), max_length=20, choices=Estado.choices, default=Estado.PENDIENTE
    )
    prioridad = models.CharField(
        _("Prioridad"), max_length=20, choices=Prioridad.choices, default=Prioridad.NORMAL
    )

    # --- Seguimiento ---
    asignado_a = models.CharField(
        _("Asignado a"),
        max_length=150,
        blank=True,
        help_text=_("Snapshot del nombre del empleado (no FK)"),
    )
    notas_progreso = models.TextField(
        _("Notas de Progreso"),
        blank=True,
        help_text=_("Actualizaciones diarias sobre la ejecucion"),
    )
    # Fase 3 (plan de reestructuracion): solicitudes especiales / adicionales en campo, que
    # pueden requerir material o alcance adicional.
    es_solicitud_especial = models.BooleanField(_("Solicitud especial / adicional"), default=False)
    detalle_solicitud = models.TextField(
        _("Detalle de la solicitud"),
        blank=True,
        default="",
        help_text=_("Material o alcance adicional que requiere la solicitud."),
    )

    # --- Bitacora de Ejecucion (Ciclo de Vida Controlado v4.0) ---
    avance = models.PositiveIntegerField(
        _("Avance (%)"),
        null=True,
        blank=True,
        validators=[MaxValueValidator(100)],
        help_text=_("Porcentaje de avance reportado para esta tarea (0-100), opcional"),
    )
    bloqueos = models.TextField(
        _("Bloqueos"),
        blank=True,
        default="",
        help_text=_("Impedimentos u obstaculos reportados en el dia"),
    )
    incidencias = models.TextField(
        _("Incidencias"),
        blank=True,
        default="",
        help_text=_("Incidentes o eventos relevantes reportados en el dia"),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Tarea Diaria")
        verbose_name_plural = _("Tareas Diarias")
        ordering = ["fecha_inicio", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["proyecto", "fecha_inicio", "titulo"],
                name="unique_tarea_por_proyecto_fecha_inicio_titulo",
            )
        ]
        indexes = [
            models.Index(fields=["proyecto", "fecha_inicio"]),
            models.Index(fields=["estado"]),
            models.Index(fields=["fecha_inicio"]),
        ]

    def __str__(self):
        rango = (
            f"{self.fecha_inicio}"
            if self.fecha_inicio == self.fecha_fin
            else f"{self.fecha_inicio} - {self.fecha_fin}"
        )
        return f"[{rango}] {self.titulo} - {self.get_estado_display()}"

    @property
    def fecha(self):
        """Alias legacy de lectura para integraciones anteriores a fecha_inicio/fecha_fin."""
        return self.fecha_inicio


class TareaCorta(BaseModel):
    """
    Seguimiento de Tareas Cortas v3.10.0

    Permite registrar tareas de corta duracion dirigidas a un cliente y
    asignadas a un empleado.
    Validaciones criticas:
    - fecha_inicio <= fecha_fin (rango coherente)
    """

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente")
        EN_PROCESO = "EN_PROCESO", _("En Proceso")
        COMPLETADA = "COMPLETADA", _("Completada")
        CANCELADA = "CANCELADA", _("Cancelada")

    class Prioridad(models.TextChoices):
        BAJA = "BAJA", _("Baja")
        NORMAL = "NORMAL", _("Normal")
        ALTA = "ALTA", _("Alta")

    # UUID Lookup Field (AGENTS.md)
    uuid = models.UUIDField(
        default=uuid_module.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    # --- Relaciones ---
    empleado = models.ForeignKey(
        "empleados.Empleado",
        on_delete=models.PROTECT,
        related_name="tareas_cortas",
        verbose_name=_("Empleado"),
        null=True,
        blank=True,
        help_text=_("Empleado asignado a la tarea corta"),
    )
    cliente = models.ForeignKey(
        "clientes.Cliente",
        on_delete=models.SET_NULL,
        related_name="tareas_cortas",
        verbose_name=_("Cliente"),
        null=True,
        blank=True,
        help_text=_("Cliente destino de la tarea corta"),
    )

    # --- Datos de la Tarea ---
    fecha_inicio = models.DateField(_("Fecha Inicio"), help_text=_("Primer dia de la tarea."))
    fecha_fin = models.DateField(
        _("Fecha Fin"), help_text=_("Ultimo dia de la tarea. DEBE ser >= fecha_inicio")
    )
    titulo = models.CharField(
        _("Titulo"), max_length=200, help_text=_("Descripcion breve de la tarea")
    )
    descripcion = models.TextField(
        _("Descripcion"), blank=True, help_text=_("Detalles completos de la tarea")
    )
    estado = models.CharField(
        _("Estado"), max_length=20, choices=Estado.choices, default=Estado.PENDIENTE
    )
    prioridad = models.CharField(
        _("Prioridad"), max_length=20, choices=Prioridad.choices, default=Prioridad.NORMAL
    )
    notas_progreso = models.TextField(
        _("Notas de Progreso"), blank=True, help_text=_("Notas de avance de la tarea")
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Tarea Corta")
        verbose_name_plural = _("Tareas Cortas")
        ordering = ["fecha_inicio", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["cliente", "empleado", "fecha_inicio", "titulo"],
                name="unique_tarea_corta_por_cliente_empleado_fecha_titulo",
            )
        ]
        indexes = [
            models.Index(fields=["cliente", "fecha_inicio"]),
            models.Index(fields=["empleado", "fecha_inicio"]),
            models.Index(fields=["estado"]),
            models.Index(fields=["fecha_inicio"]),
        ]

    def __str__(self):
        rango = (
            f"{self.fecha_inicio}"
            if self.fecha_inicio == self.fecha_fin
            else f"{self.fecha_inicio} - {self.fecha_fin}"
        )
        return f"[{rango}] {self.titulo} - {self.get_estado_display()}"


class ChecklistPlaneacionProyecto(BaseModel):
    """
    Checklist operativo, documental y de SST de la Fase 2 (Planeacion operativa).
    Uno por proyecto (OneToOne). Los items criticos deben estar CUMPLIDO o NO_APLICA
    para pasar a Ejecucion (gate en `business_service.cambiar_fase_proyecto`).
    """

    class Riesgo(models.TextChoices):
        BAJO = "BAJO", _("Bajo")
        MEDIO = "MEDIO", _("Medio")
        ALTO = "ALTO", _("Alto")
        CRITICO = "CRITICO", _("Critico")

    class Verificacion(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente")
        CUMPLIDO = "CUMPLIDO", _("Cumplido")
        NO_APLICA = "NO_APLICA", _("No aplica")

    # Items verificables (clave -> etiqueta en lenguaje de usuario).
    ITEMS_VERIFICABLES = (
        ("pila_verificada", "Planilla PILA vigente del personal asignado"),
        ("permisos_alturas", "Certificados de trabajo en alturas vigentes"),
        ("permisos_trabajo", "Permisos de trabajo / ingreso exigidos por el cliente"),
        ("epp_completo", "Dotacion y EPP completos"),
        ("escaleras_andamios", "Certificacion/inspeccion de escaleras y andamios"),
        ("ats_charla", "ATS (Analisis de Trabajo Seguro) / charla preoperacional"),
    )

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.OneToOneField(
        Proyecto,
        on_delete=models.CASCADE,
        related_name="checklist_planeacion",
        verbose_name=_("Proyecto"),
    )
    nivel_riesgo_cliente = models.CharField(
        _("Nivel de riesgo del cliente"),
        max_length=10,
        choices=Riesgo.choices,
        default=Riesgo.BAJO,
    )
    cantidad_personal = models.PositiveIntegerField(_("Cantidad de personal requerido"), default=0)
    requiere_alturas = models.BooleanField(_("Requiere trabajo en alturas"), default=False)
    requiere_andamios = models.BooleanField(_("Requiere andamios"), default=False)
    requiere_escaleras = models.BooleanField(_("Requiere escaleras"), default=False)
    herramientas_requeridas = models.TextField(
        _("Herramientas y equipos especiales"), blank=True, default=""
    )

    pila_verificada = models.CharField(
        max_length=10, choices=Verificacion.choices, default=Verificacion.PENDIENTE
    )
    permisos_alturas = models.CharField(
        max_length=10, choices=Verificacion.choices, default=Verificacion.PENDIENTE
    )
    permisos_trabajo = models.CharField(
        max_length=10, choices=Verificacion.choices, default=Verificacion.PENDIENTE
    )
    epp_completo = models.CharField(
        max_length=10, choices=Verificacion.choices, default=Verificacion.PENDIENTE
    )
    escaleras_andamios = models.CharField(
        max_length=10, choices=Verificacion.choices, default=Verificacion.PENDIENTE
    )
    ats_charla = models.CharField(
        max_length=10, choices=Verificacion.choices, default=Verificacion.PENDIENTE
    )
    observaciones = models.TextField(_("Observaciones"), blank=True, default="")

    class Meta(BaseModel.Meta):
        verbose_name = _("Checklist de Planeacion")
        verbose_name_plural = _("Checklists de Planeacion")

    def __str__(self):
        return f"Checklist {self.proyecto_id}"


# ==============================================================================
# FASE 2: VISITA TECNICA Y PLANEACION DE PREINSTALACION
# (INFORME_AUDITORIA_FASE2_VISITA_TECNICA_20261209.md, lote 1)
# La cotizacion es lo VENDIDO; esto documenta lo VERIFICADO en campo. Nada de aqui modifica la
# cotizacion ni el alcance de la Fase 1: las diferencias se muestran y se aprueban aparte. Sin
# precios: los valores se ven solo por enlace a la cotizacion/requisicion de origen.
# ==============================================================================


class VisitaTecnicaProyecto(BaseModel):
    """Visita tecnica al sitio (N por proyecto). REALIZADA exige fecha, tecnico, hallazgos y fotos."""

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", _("Borrador")
        REALIZADA = "REALIZADA", _("Realizada")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.ForeignKey(
        Proyecto, on_delete=models.CASCADE, related_name="visitas_tecnicas"
    )
    estado = models.CharField(
        _("Estado"), max_length=10, choices=Estado.choices, default=Estado.BORRADOR
    )
    fecha_visita = models.DateField(_("Fecha de la visita"), null=True, blank=True)
    tecnico_id = models.IntegerField(_("ID del tecnico"), null=True, blank=True)
    tecnico_nombre = models.CharField(_("Tecnico que visito"), max_length=150, blank=True)
    asistentes = models.TextField(_("Asistentes"), blank=True)
    hallazgos = models.TextField(_("Hallazgos"), blank=True)
    cond_energia = models.TextField(_("Energia electrica"), blank=True)
    cond_conectividad = models.TextField(_("Conectividad / red"), blank=True)
    cond_obra_civil = models.TextField(_("Obra civil / canalizacion"), blank=True)
    cond_acceso = models.TextField(_("Accesos y altura"), blank=True)
    realizada_en = models.DateTimeField(_("Realizada en"), null=True, blank=True, editable=False)

    class Meta(BaseModel.Meta):
        verbose_name = _("Visita tecnica")
        verbose_name_plural = _("Visitas tecnicas")
        ordering = ["-fecha_visita", "-id"]

    def __str__(self):
        return f"Visita {self.fecha_visita or 's/f'} - {self.proyecto_id}"


def _adjunto_visita_ruta(instance, filename):
    return f"proyectos/visitas/{instance.visita.uuid}/{filename}"


class VisitaAdjunto(BaseModel):
    """Foto o plano de la visita (almacenamiento privado; solo por endpoint autenticado)."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    visita = models.ForeignKey(
        VisitaTecnicaProyecto, on_delete=models.CASCADE, related_name="adjuntos"
    )
    archivo = models.FileField(
        _("Archivo"), upload_to=_adjunto_visita_ruta, storage=_documentos_storage, max_length=255
    )
    nombre = models.CharField(_("Nombre"), max_length=200, blank=True)
    zona = models.CharField(_("Zona o ubicacion"), max_length=150, blank=True)
    descripcion = models.CharField(_("Descripcion"), max_length=300, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Adjunto de visita")
        verbose_name_plural = _("Adjuntos de visita")
        ordering = ["id"]


class RecursoPlaneadoProyecto(BaseModel):
    """Lo que se necesita REALMENTE instalar/usar segun la visita. Sin precios (cantidades y enlaces)."""

    class Tipo(models.TextChoices):
        MATERIAL = "MATERIAL", _("Material")
        EQUIPO = "EQUIPO", _("Equipo / dispositivo")
        HERRAMIENTA = "HERRAMIENTA", _("Herramienta")

    class Disponibilidad(models.TextChoices):
        POR_CONFIRMAR = "POR_CONFIRMAR", _("Por confirmar")
        EN_STOCK = "EN_STOCK", _("En stock")
        POR_COMPRAR = "POR_COMPRAR", _("Por comprar")
        ALQUILAR = "ALQUILAR", _("Alquilar")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.ForeignKey(
        Proyecto, on_delete=models.CASCADE, related_name="recursos_planeados"
    )
    tipo = models.CharField(_("Tipo"), max_length=12, choices=Tipo.choices)
    descripcion = models.CharField(_("Descripcion"), max_length=250)
    cantidad_requerida = models.DecimalField(
        _("Cantidad requerida"), max_digits=12, decimal_places=2
    )
    unidad = models.CharField(_("Unidad"), max_length=30, blank=True, default="und")
    disponibilidad = models.CharField(
        _("Disponibilidad"),
        max_length=14,
        choices=Disponibilidad.choices,
        default=Disponibilidad.POR_CONFIRMAR,
    )
    cotizacion_item_uuid = models.UUIDField(
        _("Item de la cotizacion de origen"), null=True, blank=True, db_index=True
    )
    requisicion_uuid = models.UUIDField(_("Solicitud de compra"), null=True, blank=True)
    observaciones = models.CharField(_("Observaciones"), max_length=300, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Recurso planeado")
        verbose_name_plural = _("Recursos planeados")
        ordering = ["tipo", "id"]


class DiferenciaPlaneacionProyecto(BaseModel):
    """Diferencia entre lo cotizado y lo verificado en campo; se calcula, no se escribe a mano.
    Su decision (aprobar/rechazar con motivo) se pierde si cambian las cantidades comparadas."""

    class Tipo(models.TextChoices):
        CANTIDAD = "CANTIDAD", _("Cantidad distinta de la cotizada")
        NUEVO = "NUEVO", _("Recurso no cotizado")
        SIN_VERIFICAR = "SIN_VERIFICAR", _("Cotizado y no verificado en campo")

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente")
        APROBADA = "APROBADA", _("Aprobada")
        RECHAZADA = "RECHAZADA", _("Rechazada")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.ForeignKey(
        Proyecto, on_delete=models.CASCADE, related_name="diferencias_planeacion"
    )
    clave = models.CharField(_("Clave"), max_length=80)
    tipo = models.CharField(_("Tipo"), max_length=14, choices=Tipo.choices)
    descripcion = models.CharField(_("Descripcion"), max_length=250)
    cantidad_cotizada = models.DecimalField(
        _("Cantidad cotizada"), max_digits=12, decimal_places=2, null=True, blank=True
    )
    cantidad_verificada = models.DecimalField(
        _("Cantidad verificada"), max_digits=12, decimal_places=2, null=True, blank=True
    )
    cotizacion_item_uuid = models.UUIDField(null=True, blank=True)
    recurso_uuid = models.UUIDField(null=True, blank=True)
    estado = models.CharField(
        _("Estado"), max_length=10, choices=Estado.choices, default=Estado.PENDIENTE
    )
    decision_motivo = models.TextField(_("Motivo de la decision"), blank=True)
    decidido_por = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="diferencias_planeacion_decididas",
    )
    decidido_en = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Diferencia de planeacion")
        verbose_name_plural = _("Diferencias de planeacion")
        ordering = ["tipo", "id"]
        constraints = [
            models.UniqueConstraint(fields=["proyecto", "clave"], name="uniq_diferencia_por_clave")
        ]


class PendientePlaneacionProyecto(BaseModel):
    """Pendiente de la preinstalacion con responsable; los criticos bloquean el acta."""

    class Estado(models.TextChoices):
        ABIERTO = "ABIERTO", _("Abierto")
        CERRADO = "CERRADO", _("Cerrado")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.ForeignKey(
        Proyecto, on_delete=models.CASCADE, related_name="pendientes_planeacion"
    )
    descripcion = models.CharField(_("Descripcion"), max_length=300)
    responsable = models.CharField(_("Responsable"), max_length=150, blank=True)
    fecha_limite = models.DateField(_("Fecha limite"), null=True, blank=True)
    critico = models.BooleanField(_("Bloquea el acta"), default=False)
    estado = models.CharField(
        _("Estado"), max_length=8, choices=Estado.choices, default=Estado.ABIERTO
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Pendiente de planeacion")
        verbose_name_plural = _("Pendientes de planeacion")
        ordering = ["estado", "fecha_limite", "id"]


def _acta_ruta(instance, filename):
    return f"proyectos/actas/{instance.proyecto.uuid}/{filename}"


class ActaPreinstalacion(BaseModel):
    """Acta de preinstalacion: foto fija de lo que se planea ejecutar (sin precios). Versionada."""

    class Estado(models.TextChoices):
        BORRADOR = "BORRADOR", _("Borrador")
        APROBADA = "APROBADA", _("Aprobada")
        REEMPLAZADA = "REEMPLAZADA", _("Reemplazada")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.ForeignKey(
        Proyecto, on_delete=models.CASCADE, related_name="actas_preinstalacion"
    )
    version = models.PositiveIntegerField(_("Version"))
    estado = models.CharField(
        _("Estado"), max_length=12, choices=Estado.choices, default=Estado.BORRADOR
    )
    contenido = models.JSONField(_("Contenido"), default=dict)
    generada_por = models.ForeignKey(
        "perfil.Perfil", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    aprobada_por = models.ForeignKey(
        "perfil.Perfil", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    aprobada_en = models.DateTimeField(null=True, blank=True)
    pdf = models.FileField(
        _("PDF"),
        upload_to=_acta_ruta,
        storage=_documentos_storage,
        null=True,
        blank=True,
        max_length=255,
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Acta de preinstalacion")
        verbose_name_plural = _("Actas de preinstalacion")
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["proyecto", "version"], name="uniq_acta_version")
        ]


# ==============================================================================
# FASE 2, LOTE 2: DISENO DE INSTALACION (zonas, puntos y planos/fotos por zona)
# ==============================================================================


class ZonaInstalacionProyecto(BaseModel):
    """Zona del sitio donde se instala (piso, area, fachada...) con sus condiciones fisicas."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    proyecto = models.ForeignKey(
        Proyecto, on_delete=models.CASCADE, related_name="zonas_instalacion"
    )
    nombre = models.CharField(_("Zona"), max_length=150)
    ubicacion = models.CharField(
        _("Ubicacion (piso, area, referencia)"), max_length=250, blank=True
    )
    condiciones = models.TextField(_("Condiciones del sitio"), blank=True)
    altura_trabajo_m = models.DecimalField(
        _("Altura de trabajo (m)"), max_digits=5, decimal_places=2, null=True, blank=True
    )
    observaciones = models.TextField(_("Observaciones"), blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Zona de instalacion")
        verbose_name_plural = _("Zonas de instalacion")
        ordering = ["id"]


class PuntoInstalacionProyecto(BaseModel):
    """Dispositivo o elemento a instalar en una zona, con su ubicacion exacta."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    zona = models.ForeignKey(
        ZonaInstalacionProyecto, on_delete=models.CASCADE, related_name="puntos"
    )
    descripcion = models.CharField(_("Dispositivo / elemento"), max_length=250)
    cantidad = models.DecimalField(_("Cantidad"), max_digits=10, decimal_places=2, default=1)
    ubicacion_exacta = models.CharField(_("Ubicacion exacta"), max_length=300, blank=True)
    notas = models.CharField(_("Notas"), max_length=300, blank=True)
    cotizacion_item_uuid = models.UUIDField(
        _("Item de la cotizacion de origen"), null=True, blank=True, db_index=True
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Punto de instalacion")
        verbose_name_plural = _("Puntos de instalacion")
        ordering = ["id"]


def _adjunto_zona_ruta(instance, filename):
    return f"proyectos/zonas/{instance.zona.uuid}/{filename}"


class ZonaAdjunto(BaseModel):
    """Plano o foto de una zona (almacenamiento privado; solo por endpoint autenticado)."""

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, editable=False, db_index=True)
    zona = models.ForeignKey(
        ZonaInstalacionProyecto, on_delete=models.CASCADE, related_name="adjuntos"
    )
    archivo = models.FileField(
        _("Archivo"), upload_to=_adjunto_zona_ruta, storage=_documentos_storage, max_length=255
    )
    nombre = models.CharField(_("Nombre"), max_length=200, blank=True)
    descripcion = models.CharField(
        _("Descripcion / referencia en el plano"), max_length=300, blank=True
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Adjunto de zona")
        verbose_name_plural = _("Adjuntos de zona")
        ordering = ["id"]
