"""Campos que declara el solicitante en el ejemplar institucional."""
from datetime import date, datetime
from typing import Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator


class CamposTitular(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nombres_completos: str = Field(min_length=1, max_length=160)
    cedula: str = Field(pattern=r"^[0-9]{10}$")


class CamposVacaciones(CamposTitular):
    fecha_reincorporacion: date
    informe_entregado: StrictBool
    reemplazo: str = Field(min_length=1, max_length=160)


class HorarioRecuperacion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    desde: datetime
    hasta: datetime

    @field_validator("desde", "hasta")
    @classmethod
    def hora_local(cls, valor: datetime) -> datetime:
        if valor.tzinfo is not None:
            valor = valor.astimezone(ZoneInfo("America/Guayaquil")).replace(tzinfo=None)
        if valor.second or valor.microsecond:
            raise ValueError("Indique horas y minutos completos.")
        return valor

    @model_validator(mode="after")
    def orden(self) -> Self:
        if self.hasta <= self.desde:
            raise ValueError("El fin de la recuperación debe ser posterior al inicio.")
        return self


class CamposPermiso(CamposTitular):
    recuperacion: HorarioRecuperacion | None = None
    observacion: str | None = Field(default=None, min_length=1, max_length=1000)
    calamidad_domestica: StrictBool = False
