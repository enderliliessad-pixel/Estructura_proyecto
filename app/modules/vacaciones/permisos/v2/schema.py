from datetime import datetime, time
from decimal import Decimal
from typing import Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.vacaciones.documentos.campos import CamposPermiso
from app.modules.vacaciones.documentos.schema import Huella
from app.modules.vacaciones.solicitudes.v2.schema import Id


Variante = Literal["HORAS_NORMAL", "HORAS_ANTICIPADA"]
Modalidad = Literal["MEDICO", "RECUPERABLE", "CARGO_VACACIONES"]
EstadoRespaldo = Literal["ACEPTADO", "RECHAZADO", "SIN_RESPALDO"]


class Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PermisoEditar(Entrada):
    desde: datetime
    hasta: datetime
    motivo: str = Field(min_length=1)
    sha256_formulario: Huella | None = None
    formulario: CamposPermiso | None = None

    @field_validator("desde", "hasta")
    @classmethod
    def minuto_local(cls, valor: datetime) -> datetime:
        if valor.tzinfo is not None:
            valor = valor.astimezone(ZoneInfo("America/Guayaquil")).replace(tzinfo=None)
        if valor.second or valor.microsecond:
            raise ValueError("Use minutos completos.")
        return valor

    @model_validator(mode="after")
    def intervalo(self) -> Self:
        if self.desde.date() != self.hasta.date():
            raise ValueError("El permiso debe empezar y terminar el mismo día en Quito.")
        if self.hasta <= self.desde:
            raise ValueError("La hora de fin debe ser posterior a la hora de inicio.")
        if self.desde.weekday() >= 5:
            raise ValueError("El permiso solo puede registrarse de lunes a viernes.")
        if self.desde.time() < time(8) or self.hasta.time() > time(16):
            raise ValueError("El permiso debe estar dentro del horario de 08:00 a 16:00 de Quito.")
        if (self.sha256_formulario is None) == (self.formulario is None):
            raise ValueError("Envíe sha256_formulario o los campos de formulario.")
        return self


class PermisoRegistro(PermisoEditar):
    id_empleado: Id
    modalidad: Modalidad
    variante_documental: Variante | None


class PermisoCrear(PermisoRegistro):
    variante_documental: Variante


class RespaldoCrear(Entrada):
    sha256: Huella


class CierreCrear(Entrada):
    id_cierre_anterior: Id | None = None
    estado_respaldo: EstadoRespaldo
    id_archivo: Id | None = None
    certificado_medico_aceptado: bool = False
    minutos_recuperados: int = Field(default=0, ge=0, le=2147483647)
    motivo: str = Field(min_length=1)

    @model_validator(mode="after")
    def archivo_requerido(self) -> Self:
        if (self.estado_respaldo == "SIN_RESPALDO") != (self.id_archivo is None):
            raise ValueError("Identifique el archivo al aceptar o rechazar un respaldo.")
        if self.certificado_medico_aceptado and (self.estado_respaldo != "ACEPTADO" or self.minutos_recuperados):
            raise ValueError("Un certificado médico aceptado exige respaldo aceptado y cero minutos recuperados.")
        return self


class AnulacionMinutosCrear(Entrada):
    id_cierre_anterior: Id
    minutos: int = Field(strict=True, gt=0, le=2147483647)
    motivo: str = Field(min_length=1)


class ReversionCrear(Entrada):
    motivo: str = Field(min_length=1)


class Respaldo(BaseModel):
    id_archivo: int
    sha256: str
    presentado_por: int | None
    fecha: datetime | None


class Cierre(BaseModel):
    id: int
    anterior: int | None
    documento_presentado: int | None
    estado_respaldo: EstadoRespaldo
    recuperados: int
    anulados_excepcionales: int
    certificado_medico_aceptado: bool | None
    imputables: int
    actor: int
    motivo: str
    fecha: datetime


class CargoHoras(BaseModel):
    id_conversion: int
    minutos_del_permiso: int
    dias_del_lote: int
    id_reserva: int
    id_saldo: int | None
    id_credito: int | None
    dias_del_cargo: Decimal
    fecha_conversion: datetime
    fecha_reintegro: datetime | None
    cierre_corrector: int | None
    actor_reversion: int | None
    motivo_reversion: str | None


class Permiso(BaseModel):
    id_permiso: int
    id_documento: int
    id_empleado: int
    modalidad: Modalidad
    variante_documental: Variante | None
    desde: datetime
    hasta: datetime
    minutos: int
    decision_documental: str | None
    efecto: str
    minutos_pendientes: int
    respaldos: list[Respaldo]
    cierres: list[Cierre]
    cargos: list[CargoHoras]


class LiquidacionPendientes(BaseModel):
    id_empleado: int
    dias_convertidos: int
    minutos_pendientes: int
