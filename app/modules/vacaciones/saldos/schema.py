from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


# esquema para verificar el formato
class SaldoRespuesta(BaseModel):
    # se va a configurar el esquema
    # para que la web pueda leerlo como tipo json gracias al from_attributes=True
    model_config = ConfigDict(from_attributes=True)
    # estructura del json con los siguientes atributos
    id_saldo: int
    id_empleado: int | None
    periodo: str | None
    dias_asignados: Decimal | None
    dias_utilizados: Decimal | None
    dias_disponibles: Decimal | None

    # disponibles conserva el saldo contable; libres excluye lo que ya esta reservado
    dias_reservados: Decimal = Decimal("0.00")
    dias_reservados_vacaciones: Decimal = Decimal("0.00")
    dias_reservados_horas: Decimal = Decimal("0.00")
    dias_libres: Decimal = Decimal("0.00")
    dias_anticipables: Decimal = Decimal("0.00")
    fecha_inicio_periodo: date | None = None
    fecha_fin_periodo: date | None = None
    fecha_acreditacion: date | None = None


# clase para definir la respuesta del resumen de saldo de un empleado
class ResumenSaldoRespuesta(BaseModel):
    # mostramos la habilitación junto a las cantidades; un período futuro no acredita días
    fecha_primera_acreditacion: date | None = None
    vacaciones_habilitadas: bool = True
    id_empleado: int
    fecha_consulta: date
    total_disponible: Decimal
    total_reservado: Decimal = Decimal("0.00")
    total_reservado_por_horas: Decimal = Decimal("0.00")
    total_anticipable: Decimal = Decimal("0.00")
    periodos_acreditados: list[SaldoRespuesta]
    periodos_no_acreditados: list[SaldoRespuesta]


# clase para mostrar cuanto se tomaria de un saldo sin realizar el descuento
class DescuentoPrevisto(BaseModel):
    id_saldo: int
    periodo: str | None
    dias_disponibles: Decimal
    dias_a_descontar: Decimal
    saldo_resultante: Decimal
    es_anticipo: bool = False


# clase para mostrar si el saldo alcanza y como se repartirian los descuentos
class PrevisionRespuesta(BaseModel):
    # mostramos la habilitación junto a las cantidades; un período futuro no acredita días
    fecha_primera_acreditacion: date | None = None
    vacaciones_habilitadas: bool = True
    id_empleado: int
    fecha_consulta: date
    dias_solicitados: Decimal
    feriados_excluidos: list[date]
    total_disponible: Decimal
    total_anticipable: Decimal = Decimal("0.00")
    saldo_suficiente: bool
    dias_sin_cobertura: Decimal
    descuentos: list[DescuentoPrevisto]
    advertencia: str = (
        "Previsión con días libres y el anticipo vigente del período en curso. "
        "No reserva ni descuenta; al registrar se validan saldo, cruces y máximo de acumulados."
    )


# fecha_desde permite recuperar periodos faltantes solo desde un inicio revisado
class GeneracionPeriodosCrear(BaseModel):
    # solo se requieren al iniciar el control durante el primer año de un empleado sin apertura
    motivo_inicio: str | None = Field(default=None, min_length=1, max_length=2000)
    referencia_inicio: str | None = Field(default=None, min_length=1, max_length=150)
    model_config = ConfigDict(extra="forbid")
    id_responsable: int = Field(ge=1, le=9223372036854775807)
    fecha_desde: date | None = None


# devolvemos los identificadores creados y el saldo calculado con sus reservas
class GeneracionPeriodosRespuesta(BaseModel):
    id_empleado: int
    fecha_ingreso: date
    fecha_generacion: date
    fecha_desde: date
    periodos_creados: list[int]
    periodos_conservados: list[int]
    resumen: ResumenSaldoRespuesta
