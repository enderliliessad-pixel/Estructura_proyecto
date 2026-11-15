from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import obtener_sesion
from app.modules.vacaciones.empleados.schema import EmpleadoEstadoRespuesta
from app.modules.vacaciones.empleados.service import listar_empleados

router = APIRouter(prefix="/empleados", tags=["Estado laboral del personal"])


# consultamos todo el personal por páginas; el estado laboral se administra en Core
@router.get(
    "",
    response_model=list[EmpleadoEstadoRespuesta],
    summary="Consultar empleados activos e inactivos",
    description="Lee core.empleados.estado. true significa activo, false inactivo y null sin definir. Omite estado para incluir todos. Usa limite y desplazamiento para recorrer el personal. No modifica datos de Core.",
)
async def consultar_estado_empleados(
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
    estado: bool | None = None,
    limite: Annotated[int, Query(ge=1, le=200)] = 50,
    desplazamiento: Annotated[int, Query(ge=0)] = 0,
) -> list[EmpleadoEstadoRespuesta]:
    return await listar_empleados(sesion, estado, limite, desplazamiento)
