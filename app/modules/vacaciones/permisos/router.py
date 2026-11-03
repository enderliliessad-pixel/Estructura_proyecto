from typing import Annotated
from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import obtener_sesion
from app.modules.vacaciones.aprobaciones.schema import AprobacionCrear, RechazoCrear
from app.modules.vacaciones.permisos import service
from app.modules.vacaciones.permisos.schema import (
    ConciliacionPermisoCrear, DescuentoHorasRespuesta, PermisoActualizar, PermisoCrear,
    PermisoRespuesta, ReservaHorasRespuesta, ResumenHorasRespuesta,
)

router = APIRouter(prefix="/permisos", tags=["Permisos por horas"])
Sesion = Annotated[AsyncSession, Depends(obtener_sesion)]
Identificador = Annotated[int, Path(ge=1, le=9223372036854775807)]


@router.get("/{id_empleado}", response_model=list[PermisoRespuesta], summary="Consultar permisos de un trabajador")
async def consultar_permisos(id_empleado: Identificador, sesion: Sesion):
    return await service.obtener_permisos_por_empleado(sesion, id_empleado)


@router.post("", response_model=PermisoRespuesta, status_code=201, summary="Registrar permiso a cargo de vacaciones")
async def crear_permiso(datos: PermisoCrear, sesion: Sesion):
    return await service.crear_permiso(sesion, datos)


@router.get("/{id_empleado}/resumen", response_model=ResumenHorasRespuesta, summary="Consultar acumulación, sobrante y reserva común")
async def resumen(id_empleado: Identificador, sesion: Sesion):
    return await service.obtener_resumen_horas(sesion, id_empleado)


@router.get("/{id_empleado}/reservas", response_model=list[ReservaHorasRespuesta], summary="Consultar historial de la reserva común")
async def reservas(id_empleado: Identificador, sesion: Sesion):
    return await service.obtener_reservas(sesion, id_empleado)


@router.get("/detalle/{id_permiso}", response_model=PermisoRespuesta, summary="Consultar un permiso")
async def detalle(id_permiso: Identificador, sesion: Sesion):
    return await service.obtener_permiso(sesion, id_permiso)


@router.put("/detalle/{id_permiso}", response_model=PermisoRespuesta, summary="Editar permiso pendiente y recalcular reserva")
async def editar(id_permiso: Identificador, datos: PermisoActualizar, sesion: Sesion):
    return await service.actualizar_permiso(sesion, id_permiso, datos)


@router.patch("/detalle/{id_permiso}/cancelar", response_model=PermisoRespuesta, summary="Cancelar permiso pendiente")
async def cancelar(id_permiso: Identificador, sesion: Sesion):
    return await service.cancelar_permiso(sesion, id_permiso)


@router.post("/detalle/{id_permiso}/aprobacion", response_model=PermisoRespuesta, summary="Aprobar por Talento Humano y convertir horas")
async def aprobar(id_permiso: Identificador, datos: AprobacionCrear, sesion: Sesion):
    return await service.decidir_permiso(sesion, id_permiso, datos, aprobar=True)


@router.post("/detalle/{id_permiso}/rechazo", response_model=PermisoRespuesta, summary="Rechazar por Talento Humano y liberar reserva")
async def rechazar(id_permiso: Identificador, datos: RechazoCrear, sesion: Sesion):
    return await service.decidir_permiso(sesion, id_permiso, datos, aprobar=False)


@router.post("/detalle/{id_permiso}/conciliacion", response_model=PermisoRespuesta, summary="Incorporar un permiso pendiente antiguo revisado")
async def conciliar(id_permiso: Identificador, datos: ConciliacionPermisoCrear, sesion: Sesion):
    return await service.conciliar_permiso(sesion, id_permiso, datos)


@router.get("/detalle/{id_permiso}/descuentos", response_model=list[DescuentoHorasRespuesta], summary="Consultar períodos descontados por esta aprobación")
async def descuentos(id_permiso: Identificador, sesion: Sesion):
    return await service.obtener_descuentos(sesion, id_permiso)
