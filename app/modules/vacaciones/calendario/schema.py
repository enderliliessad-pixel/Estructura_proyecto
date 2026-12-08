from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field
from app.modules.vacaciones.solicitudes.v2.schema import DesgloseTramo, FuenteFormulario, TipoTramo


class Feriado(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    fecha: date = Field(description="Clave del feriado en el calendario institucional.")
    descripcion: str = Field(min_length=1)
    obligatorio: bool = Field(strict=True, description="Si es verdadero, esta fecha se excluye del goce.")


class CalculoDias(BaseModel):
    fecha_inicio: date
    fecha_fin: date
    dias_calendario: int
    dias_computados: int
    feriados_excluidos: list[date]


class TramoPrevisto(DesgloseTramo):
    tipo: TipoTramo
    fuentes_previstas: list[FuenteFormulario]


class Prevision(CalculoDias):
    id_empleado: int
    dias_normales: Decimal
    dias_anticipados: Decimal
    dias_sin_cobertura: Decimal
    tramos: list[TramoPrevisto] = Field(description="Formularios preparables si existe cobertura completa.")
