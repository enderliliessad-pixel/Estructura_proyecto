from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.modules.vacaciones.documentos.router import Actor, Identificador, Sesion
from app.modules.vacaciones.solicitudes.v2.repository import es_th
from . import repository
from .schema import Movimiento, PermisoListado, ResumenHoras, SolicitudListado

router = APIRouter(tags=["Consultas por trabajador"])
Limite = Annotated[int, Query(ge=1, le=100)]
Desplazamiento = Annotated[int, Query(ge=0, le=9223372036854775807)]


async def verificar_acceso(sesion: Sesion, empleado: int, actor: int):
    if empleado != actor and not await es_th(sesion, empleado, actor):
        raise HTTPException(403, "Se requiere al titular o a su responsable de TH.")


@router.get("/solicitudes/empleados/{id_empleado}", summary="Listar solicitudes de vacaciones del trabajador")
async def solicitudes(id_empleado: Identificador, actor: Actor, sesion: Sesion,
                      limite: Limite = 25, desplazamiento: Desplazamiento = 0) -> list[SolicitudListado]:
    await verificar_acceso(sesion, id_empleado, actor)
    return await repository.solicitudes(sesion, id_empleado, limite, desplazamiento)


@router.get("/permisos/empleados/{id_empleado}", summary="Listar permisos por horas del trabajador")
async def permisos(id_empleado: Identificador, actor: Actor, sesion: Sesion,
                   limite: Limite = 25, desplazamiento: Desplazamiento = 0) -> list[PermisoListado]:
    await verificar_acceso(sesion, id_empleado, actor)
    return await repository.permisos(sesion, id_empleado, limite, desplazamiento)


@router.get("/permisos/empleados/{id_empleado}/resumen", summary="Consultar acumulación de minutos")
async def resumen(id_empleado: Identificador, actor: Actor, sesion: Sesion) -> ResumenHoras:
    await verificar_acceso(sesion, id_empleado, actor)
    return await repository.resumen_horas(sesion, id_empleado)


@router.get("/ajustes/empleados/{id_empleado}", summary="Consultar movimientos y ajustes del trabajador como TH")
async def historial(id_empleado: Identificador, actor: Actor, sesion: Sesion,
                    limite: Limite = 25, desplazamiento: Desplazamiento = 0) -> list[Movimiento]:
    if not await es_th(sesion, id_empleado, actor):
        raise HTTPException(403, "Se requiere el responsable de TH asignado al trabajador.")
    return await repository.historial(sesion, id_empleado, limite, desplazamiento)
