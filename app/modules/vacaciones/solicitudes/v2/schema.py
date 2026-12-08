from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer, model_validator

from app.modules.vacaciones.documentos.campos import CamposVacaciones


TipoTramo = Literal["VACACIONES", "ANTICIPADAS"]
Id = Annotated[int, Field(gt=0, le=9223372036854775807, strict=True)]


class DesgloseTramo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inicio: date
    fin: date
    dias: Decimal = Field(gt=0, le=15)
    fraccion_inicio: Decimal = Field(default=Decimal(0), ge=0, lt=1)
    fraccion_fin: Decimal = Field(default=Decimal(1), gt=0, le=1)


class FuenteFormulario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_saldo: Id | None = None
    id_credito: Id | None = None
    dias: Decimal = Field(gt=0, le=15)
    utilizados: Decimal = Field(ge=0)
    disponibles: Decimal = Field(ge=0)

    @model_validator(mode="after")
    def identificar_fuente(self) -> Self:
        if (self.id_saldo is None) == (self.id_credito is None):
            raise ValueError("Cada fuente debe identificar un período o un crédito compensatorio.")
        return self


class FormularioInicial(DesgloseTramo):
    fuentes_previstas: list[FuenteFormulario] = Field(min_length=1, description="Fuentes del Word en orden de consumo. Copie el desglose de presentacion.json.")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$", description="SHA-256 hexadecimal del PDF preparado.")


class SolicitudEditar(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    fecha_inicio: date
    fecha_fin: date
    motivo: str = Field(min_length=1)
    permite_anticipo: bool = False
    justificacion_plazo: str | None = Field(default=None, min_length=1)
    cupo_redondeado_th: Decimal | None = Field(default=None, ge=0, le=15)
    documentos: dict[TipoTramo, FormularioInicial] | None = Field(default=None, min_length=1)
    formulario: CamposVacaciones | None = None

    @model_validator(mode="after")
    def validar_fechas(self) -> Self:
        if self.fecha_inicio > self.fecha_fin:
            raise ValueError("La fecha de fin debe ser igual o posterior a la de inicio.")
        if (self.documentos is None) == (self.formulario is None):
            raise ValueError("Envíe documentos por huella o los campos de formulario.")
        if self.formulario and self.formulario.fecha_reincorporacion <= self.fecha_fin:
            raise ValueError("La reincorporación debe ser posterior al fin de las vacaciones.")
        return self


class SolicitudCrear(SolicitudEditar):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True,
        json_schema_extra={"examples": [{
            "id_empleado": 1, "fecha_inicio": "2027-03-01", "fecha_fin": "2027-03-02",
            "motivo": "Vacaciones", "permite_anticipo": False,
            "documentos": {"VACACIONES": {"inicio": "2027-03-01", "fin": "2027-03-02",
                                         "dias": 2, "sha256": "a" * 64, "fuentes_previstas": [
                                             {"id_saldo": 1, "dias": "2", "utilizados": "5", "disponibles": "8"}
                                         ]}},
        }, {
            "id_empleado": 1, "fecha_inicio": "2027-03-01", "fecha_fin": "2027-03-02",
            "motivo": "Vacaciones", "formulario": {
                "nombres_completos": "Ana Prueba", "cedula": "0100000001",
                "fecha_reincorporacion": "2027-03-03", "informe_entregado": True, "reemplazo": "Luis Prueba",
            },
        }]},
    )
    id_empleado: Id
    sustituye: Id | None = None


class ReservaFuente(BaseModel):
    id_saldo: int | None
    id_credito: int | None
    dias: Decimal


class TramoCreado(DesgloseTramo):
    id_documento: int
    tipo: TipoTramo
    id_version: int
    numero_version: int
    id_archivo: int
    sha256: str
    reservas: list[ReservaFuente]


class SolicitudCreada(BaseModel):
    id_solicitud: int
    id_empleado: int
    presentada_en: datetime
    dias_computados: int
    proporcional_calculado: Decimal
    cupo_redondeado_th: Decimal | None
    documentos: list[TramoCreado]


class MovimientoFuente(BaseModel):
    id_saldo: int | None
    id_credito: int | None
    dias_reservados: Decimal
    dias_consumidos: Decimal
    dias_liberados: Decimal
    dias_reintegrados: Decimal


class EstadoTramo(DesgloseTramo):
    id_documento: int
    tipo: TipoTramo
    decision_documental: Literal["APROBADA", "RECHAZADA", "CANCELADA", "SUSTITUIDA"] | None
    id_version_resuelta: int | None
    id_responsable_decision: int | None
    motivo_decision: str | None
    fecha_decision: datetime | None
    efecto: Literal["APLICADO", "LIBERADO", "PENDIENTE"]
    causa: str | None
    id_documento_origen: int | None
    fecha_efecto: datetime | None

    @field_serializer("fecha_decision", "fecha_efecto", when_used="json-unless-none")
    def fecha_en_quito(self, valor: datetime) -> str:
        return valor.astimezone(ZoneInfo("America/Guayaquil")).isoformat()

    @computed_field
    @property
    def mensaje(self) -> str:
        if self.causa == "REQUIERE_NUEVA_SOLICITUD":
            return "Se liberó el anticipo al cerrarse el tramo normal sin aprobación. Presenta una nueva solicitud."
        if self.efecto == "LIBERADO":
            if self.decision_documental == "RECHAZADA":
                return "El tramo fue rechazado. Sus días reservados se liberaron."
            return "Se liberó la reserva de este tramo."
        if self.efecto == "APLICADO":
            return "Se aprobó el tramo y se aplicó su reserva al saldo."
        if self.decision_documental == "APROBADA":
            return "El anticipo fue aprobado y espera la aprobación del tramo normal para aplicarse."
        return "La reserva sigue pendiente de resolución."


class ResultadoTramo(EstadoTramo):
    fuentes: list[MovimientoFuente]


class ResultadoSolicitud(BaseModel):
    motivo: str
    presentada_en: datetime
    fecha_inicio: date
    fecha_fin: date
    justificacion_plazo: str | None
    permite_anticipo: bool
    sustituye: int | None
    id_solicitud: int
    id_empleado: int
    dias_computados: int
    proporcional_calculado: Decimal
    cupo_redondeado_th: Decimal | None
    redondeado_por: int | None
    tramos: list[ResultadoTramo]


class AvisoTramo(EstadoTramo):
    id_solicitud: int
    id_empleado: int
