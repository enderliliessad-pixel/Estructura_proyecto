from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import obtener_sesion
from app.core.identidad import obtener_actor

from .archivos import LectorPDF, obtener_lector_pdf
from .schema import AvisoTramo, ResultadoSolicitud, SolicitudCrear, SolicitudCreada
from .repository import consultar_avisos
from .service import crear_solicitud, obtener_resultado


router = APIRouter(prefix="/solicitudes", tags=["Solicitudes consolidadas"])


@router.post(
    "", status_code=201, summary="Crear petición y reservar vacaciones por tramo",
    description="Presenta los PDF privados preparados a partir del borrador Word. PostgreSQL calcula las fechas, "
                "los días y las reservas. La primera versión se registra al confirmar la petición.",
    responses={
        401: {"description": "Falta identidad del actor."},
        403: {"description": "El actor carece de la designación de TH necesaria."},
        404: {"description": "El empleado no existe."},
        409: {"description": "Conflicto de saldo, fechas, formularios o configuración de la ruta."},
        503: {"description": "Almacén o esquema consolidado indisponible."},
    },
)
async def registrar_solicitud(
    datos: SolicitudCrear,
    actor: Annotated[int, Depends(obtener_actor)],
    lector: Annotated[LectorPDF, Depends(obtener_lector_pdf)],
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> SolicitudCreada:
    return await crear_solicitud(sesion, datos, actor, lector)


@router.get("/mis-avisos", summary="Consultar los resultados definitivos de mis tramos")
async def mis_avisos(
    actor: Annotated[int, Depends(obtener_actor)],
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
    limite: Annotated[int, Query(ge=1, le=100)] = 25,
    desplazamiento: Annotated[int, Query(ge=0, le=9223372036854775807)] = 0,
) -> list[AvisoTramo]:
    filas = await consultar_avisos(sesion, actor, limite, desplazamiento)
    return [AvisoTramo.model_validate(fila) for fila in filas]


@router.get("/{id_solicitud}/resultado", summary="Consultar la solicitud, sus documentos por tramo y el efecto en el saldo",
            responses={404: {"description": "Solicitud no disponible para este empleado."}})
async def resultado_solicitud(
    id_solicitud: Annotated[int, Path(ge=1, le=9223372036854775807)],
    actor: Annotated[int, Depends(obtener_actor)],
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> ResultadoSolicitud:
    return await obtener_resultado(sesion, id_solicitud, actor)
