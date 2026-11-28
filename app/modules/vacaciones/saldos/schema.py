from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class SaldoPeriodoConsolidado(BaseModel):
    id_saldo: int
    inicio: date
    acreditacion: date
    dias_asignados: Decimal
    dias_utilizados: Decimal
    dias_reservados: Decimal
    dias_libres_acreditados: Decimal


class ResumenSaldoConsolidado(BaseModel):
    id_empleado: int
    fecha_consulta: date
    total_disponible: Decimal = Field(description="Incluye los compensatorios libres.")
    compensatorios_libres: Decimal
    total_reservado_acreditado: Decimal
    total_reservado_anticipo: Decimal
    total_anticipable: Decimal
    proporcional_base_periodo_actual: Decimal
    periodos_acreditados: list[SaldoPeriodoConsolidado]
    periodos_no_acreditados: list[SaldoPeriodoConsolidado]
