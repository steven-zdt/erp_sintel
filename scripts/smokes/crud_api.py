"""
CRUD por la API de cada recurso que documenta Swagger (/api/docs/). Correr con
scripts/smoke_http.py (runserver propio, usuarios temporales, falla ante cualquier 500).

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\crud_api.py

- Los endpoints salen del esquema OpenAPI (/api/schema/, el mismo que pinta Swagger):
  cada coleccion con POST que tiene ruta de detalle `{uuid}`.
- El payload se arma con el serializer de escritura de la vista (el que drf-spectacular
  documenta en Swagger): campos requeridos con valores validos y FKs resueltas contra un
  registro creado antes en esta corrida o, si no hay, uno existente de la BD dev.
  `PAYLOADS` completa lo que la introspeccion no puede saber (reglas de negocio); sus
  valores pueden ser callables `f(ref)` con `ref("app.Modelo")` -> instancia.
- Fase 1, por recurso: VISOR POST 403 -> ADMIN POST 201 (primero con los campos opcionales
  cargados y, si el servidor los rechaza, con el minimo) -> GET 200 -> VISOR PATCH 403 ->
  PATCH 200 y el GET refleja el cambio y no altera ningun otro campo (JWT, como "Authorize" en
  Swagger). Se repite en varias pasadas para los recursos cuyas FKs dependen de otros creados
  despues.
- Fase 2: VISOR DELETE 403 y luego DELETE en orden inverso de creacion (los hijos antes que el
  padre) -> GET 404.
  Si el borrado choca con la regla "inactivar antes de eliminar", PATCH activo=false y
  reintento.
- `OMITIR` lista lo que no se crea por esta via a proposito, con el motivo.
- Todo lo creado lleva "CRUDAPI"; al final se borra por ORM lo que haya quedado
  (incluido lo que un permiso roto hubiera dejado crear al VISOR).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid as uuidlib

from django.apps import apps
from django.db import models
from django.urls import resolve
from rest_framework import serializers

TAG = "CRUDAPI"
HOY = dt.date.today()
PASADAS = 4

# Recursos que no se crean por esta via (motivo visible en el reporte).
OMITIR = {
    "/api/v1/empresas/certificados-existencia/": "se crea subiendo el PDF del certificado de la Camara de Comercio (multipart; lo cubren sus tests)",
    "/api/v1/bancos/sincronizaciones/": "las crea el sistema al aplicar un pago bancario; nadie las crea a mano (decidido en bancos)",
    "/api/v1/empresas/": "empresa singleton: crear otra rompe el modelo single-tenant",
    "/api/v1/perfil/perfiles/": "el Perfil nace del User (OneToOne perezoso), no por POST",
    "/api/v1/facturas/": "las facturas entran por ingesta UBL (POST valida XML), no por JSON",
    "/api/v1/contabilidad/asientos-contables/": "los genera el Modelo Pull (cubierto por tests)",
    "/api/v1/contabilidad/movimientos-contables/": "viven dentro de un asiento (Modelo Pull)",
    "/api/v1/contabilidad/periodos-contables/": "crear periodos altera la contabilidad dev (tests)",
    "/api/v1/contabilidad/catalogo-niif/": "catalogo fijo NIIF: solo admite codigos oficiales",
    "/api/v1/empresas/mail-inbox-config/": "lo cubre scripts/smokes/mail_inbox_config.py",
    "/api/v1/dashboard/aprobaciones/": "por diseno: las solicitudes las crea el flujo (405)",
    "/api/v1/compras/": "flujo requisicion aprobada -> OC: smokes/compras_flujo.py",
    "/api/v1/compras/requisiciones/": "flujo con items y aprobacion: smokes/compras_flujo.py",
    "/api/v1/compras/recepciones/": "nace de una OC aprobada: smokes/compras_flujo.py",
    "/api/v1/empleados/liquidaciones-prestaciones/": "regla: exige nominas liquidadas del empleado",
    "/api/v1/bancos/soportes-pago/": "solo las crea la busqueda en el buzon (escanear/); sin POST de alta",
    "/api/v1/empresas/declaraciones-dian/": "se crea subiendo el PDF de la declaracion (multipart; lo cubre test_declaraciones_dian)",
    "/api/v1/facturas/conciliacion-dian/": "ejecuta la conciliacion de un lote importado (batch_uuid; lo cubre test_conciliacion_dian)",
    "/api/v1/facturas/propuestas-dian/": "nace de una linea de conciliacion con tipo y motivo (lo cubre test_propuestas_dian)",
    "/api/v1/proveedores/caja-menor/fondos/": "un fondo por mes, no futuro y con el anterior cerrado; no se borra: smokes/caja_menor_flujo.py",
}

# DELETE que por diseno no borra: (campo, valor esperado al releer).
DELETE_LOGICO = {"/api/v1/ventas/": ("estado", "ANULADA")}

# DELETE rechazado por una regla de negocio documentada (texto esperado en la respuesta).
REGLAS_DELETE = {
    "/api/v1/inventario/activos/": "De Baja",
    "/api/v1/proveedores/representantes/": "representante principal",
    "/api/v1/clientes/": "registros vinculados",  # la venta anulada lo sigue referenciando
    # nace con valor_pagado (payload completo) -> PARCIAL; solo se borra la obligacion SIN_PAGO
    "/api/v1/clientes/cartera/": "SIN_PAGO",
    # los traslados no se borran (trazabilidad) y protegen producto y sede
    "/api/v1/inventario/productos/": "Traslado de Inventario",
    "/api/v1/empresas/sedes/": "Traslado de Inventario",
    "/api/v1/gastos/": "anulado antes de eliminar",
}

# Recursos cuyo `activo` solo cambia por una accion dedicada (no por PATCH).
ACCION_DESACTIVAR = {"/api/v1/bancos/cuentas/": "desactivar/"}

_ANIO_LEJANO = 2099  # periodos/extractos de prueba: no chocan con datos reales de la BD dev

# Campos de la respuesta que cambian legitimamente (o se derivan del campo editado) al hacer PATCH
PATCH_IGNORAR = {"updated_at", "fecha_actualizacion", "modified", "was_updated", "message"}
PATCH_IGNORAR_SUFIJOS = ("_nombre", "_display", "nombre_completo")


def _uuid(label):
    return lambda ref: str(ref(label).uuid)


def _pk(label):
    return lambda ref: ref(label).pk


def _propio(label):
    """pk de un registro creado en ESTA corrida; si aun no existe se reintenta en la siguiente pasada.
    Para lo que escribe sobre su padre (consecutivo, totales) y no debe tocar uno real."""

    def valor(ref):
        obj = ref.__self__.creados.get(apps.get_model(label))
        if obj is None:
            raise SinDatos(f"aun no se ha creado {label} en esta corrida")
        return obj.pk

    return valor


def _uuid_propio(label):
    """Como `_propio`, pero el uuid: un movimiento o traslado de prueba no recalcula un producto real."""

    def valor(ref):
        _propio(label)(ref)
        return str(ref.__self__.creados[apps.get_model(label)].uuid)

    return valor


def _sede_mas_antigua(ref):
    """Origen del traslado: una sede distinta de la creada en la corrida (destino)."""
    destino = ref("empresa.Sede")
    sede = (
        apps.get_model("empresa.Sede")
        ._default_manager.exclude(pk=destino.pk)
        .order_by("pk")
        .first()
    )
    if sede is None:  # BD nueva (p. ej. el stack Docker): la red de seguridad la borra
        sede = apps.get_model("empresa.Sede")._default_manager.create(nombre=f"{TAG} sede origen")
    # I-10: solo se solicita un traslado por lo que hay en la sede de origen
    from apps.inventario.models import MovimientoInventario
    from apps.inventario.services.business_service import KardexService

    KardexService.registrar_movimiento(
        producto_id=_propio("inventario.Producto")(ref),
        tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
        cantidad=5,
        sede_id=sede.pk,
    )
    return str(sede.uuid)


PAYLOADS: dict[str, dict] = {
    "/api/v1/clientes/": {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "regimen_tributario": "NO_RESP",
    },
    "/api/v1/clientes/contactos/": {"cliente": _pk("clientes.Cliente")},
    "/api/v1/proveedores/": {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "regimen_tributario": "NO_RESP",
        "representante": {"tipo_documento": "CC", "numero_documento": "10203040"},
    },
    "/api/v1/proveedores/representantes/": {"proveedor_uuid": _uuid("proveedores.Proveedor")},
    "/api/v1/bancos/extractos/": {"anio": _ANIO_LEJANO, "mes": 12},
    "/api/v1/empleados/periodos-nomina/": {
        "periodo_mes": f"{_ANIO_LEJANO}-12",
        "fecha_inicio": f"{_ANIO_LEJANO}-12-01",
        "fecha_fin": f"{_ANIO_LEJANO}-12-31",
        "fecha_pago": f"{_ANIO_LEJANO}-12-31",
    },
    "/api/v1/gastos/resoluciones/": {
        "fecha_resolucion": HOY.isoformat(),
        "fecha_fin": (HOY + dt.timedelta(days=365)).isoformat(),
        "rango_desde": 1,
        "rango_hasta": 100,
    },
    "/api/v1/ventas/resoluciones/": {
        "fecha_resolucion": HOY.isoformat(),
        "fecha_desde": HOY.isoformat(),
        "fecha_hasta": (HOY + dt.timedelta(days=365)).isoformat(),
        "rango_desde": 1,
        "rango_hasta": 100,
    },
    "/api/v1/ventas/": {
        "cliente": _uuid("clientes.Cliente"),
        "fecha_emision": HOY.isoformat(),
        "observaciones": f"{TAG} venta",
        "items": [
            {
                "descripcion": f"{TAG} item",
                "cantidad": "1",
                "precio_unitario": "1000",
                "porcentaje_iva": "19",
            }
        ],
    },
    # El UUID de plantilla que inventa el generador no existe: se deja la vigente del tipo. Exige
    # cliente o tercero, y usa la numeracion de prueba para no gastar un consecutivo real.
    "/api/v1/cotizaciones/": {
        "plantilla_uuid": None,
        "tercero_nombre": f"{TAG} tercero",
        "configuracion": _propio("cotizaciones.ConfiguracionCotizacion"),
    },
    # Solo se edita una cotizacion en BORRADOR: la de esta corrida
    "/api/v1/cotizaciones/items/": {"cotizacion": _propio("cotizaciones.Cotizacion")},
    "/api/v1/inventario/movimientos/": {
        "tipo": "ENTRADA_AJUSTE",
        "observaciones": "CRUDAPI ajuste de prueba",
        "cantidad": "1",
        "costo_unitario": "1000",
        "producto": _uuid_propio("inventario.Producto"),
    },
    "/api/v1/inventario/traslados/": {
        "producto": _uuid_propio("inventario.Producto"),
        "cantidad": "1",
        "sede_origen": _sede_mas_antigua,
        "sede_destino": _uuid("empresa.Sede"),  # la creada en esta corrida
    },
    # Un salario real: con 1000 el IBC sube al minimo y la PILA del empleado deja el neto negativo
    "/api/v1/empleados/contratos/": {"salario_mensual": "2000000.00"},
    # Sin prestamos ni descuentos inventados
    "/api/v1/empleados/devengos/": {
        "dias_laborados": "30",
        "prestamos": "0",
        "descuentos_operativos": "0",
    },
    "/api/v1/gastos/": {
        "resolucion_dian": _pk("gastos.ResolucionDIAN"),
        "subtotal": "1000",
        "fecha": HOY.isoformat(),
        "descripcion": f"{TAG} gasto",
    },
    "/api/v1/proveedores/cuentas-pagar/": {"proveedor_uuid": _uuid("proveedores.Proveedor")},
    "/api/v1/proyectos/cotizaciones-costos/": {"proyecto_uuid": _uuid("proyectos.Proyecto")},
    "/api/v1/proyectos/inversiones-inicio/": {"proyecto_uuid": _uuid("proyectos.Proyecto")},
    "/api/v1/proyectos/items-presupuesto/": {"proyecto_uuid": _uuid("proyectos.Proyecto")},
    "/api/v1/proyectos/tareas-diarias/": {
        "proyecto_uuid": _uuid("proyectos.Proyecto"),
        "fecha_inicio": HOY.isoformat(),
        "fecha_fin": HOY.isoformat(),
    },
}


class SinDatos(Exception):
    """Falta un registro del que depende el payload (se reintenta en otra pasada)."""


def _ruta_detalle(paths: dict, coleccion: str) -> str | None:
    for p in paths:
        if re.fullmatch(re.escape(coleccion) + r"\{[a-z_]+\}/", p):
            return p
    return None


def _vista(coleccion: str):
    match = resolve(coleccion)
    return getattr(match.func, "cls", None), match


def _serializer_escritura(cls, accion="create"):
    vista = cls()
    vista.action = accion
    vista.request = None
    vista.format_kwarg = None
    vista.kwargs = {}
    try:
        return vista.get_serializer_class()
    except Exception:
        return getattr(cls, "serializer_class", None)


def _modelo(cls, ser_cls):
    qs = getattr(cls, "queryset", None)
    if qs is not None:
        return qs.model
    meta = getattr(ser_cls, "Meta", None)
    return getattr(meta, "model", None)


def _ident(cuerpo: dict) -> str | None:
    """uuid de la respuesta (inventario lo publica como `id`)."""
    for clave in ("uuid", "id"):
        valor = cuerpo.get(clave)
        if isinstance(valor, str):
            try:
                return str(uuidlib.UUID(valor))
            except ValueError:
                pass
    return None


class Generador:
    def __init__(self, creados: dict):
        self.creados = creados  # modelo -> ultima instancia creada en esta corrida
        self.n = 0

    def ref(self, label: str):
        modelo = apps.get_model(label)
        obj = self.creados.get(modelo) or modelo._default_manager.order_by("-pk").first()
        if obj is None:
            raise SinDatos(f"no hay {label}")
        return obj

    def _texto(self, campo, nombre):
        self.n += 1
        maximo = getattr(campo, "max_length", None) or 60
        if re.search(r"documento|nit|numero|codigo|telefono|cuenta|prefijo|identificacion", nombre):
            base = f"9{uuidlib.uuid4().int % 10**8:08d}"
        else:
            base = f"{TAG} {nombre} {self.n}"
        return base[:maximo]

    def _fk(self, campo):
        qs = getattr(campo, "queryset", None)
        if qs is None:
            raise SinDatos("FK sin queryset")
        obj = self.creados.get(qs.model) or qs.order_by("-pk").first()
        if obj is None:
            raise SinDatos(f"no hay {qs.model._meta.label}")
        if isinstance(campo, serializers.SlugRelatedField):
            return getattr(obj, campo.slug_field)
        return obj.pk

    def valor(self, nombre, campo):
        if isinstance(campo, serializers.ManyRelatedField):
            return [self._fk(campo.child_relation)]
        if isinstance(campo, serializers.RelatedField):
            return self._fk(campo)
        if isinstance(campo, serializers.ChoiceField):
            return next(iter(campo.choices))
        if isinstance(campo, serializers.BooleanField):
            return True
        if isinstance(campo, serializers.EmailField):
            self.n += 1
            return f"crudapi{self.n}@example.com"
        if isinstance(campo, serializers.DateTimeField):
            return dt.datetime.now().isoformat()
        if isinstance(campo, serializers.DateField):
            return HOY.isoformat()
        if isinstance(campo, serializers.DecimalField):
            # cabe en el campo (porcentajes: 5 digitos -> 999,99 como maximo)
            enteros = (campo.max_digits or 15) - (campo.decimal_places or 0)
            return "1000.00" if enteros >= 4 else "10.00"
        if isinstance(campo, serializers.FloatField):
            return "1000.00"
        if isinstance(campo, serializers.IntegerField):
            return max(1, getattr(campo, "min_value", None) or 1)
        if isinstance(campo, serializers.UUIDField):
            return str(uuidlib.uuid4())
        if isinstance(campo, serializers.JSONField | serializers.DictField):
            return {}
        if isinstance(campo, serializers.ListField | serializers.ListSerializer):
            return []
        if isinstance(campo, serializers.FileField):
            raise SinDatos(f"{nombre}: requiere archivo")
        if isinstance(campo, serializers.CharField):
            return self._texto(campo, nombre)
        raise SinDatos(f"{nombre}: tipo {type(campo).__name__} sin generador")

    def payload(self, ser_cls, extra: dict, completo: bool = False) -> dict:
        """`completo=True` carga tambien los campos opcionales (menos archivos, booleanos y
        listas anidadas): revela los PATCH que reinician o borran lo que no vino en la peticion."""
        datos = {}
        for nombre, campo in ser_cls().fields.items():
            if campo.read_only or nombre in extra:
                continue
            if not campo.required:
                if not completo or isinstance(
                    campo,
                    serializers.FileField | serializers.BooleanField | serializers.ListSerializer,
                ):
                    continue
                try:
                    datos[nombre] = self.valor(nombre, campo)
                except SinDatos:
                    pass
                continue
            datos[nombre] = self.valor(nombre, campo)
        for nombre, valor in extra.items():
            datos[nombre] = valor(self.ref) if callable(valor) else valor
        return datos


def _campo_editable(ser_cls, payload):
    """Un campo de texto libre del payload para probar el PATCH."""
    campos = ser_cls().fields
    for nombre, valor in payload.items():
        campo = campos.get(nombre)
        if (
            isinstance(campo, serializers.CharField)
            and not isinstance(campo, serializers.ChoiceField | serializers.EmailField)
            and isinstance(valor, str)
            and valor.startswith(TAG)
        ):
            return nombre
    for nombre in ("descripcion", "observaciones", "notas", "nombre"):
        campo = campos.get(nombre)
        if campo is not None and not campo.read_only and isinstance(campo, serializers.CharField):
            return nombre
    return None


def _barrer_tag():
    """Red de seguridad: borra por ORM todo registro con texto que empiece por TAG."""
    borrados = 0
    for _ in range(3):  # varias vueltas: el orden entre modelos con PROTECT importa
        for modelo in apps.get_models():
            if not modelo.__module__.startswith("apps."):
                continue
            filtro = models.Q()
            for f in modelo._meta.get_fields():
                if isinstance(f, models.CharField | models.TextField) and not f.choices:
                    filtro |= models.Q(**{f"{f.name}__startswith": TAG})
            if not filtro:
                continue
            try:
                n, _ = modelo._default_manager.filter(filtro).delete()
                borrados += n
            except Exception:  # noqa: BLE001 - PROTECT: se reintenta en la siguiente vuelta
                pass
    return borrados


def run(ctx):
    r = ctx.api("get", "/api/schema/?format=json", ctx.admin)
    ctx.check("esquema OpenAPI 200", r.status_code == 200, r.text[:200])
    paths = r.json()["paths"]
    colecciones = [
        p
        for p, ops in paths.items()
        if p.startswith("/api/v1/") and "{" not in p and "post" in ops and _ruta_detalle(paths, p)
    ]

    creados: dict = {}
    vivos: list = []  # (col, url, modelo, pk, ser_cls) en orden de creacion
    gen = Generador(creados)
    estado: dict[str, list[str]] = {}
    nota: dict[str, str] = {}

    def _limpiar():
        for _col, _url, modelo, pk, _ser in reversed(vivos):
            if modelo is not None:
                try:
                    modelo._default_manager.filter(pk=pk).delete()
                except Exception as exc:  # noqa: BLE001 - se reporta, no aborta
                    print(f"   limpieza {modelo._meta.label} pk={pk}: {exc}")
        n = _barrer_tag()
        if n:
            print(f"   red de seguridad: {n} registros {TAG} borrados por ORM")

    ctx.cleanup(_limpiar)

    # BD nueva (stack Docker): la nomina con resolucion DIAN exige la empresa (NIT).
    # La empresa etiquetada la borra la red de seguridad; una real nunca se toca.
    Empresa = apps.get_model("empresa.Empresa")
    if Empresa.get_solo() is None:
        Empresa._default_manager.create(
            razon_social=f"{TAG} empresa",
            nit="900000001",
            dv="1",
            owner_email="crudapi@example.com",
        )

    pendientes = [c for c in colecciones if c not in OMITIR]
    for col in colecciones:
        if col in OMITIR:
            estado[col] = ["omitido"]
            nota[col] = OMITIR[col]

    # ---- Fase 1: crear, leer y editar (varias pasadas por dependencias) ----
    for _ in range(PASADAS):
        siguiente = []
        for col in pendientes:
            det = _ruta_detalle(paths, col)
            cls, _m = _vista(col)
            ser_cls = _serializer_escritura(cls, "create") if cls else None
            if ser_cls is None:
                estado[col], nota[col] = ["sin serializer"], ""
                continue
            try:
                payload = gen.payload(ser_cls, PAYLOADS.get(col, {}))
            except SinDatos as exc:
                estado[col], nota[col] = ["sin datos"], str(exc)
                siguiente.append(col)
                continue

            r = ctx.api("post", col, ctx.visor, json=payload)
            ctx.check(f"{col} VISOR POST 403", r.status_code == 403, r.status_code)

            # Primero con los opcionales cargados (detecta PATCH que reinician campos); si el
            # servidor lo rechaza (valores genericos que no cumplen una regla), con el minimo.
            completo = gen.payload(ser_cls, PAYLOADS.get(col, {}), completo=True)
            r = ctx.api("post", col, ctx.admin, json=completo) if completo != payload else None
            solo_minimo = False
            if r is not None and r.status_code == 201:
                payload = completo
            else:
                solo_minimo = completo != payload
                motivo_minimo = r.text[:140] if r is not None else ""
                r = ctx.api("post", col, ctx.admin, json=payload)
            if r.status_code != 201:
                estado[col], nota[col] = [f"C={r.status_code}"], r.text[:220]
                if 400 <= r.status_code < 500:
                    siguiente.append(col)  # puede depender de algo creado mas adelante
                continue
            ident = _ident(r.json() if r.content else {})
            if not ident:
                estado[col], nota[col] = ["C=201"], "la respuesta no trae uuid"
                ctx.check(f"{col} POST devuelve uuid", False, r.text[:200])
                continue
            modelo = _modelo(cls, ser_cls)
            obj = modelo._default_manager.filter(uuid=ident).first() if modelo else None
            if obj is not None:
                creados[modelo] = obj
            url = re.sub(r"\{[a-z_]+\}", ident, det)
            vivos.append((col, url, modelo, obj.pk if obj else None, ser_cls))
            ctx.check(f"{col} POST 201", True)
            pasos = ["C=201"]
            if solo_minimo:
                pasos.append("(solo campos minimos)")

            r = ctx.api("get", url, ctx.admin)
            pasos.append(f"R={r.status_code}")
            ctx.check(f"{col} GET 200", r.status_code == 200, r.text[:200])

            if "patch" in paths[det]:
                r = ctx.api("patch", url, ctx.visor, json={})
                ctx.check(f"{col} VISOR PATCH 403", r.status_code == 403, r.status_code)
                campo = _campo_editable(ser_cls, payload)
                if campo:
                    antes = ctx.api("get", url, ctx.admin).json()
                    nuevo = f"{TAG} editado"
                    r = ctx.api("patch", url, ctx.admin, json={campo: nuevo})
                    despues = ctx.api("get", url, ctx.admin).json()
                    leido = despues.get(campo, nuevo)
                    ok = r.status_code == 200 and str(leido).casefold() == nuevo.casefold()
                    pasos.append(f"U={r.status_code}" + ("" if ok else f"(leido={leido!r})"))
                    ctx.check(
                        f"{col} PATCH {campo} persiste", ok, f"{r.text[:150]} leido={leido!r}"
                    )
                    # Un PATCH de un campo no debe alterar los demas (defaults reaplicados)
                    cambios = {
                        k: (antes.get(k), despues.get(k))
                        for k in set(antes) | set(despues)
                        if k != campo
                        and k not in PATCH_IGNORAR
                        and not k.endswith(PATCH_IGNORAR_SUFIJOS)
                        and antes.get(k) != despues.get(k)
                    }
                    ctx.check(f"{col} PATCH {campo} no altera otros campos", not cambios, cambios)
                else:
                    pasos.append("U=sin campo de texto")
            estado[col], nota[col] = (
                pasos,
                (f"completo rechazado: {motivo_minimo}" if solo_minimo else ""),
            )
        if not siguiente or len(siguiente) == len(pendientes):
            break
        pendientes = siguiente

    for col, pasos in estado.items():
        if pasos[0].startswith("C=") and pasos[0] != "C=201" or pasos == ["sin datos"]:
            ctx.check(f"{col} POST 201", False, nota.get(col, ""))

    # ---- Fase 2: borrar en orden inverso (hijos antes que padres) ----
    for col, url, _modelo_v, _pk, _ser in reversed(vivos):
        det = _ruta_detalle(paths, col)
        if "delete" not in paths[det]:
            continue
        r = ctx.api("delete", url, ctx.visor)
        ctx.check(f"{col} VISOR DELETE 403", r.status_code == 403, r.status_code)
        r = ctx.api("delete", url, ctx.admin)
        if r.status_code in (400, 409, 422) and "activ" in r.text.lower():
            if col in ACCION_DESACTIVAR:
                ctx.api("post", url + ACCION_DESACTIVAR[col], ctx.admin)
            else:
                ctx.api("patch", url, ctx.admin, json={"activo": False, "activa": False})
            r = ctx.api("delete", url, ctx.admin)
            estado[col].append("(inactivado)")
        estado[col].append(f"D={r.status_code}")
        borrado = r.status_code in (200, 204)
        regla = REGLAS_DELETE.get(col)
        if not borrado and regla and regla.lower() in r.text.lower():
            estado[col].append("(regla de negocio)")
            ctx.check(f"{col} DELETE rechazado por regla", r.status_code < 500, r.text[:200])
            continue
        ctx.check(f"{col} DELETE", borrado, r.text[:200])
        if not borrado:
            nota[col] = (nota.get(col) or "") + r.text[:160]
            continue
        r = ctx.api("get", url, ctx.admin)
        if col in DELETE_LOGICO:
            campo, esperado = DELETE_LOGICO[col]
            leido = r.json().get(campo) if r.status_code == 200 else r.status_code
            estado[col].append(f"({campo}={leido})")
            ctx.check(f"{col} DELETE deja {campo}={esperado}", leido == esperado, leido)
        else:
            ctx.check(f"{col} GET tras DELETE 404", r.status_code == 404, r.status_code)

    print("\n   " + "Recurso".ljust(52) + "Resultado")
    for col in colecciones:
        extra = f"  -- {nota[col]}" if nota.get(col) else ""
        print(f"   {col:<52}{' '.join(estado.get(col, ['?']))}{extra}")
