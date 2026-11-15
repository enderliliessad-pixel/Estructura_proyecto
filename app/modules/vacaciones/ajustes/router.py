from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import obtener_sesion
from app.modules.vacaciones.ajustes.schema import (
    AjusteRespuesta,
    RevisionFechasCrear,
    CorreccionFechasCrear,
    CorreccionPermisoCrear,
    CorreccionSolicitudCrear,
    ReversoCrear,
)
from app.modules.vacaciones.ajustes.service import (
    ajustar_documento,
    obtener_historial,
    revisar_fechas,
    aplicar_fechas,
)

router = APIRouter(
    prefix="/ajustes",
    tags=["Ajustes e historial de vacaciones"],
)


# recibimos la petición y llamamos al servicio para revertir solicitud
@router.post(
    "/solicitudes/{id_solicitud}/reverso",
    response_model=AjusteRespuesta,
    status_code=201,
)
async def revertir_solicitud(
    id_solicitud: Annotated[int, Path(ge=1, le=9223372036854775807)],
    datos: ReversoCrear,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> AjusteRespuesta:
    return await ajustar_documento(sesion, id_solicitud, datos)


# recibimos la petición y llamamos al servicio para corregir solicitud
@router.post(
    "/solicitudes/{id_solicitud}/correccion",
    response_model=AjusteRespuesta,
    status_code=201,
)
async def corregir_solicitud(
    id_solicitud: Annotated[int, Path(ge=1, le=9223372036854775807)],
    datos: CorreccionSolicitudCrear,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> AjusteRespuesta:
    return await ajustar_documento(sesion, id_solicitud, datos, corregir=True)


# recibimos la petición y llamamos al servicio para revertir permiso
@router.post(
    "/permisos/{id_permiso}/reverso", response_model=AjusteRespuesta, status_code=201
)
async def revertir_permiso(
    id_permiso: Annotated[int, Path(ge=1, le=9223372036854775807)],
    datos: ReversoCrear,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> AjusteRespuesta:
    return await ajustar_documento(sesion, id_permiso, datos, horas=True)


# recibimos la petición y llamamos al servicio para corregir permiso
@router.post(
    "/permisos/{id_permiso}/correccion", response_model=AjusteRespuesta, status_code=201
)
async def corregir_permiso(
    id_permiso: Annotated[int, Path(ge=1, le=9223372036854775807)],
    datos: CorreccionPermisoCrear,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> AjusteRespuesta:
    return await ajustar_documento(sesion, id_permiso, datos, horas=True, corregir=True)


# recibimos la petición y llamamos al servicio para historial
@router.get(
    "/empleados/{id_empleado}",
    response_model=list[AjusteRespuesta],
)
async def historial(
    id_empleado: Annotated[int, Path(ge=1, le=9223372036854775807)],
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> list[AjusteRespuesta]:
    return await obtener_historial(sesion, id_empleado)


# TH verifica las fechas propuestas sin editar todavía la solicitud
@router.post(
    "/solicitudes/{id_solicitud}/revision-fechas",
    response_model=AjusteRespuesta,
    status_code=201,
    summary="Verificar una corrección de fechas históricas",
    description="TH revisa las fechas y el documento de respaldo. Para personal de TH verifica Financiero. Devuelve id_aprobacion como id_revision; todavía no cambia la solicitud.",
)
async def verificar_fechas(
    id_solicitud: Annotated[int, Path(ge=1, le=9223372036854775807)],
    datos: RevisionFechasCrear,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> AjusteRespuesta:
    return await revisar_fechas(sesion, id_solicitud, datos)


# el trabajador aplica la revisión y el historial identifica a quien revisó y a quien modificó
@router.post(
    "/solicitudes/{id_solicitud}/correccion-fechas",
    response_model=AjusteRespuesta,
    status_code=201,
    summary="Aplicar las fechas históricas verificadas, como trabajador",
    description="Requiere id_trabajador e id_revision. Una revisión se usa una vez y pierde validez si cambia el documento. Un documento aprobado con descuentos gestionados se sustituye por otro pendiente de aprobación. Los históricos incluidos en apertura conservan sus días certificados.",
)
async def corregir_fechas_trabajador(
    id_solicitud: Annotated[int, Path(ge=1, le=9223372036854775807)],
    datos: CorreccionFechasCrear,
    sesion: Annotated[AsyncSession, Depends(obtener_sesion)],
) -> AjusteRespuesta:
    return await aplicar_fechas(sesion, id_solicitud, datos)
