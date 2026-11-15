from datetime import date
from typing import Literal

from pydantic import BaseModel


# mostramos el estado informado por Core; un dato sin completar no significa inactivo
class EmpleadoEstadoRespuesta(BaseModel):
    id_empleado: int
    fecha_ingreso: date | None
    estado: bool | None
    estado_laboral: Literal["ACTIVO", "INACTIVO", "SIN_DEFINIR"]
