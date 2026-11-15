from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import obtener_sesion
from app.modules.vacaciones.parametros.schema import (
    EstadoParametros,
    ParametroCrear,
    ParametroRespuesta,
)
from app.modules.vacaciones.parametros import service

# main añade el prefijo común de vacaciones; aquí definimos solo la sección
router = APIRouter(prefix="/parametros", tags=["Reglas de vacaciones"])


# summary y description son textos de Swagger; los comentarios explican el código
@router.get(
    "",
    response_model=EstadoParametros,
    summary="Consultar reglas vigentes y espera de solicitudes",
)
async def consultar(sesion: Annotated[AsyncSession, Depends(obtener_sesion)]):
    return await service.obtener_estado(sesion)


# esta operación registra el acuerdo; los identificadores todavía no acreditan una sesión de Core
@router.post(
    "",
    response_model=ParametroRespuesta,
    status_code=201,
    summary="Programar una nueva versión de las reglas",
    description="Requiere responsables de TH y Financiero, motivo y referencia del acuerdo. Los pendientes esperan hasta la vigencia. Integración de identidad con Core pendiente.",
)
async def programar(
    datos: ParametroCrear, sesion: Annotated[AsyncSession, Depends(obtener_sesion)]
):
    return await service.programar(sesion, datos)


# conservamos las versiones anteriores para poder revisar las decisiones
@router.get(
    "/historial",
    response_model=list[ParametroRespuesta],
    summary="Consultar versiones de las reglas",
)
async def historial(sesion: Annotated[AsyncSession, Depends(obtener_sesion)]):
    return await service.obtener_historial(sesion)
