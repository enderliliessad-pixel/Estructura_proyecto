from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.modules.vacaciones.solicitudes.v2.schema import Id


Huella = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Decision = Literal["CONFORME", "OBSERVADA", "RECHAZADA"]
Medio = Literal["CHECK", "ELECTRONICA", "AUTOGRAFA_ESCANEADA"]


class IntervencionCrear(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    orden: int = Field(gt=0, le=32767)
    decision: Decision
    medio: Medio
    sha256_entrada: Huella
    sha256_salida: Huella | None = None
    referencia_evidencia: str | None = Field(default=None, min_length=1)
    observacion: str | None = Field(default=None, min_length=1)
    entrega_verificada: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validar_evidencia(self) -> Self:
        if self.decision != "CONFORME" and self.observacion is None:
            raise ValueError("Indique el motivo de la observación o del rechazo.")
        if self.medio == "CHECK":
            if self.sha256_salida not in (None, self.sha256_entrada) or self.referencia_evidencia:
                raise ValueError("El check conserva el archivo de entrada.")
        elif self.sha256_salida is None:
            raise ValueError("Indique la huella del PDF resultante de la firma.")
        return self


class VersionCorregida(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_version_observada: Id
    sha256: Huella


class Paso(BaseModel):
    orden: int
    funcion: str
    rol: str
    actor: int
    firma_requerida: bool


class Intervencion(BaseModel):
    orden: int
    actor: int
    registrado_por: int
    decision: Decision
    medio: Medio
    entrada: int
    salida: int
    sha256_entrada: Huella
    sha256_salida: Huella
    fecha: datetime
    observacion: str | None
    constancia: str | None
    entrega_verificada: bool


class Version(BaseModel):
    id: int
    numero: int
    archivo_base: int
    sha256_base: Huella
    creado_por: int
    creado_en: datetime
    intervenciones: list[Intervencion]


class Documento(BaseModel):
    justificacion_plazo: str | None = None
    id_documento: int
    id_solicitud: int
    id_empleado: int
    tipo: str
    variante_documental: str | None = None
    inicio: date
    fin: date
    dias: Decimal
    fraccion_inicio: Decimal
    fraccion_fin: Decimal
    decision_documental: str | None
    efecto: str
    causa: str | None
    pasos: list[Paso]
    versiones: list[Version]

    @computed_field
    @property
    def siguiente_paso(self) -> Paso | None:
        if self.decision_documental or self.efecto != "PENDIENTE" or not self.versiones:
            return None
        intervenciones = self.versiones[-1].intervenciones
        if intervenciones and intervenciones[-1].decision != "CONFORME":
            return None
        if len(intervenciones) == len(self.pasos):
            return None
        return self.pasos[len(intervenciones)]


class ArchivoTH(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    referencia_fisica: str = Field(min_length=1)
    sha256: Huella


class AcuseArchivo(BaseModel):
    id_documento: int
    id_pdf_final: int
    sha256: Huella
    referencia_fisica: str
    archivado_por: int
    archivado_en: datetime


class CancelacionFecha(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    fecha_goce: date
    autoriza: Id
    motivo: str = Field(min_length=1)


class Devolucion(BaseModel):
    id_reserva: int
    id_saldo: int | None
    id_credito: int | None
    dias: Decimal


class CancelacionRegistrada(CancelacionFecha):
    id: int
    id_documento: int
    registra_th: int
    fecha: datetime
    devoluciones: list[Devolucion]


class PDFPreparado(BaseModel):
    id_documento: int
    id_version: int
    sha256: Huella
