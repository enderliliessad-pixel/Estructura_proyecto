from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


# recibimos las reglas juntas para no combinar valores de versiones distintas
class ValoresParametros(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # decisión provisional del proyecto hasta la consulta de TH; se puede cambiar por versión
    permitir_anticipo_primer_anio: bool = Field(
        default=False,
        strict=True,
        description="Provisional: false deniega vacaciones y anticipos antes del primer aniversario.",
    )
    maximo_anticipo: int = Field(
        ge=0, le=365, strict=True, description="Días anticipables del período en curso."
    )
    maximo_acumulados: int = Field(
        ge=1,
        le=365,
        strict=True,
        description="Máximo por solicitud que consume períodos antiguos.",
    )
    dias_base: int = Field(ge=1, le=365, strict=True)
    anios_para_incremento: int = Field(ge=0, le=100, strict=True)
    maximo_anual: int = Field(ge=1, le=365, strict=True)

    # verificamos que el tope anual permita por lo menos los días de base
    @model_validator(mode="after")
    def validar_topes(self):
        if self.maximo_anual < self.dias_base:
            raise ValueError("El máximo anual no puede ser menor que los días base.")
        return self


# el motivo y la referencia identifican el acuerdo entre TH y Vicerrectorado Financiero
class ParametroCrear(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    vigente_desde: date
    valores: ValoresParametros
    id_responsable: int = Field(ge=1, le=9223372036854775807)
    id_financiero: int = Field(ge=1, le=9223372036854775807)
    motivo: str = Field(min_length=1, max_length=2000)
    referencia: str = Field(min_length=1, max_length=150)


# devolvemos también quién registró el acuerdo y cuándo se hizo
class ParametroRespuesta(ParametroCrear):
    model_config = ConfigDict(from_attributes=True)
    id_parametro: int
    id_responsable: int | None
    id_financiero: int | None
    fecha_registro: datetime


# mostramos la espera de forma explícita sin cambiar PENDIENTE por otro estado
class EstadoParametros(BaseModel):
    vigente: ParametroRespuesta
    programada: ParametroRespuesta | None
    decisiones_en_espera: bool
