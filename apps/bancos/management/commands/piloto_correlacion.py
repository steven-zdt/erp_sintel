"""
Piloto controlado del motor de correlacion (Plan del Agente de Correlacion, Fase 7): back-test a ciegas mes a mes
contra lo que una persona ya aplico. Todo corre en una transaccion que se deshace: no escribe nada.

Uso: manage.py piloto_correlacion [--desde AAAA-MM] [--hasta AAAA-MM] [--sin-combinacion] [--xlsx ruta] [--detalle]
Por defecto, los meses de 2026 cuyo periodo contable esta CERRADO.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.bancos.services.correlacion_pagos_service import ReglasCorrelacion
from apps.bancos.services.correlacion_piloto_service import CorrelacionPilotoService


def _mes(texto: str) -> tuple[int, int]:
    try:
        anio, mes = (int(x) for x in texto.split("-"))
    except ValueError as exc:
        raise CommandError(f"mes invalido: {texto} (use AAAA-MM)") from exc
    if not 1 <= mes <= 12:
        raise CommandError(f"mes invalido: {texto}")
    return anio, mes


def _meses_cerrados() -> list[tuple[int, int]]:
    from apps.contabilidad.models import PeriodoContable

    return sorted(
        {
            (p.fecha_inicio.year, p.fecha_inicio.month)
            for p in PeriodoContable.objects.filter(estado="CERRADO", fecha_inicio__year=2026)
        }
    )


class Command(BaseCommand):
    help = (
        "Piloto del motor de correlacion: compara sus propuestas con lo aplicado (no escribe nada)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--desde", type=_mes)
        parser.add_argument("--hasta", type=_mes)
        parser.add_argument(
            "--sin-combinacion",
            action="store_true",
            help="Simula como antes de v2: sin la regla 'combinacion unica sin soporte'.",
        )
        parser.add_argument(
            "--xlsx", help="Ruta del Excel para etiquetar con el responsable financiero."
        )
        parser.add_argument(
            "--detalle", action="store_true", help="Lista errores, omisiones y por etiquetar."
        )

    def handle(self, *args, **op):
        if op["desde"] or op["hasta"]:
            ini = op["desde"] or op["hasta"]
            fin = op["hasta"] or op["desde"]
            if fin < ini:
                raise CommandError("--hasta es anterior a --desde")
            meses, (a, m) = [], ini
            while (a, m) <= fin:
                meses.append((a, m))
                a, m = a + (m == 12), m % 12 + 1
        else:
            meses = _meses_cerrados()
        if not meses:
            raise CommandError("No hay meses para el piloto")
        reglas = ReglasCorrelacion(
            max_filas_por_lista=100_000,
            proponer_combinacion_unica_sin_soporte=not op["sin_combinacion"],
        )
        r = CorrelacionPilotoService.ejecutar(meses, reglas)
        self.stdout.write(
            f"Reglas {r['reglas_version']} · combinacion unica sin soporte: "
            f"{'si' if r['combinacion_unica'] else 'no'}"
        )
        for x in [*r["meses"], r["total"]]:
            etiqueta = f"{x['anio']}-{x['mes']:02d}" if "anio" in x else "TOTAL  "
            self.stdout.write(
                f"  {etiqueta} abonos={x['abonos']:3} aciertos={x['ACIERTO']} errores={x['ERROR']} "
                f"omisiones={x['OMISION']} por_etiquetar={x['POR_ETIQUETAR']} "
                f"precision={x['precision']} cobertura={x['cobertura']}"
            )
        if op["detalle"]:
            for f in r["filas"]:
                if f["resultado"] in ("ACIERTO", "SIN_PROPUESTA"):
                    continue
                mv = f["movimiento"]
                self.stdout.write(
                    f"\n[{f['resultado']}] {mv['fecha']} {mv['valor']:>14} {mv['descripcion'][:45]}"
                    f" | motor={f['estado_motor']} cliente={f['cliente_motor']}"
                    f"\n    propuesta: {f['propuesta'] or '-'}\n    aplicado:  {f['aplicado'] or '-'}"
                    f"\n    {f['observacion'][:200]}\n    razones: {f['razones'][:300]}"
                )
        if op["xlsx"]:
            from apps.bancos.services.correlacion_piloto_export import exportar_xlsx

            with open(op["xlsx"], "wb") as fh:
                fh.write(exportar_xlsx(r))
            self.stdout.write(f"Excel: {op['xlsx']}")
