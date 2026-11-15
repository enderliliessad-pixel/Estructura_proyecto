from pydantic import BaseModel, ConfigDict, Field

from app.modules.vacaciones.solicitudes.schema import SolicitudCrear
from app.modules.vacaciones.permisos.schema import PermisoCrear


# TH identifica la hoja y declara si el consumo ya está contenido en la apertura
class RespaldoRegularizacion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id_responsable: int = Field(ge=1, le=9223372036854775807)
    motivo: str = Field(min_length=1, max_length=2000)
    referencia: str = Field(
        min_length=1,
        max_length=150,
        description="Identificador único de la hoja y su registro, revisado contra el Excel de TH.",
    )
    incluida_en_apertura: bool = Field(
        strict=True,
        description="True solo cuando TH verificó que este consumo ya forma parte de la apertura certificada.",
    )


# separamos la justificación administrativa del motivo de las vacaciones
class RegularizacionSolicitud(RespaldoRegularizacion):
    datos: SolicitudCrear


# reutilizamos las validaciones del horario para mantener el mismo diseño del módulo
class RegularizacionPermiso(RespaldoRegularizacion):
    datos: PermisoCrear
