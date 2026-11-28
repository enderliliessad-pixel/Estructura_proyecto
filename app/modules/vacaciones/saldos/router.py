from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import obtener_sesion
from app.core.identidad import obtener_actor
from .schema import ResumenSaldoConsolidado
from .service import obtener_resumen_consolidado


router = APIRouter(prefix="/saldos", tags=["Saldos consolidados"])


@router.get(
    "/{id_empleado}/resumen",
    summary="Consultar el saldo consolidado por empleado",
    description="Corte de hoy o al cierre de una fecha pasada en America/Guayaquil. "
                "El anticipo se informa aparte del saldo disponible.",
    responses={
        404: {"description": "El empleado no existe en Core."},
        401: {"description": "Falta la identidad del actor."},
        403: {"description": "El saldo corresponde a otro empleado."},
        409: {"description": "El historial de períodos no cubre el corte."},
        503: {"description": "Faltan objetos del esquema consolidado."},
    },
)
async def consultar_resumen_consolidado(
    actor: Annotated[int, Depends(obtener_actor)],
    id_empleado: Annotated[int, Path(ge=1, le=9223372036854775807)],
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
    fecha_consulta: date | None = None,
) -> ResumenSaldoConsolidado:
    return await obtener_resumen_consolidado(sesion, id_empleado, fecha_consulta, actor)
