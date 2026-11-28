from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class DocumentoListado(BaseModel):
    id_documento: int
    tipo: str
    decision_documental: str | None
    efecto: str


class SolicitudListado(BaseModel):
    id_solicitud: int
    id_empleado: int
    fecha_inicio: date
    fecha_fin: date
    motivo: str
    presentada_en: datetime
    dias_computados: int
    documentos: list[DocumentoListado]


class PermisoListado(BaseModel):
    id_permiso: int
    id_empleado: int
    id_documento: int
    motivo: str
    desde: datetime
    hasta: datetime
    minutos: int
    modalidad: str
    variante_documental: str | None
    decision_documental: str | None
    efecto: str


class ResumenHoras(BaseModel):
    id_empleado: int
    minutos_imputables: int = Field(description="Suma de los cierres vigentes.")
    minutos_pendientes: int
    minutos_convertidos: int = Field(description="Minutos en conversiones vigentes.")
    minutos_reintegrados: int = Field(description="Minutos históricos de lotes revertidos, incluidos los que después se volvieron a convertir.")


class Movimiento(BaseModel):
    tipo: str
    id_movimiento: int
    fecha: datetime
    actor: int
    motivo: str | None
    documentos: list[int]
    id_saldo: int | None
    id_credito: int | None
    dias_reintegrados: Decimal | None
    id_conversion: int | None
    id_cancelacion: int | None
    id_cierre_corrector: int | None
