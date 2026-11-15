from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import obtener_sesion
from app.modules.vacaciones.regularizaciones.schema import (
    RegularizacionPermiso,
    RegularizacionSolicitud,
)
from app.modules.vacaciones.regularizaciones.service import registrar
from app.modules.vacaciones.solicitudes.schema import SolicitudRespuesta
from app.modules.vacaciones.permisos.schema import PermisoRespuesta

# la regularización es una operación de TH, separada del formulario ordinario
router = APIRouter(prefix="/regularizaciones", tags=["Regularizaciones de TH"])


# Swagger explica la diferencia entre guardar evidencia y solicitar un descuento pendiente
@router.post(
    "/solicitudes",
    response_model=SolicitudRespuesta,
    status_code=201,
    summary="Registrar vacaciones que ya ocurrieron",
    description="TH aporta motivo y referencia. Si el consumo está incluido en la apertura, se conserva como HISTORICA sin descontar. En otro caso queda PENDIENTE para el circuito de decisión disponible; registrar no equivale a aprobar.",
)
async def solicitud(
    datos: RegularizacionSolicitud,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
):
    return await registrar(sesion, datos)


# los permisos ya contabilizados tampoco vuelven a entrar en la acumulación de minutos
@router.post(
    "/permisos",
    response_model=PermisoRespuesta,
    status_code=201,
    summary="Registrar un permiso por horas que ya ocurrió",
    description="Exige respaldo de TH y revisión contra su fuente. HISTORICO aporta evidencia sin sumar minutos; PENDIENTE conserva las validaciones y aprobación del módulo.",
)
async def permiso(
    datos: RegularizacionPermiso,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
):
    return await registrar(sesion, datos, horas=True)
