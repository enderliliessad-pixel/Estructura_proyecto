from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.vacaciones.permisos.schema import PermisoActualizar
from app.modules.vacaciones.solicitudes.schema import SolicitudActualizar


# definimos los datos que recibimos y validamos para esta operación
class GestionAjuste(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id_responsable: int = Field(strict=True, ge=1, le=9223372036854775807)
    motivo: str = Field(min_length=1)


# definimos los datos que recibimos y validamos para esta operación
class CorreccionSolicitudCrear(GestionAjuste):
    datos: SolicitudActualizar


# definimos los datos que recibimos y validamos para esta operación
class CorreccionPermisoCrear(GestionAjuste):
    datos: PermisoActualizar


# definimos los datos que devolvemos en la respuesta
class ReintegroRespuesta(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id_descuento: int
    id_aprobacion: int
    id_empleado: int
    id_saldo: int
    id_solicitud: int | None
    id_permiso: int | None
    id_descuento_origen: int
    tipo_movimiento: str
    dias_descontados: Decimal
    fecha_registro: datetime


# definimos los datos que devolvemos en la respuesta
class AjusteRespuesta(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id_aprobacion: int
    id_empleado: int
    id_aprobador: int
    tipo_intervencion: str
    decision: str
    observacion: str
    fecha: datetime
    id_solicitud: int | None
    id_permiso: int | None
    id_solicitud_nueva: int | None
    id_permiso_nuevo: int | None
    antes: dict
    despues: dict
    reintegros: list[ReintegroRespuesta] = Field(default_factory=list)


# la anulación de vacaciones aprobadas también parte de una solicitud del trabajador
class ReversoCrear(GestionAjuste):
    id_solicitante: int = Field(strict=True, ge=1, le=9223372036854775807)
    referencia: str = Field(min_length=1, max_length=150)


# TH verifica las fechas exactas antes de que el dueño de la solicitud las cambie
class RevisionFechasCrear(GestionAjuste):
    fecha_inicio: date
    fecha_fin: date
    referencia: str = Field(min_length=1, max_length=150)
    dias_certificados: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=6,
        decimal_places=2,
        description="Para documentos ya incluidos en apertura: días certificados que conserva el documento.",
    )

    @model_validator(mode="after")
    def validar_fechas(self):
        if self.fecha_fin < self.fecha_inicio:
            raise ValueError("La fecha final no puede ser anterior a la inicial.")
        return self


# el trabajador aplica una revisión concreta; no puede cambiar los datos que TH verificó
class CorreccionFechasCrear(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_trabajador: int = Field(strict=True, ge=1, le=9223372036854775807)
    id_revision: int = Field(strict=True, ge=1, le=9223372036854775807)
