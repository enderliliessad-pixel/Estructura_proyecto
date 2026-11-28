import json
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.documentos.router import Actor, Identificador, Lector, Sesion
from app.modules.vacaciones.documentos.service import transaccion_documental
from app.modules.vacaciones.permisos.v2 import service as permisos
from app.modules.vacaciones.permisos.v2.schema import Permiso, PermisoEditar, PermisoRegistro
from app.modules.vacaciones.solicitudes.v2 import service as solicitudes
from app.modules.vacaciones.solicitudes.v2.schema import (
    Id, ResultadoSolicitud, SolicitudCrear, SolicitudCreada, SolicitudEditar,
)


class AutorizacionTramo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_documento: Id
    id_autoridad: Id


class PeticionCancelacion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id_solicitante: Id
    motivo: str = Field(min_length=1, max_length=2000)
    referencia: str = Field(min_length=1, max_length=150)
    autorizaciones: list[AutorizacionTramo] = Field(min_length=1)


class SolicitudEditada(SolicitudCreada):
    sustituye: int


class PermisoEditado(Permiso):
    sustituye: int


router = APIRouter(tags=["Trámites pendientes"], responses={
    401: {"description": "Se requiere identidad."},
    403: {"description": "Actor sin atribución sobre este trámite."},
    404: {"description": "El trámite no existe para esta clase."},
    409: {"description": "Conflicto de estado, autorización documental, PDF, fechas o saldo."},
    422: {"description": "Datos inválidos o cruce entre permiso y vacaciones."},
})


async def retirar_en_transaccion(sesion: AsyncSession, tramite: int, tipo: Literal["VACACIONES", "PERMISO"],
                                actor: int, peticion: PeticionCancelacion | None = None) -> int:
    # NULL distingue la edición. PostgreSQL exige su sucesora al confirmar la transacción.
    parametros = {"tramite": tramite, "tipo": tipo, "actor": actor, "titular": None,
                  "motivo": None, "referencia": None, "autorizaciones": None}
    if peticion is not None:
        parametros.update(titular=peticion.id_solicitante, motivo=peticion.motivo,
                          referencia=peticion.referencia, autorizaciones=json.dumps([a.model_dump() for a in peticion.autorizaciones]))
    try:
        return await sesion.scalar(text("""
            SELECT vacaciones_v3.retirar_pendiente(:tramite,:tipo,:actor,:titular,:motivo,:referencia,
                                                   CAST(:autorizaciones AS jsonb))
        """), parametros)
    except DBAPIError as error:
        codigo = getattr(error.orig, "sqlstate", None)
        if codigo == "V3403":
            raise HTTPException(403, "La gestión no corresponde al actor o al titular indicado.") from error
        if codigo == "V3404":
            raise HTTPException(404, "Trámite inexistente para esta operación.") from error
        raise


@router.put("/solicitudes/{id_solicitud}", summary="Sustituir una solicitud pendiente y recalcular sus tramos")
async def editar_solicitud(id_solicitud: Identificador, datos: SolicitudEditar,
                           actor: Actor, lector: Lector, sesion: Sesion) -> SolicitudEditada:
    async with transaccion_documental(sesion):
        empleado = await retirar_en_transaccion(sesion, id_solicitud, "VACACIONES", actor)
        peticion = SolicitudCrear(**datos.model_dump(), id_empleado=empleado, sustituye=id_solicitud)
        nueva = await solicitudes.registrar_en_transaccion(sesion, peticion, actor, lector)
        return SolicitudEditada(**nueva.model_dump(), sustituye=id_solicitud)


@router.patch("/solicitudes/{id_solicitud}/cancelar", summary="Registrar por TH el retiro de todos los tramos pendientes")
async def cancelar_solicitud(id_solicitud: Identificador, datos: PeticionCancelacion,
                             actor: Actor, sesion: Sesion) -> ResultadoSolicitud:
    async with transaccion_documental(sesion):
        await retirar_en_transaccion(sesion, id_solicitud, "VACACIONES", actor, datos)
        return await solicitudes.obtener_resultado(sesion, id_solicitud, actor)


@router.put("/permisos/{permiso}", summary="Sustituir el horario y el formulario de un permiso pendiente")
async def editar_permiso(permiso: Identificador, datos: PermisoEditar,
                        actor: Actor, lector: Lector, sesion: Sesion) -> PermisoEditado:
    async with transaccion_documental(sesion):
        empleado = await retirar_en_transaccion(sesion, permiso, "PERMISO", actor)
        if datos.desde.date() < datetime.now(ZoneInfo("America/Guayaquil")).date():
            raise HTTPException(422, "La edición del permiso requiere una fecha actual o futura.")
        anterior = await permisos.leer(sesion, permiso, actor)
        peticion = PermisoRegistro(**datos.model_dump(), id_empleado=empleado, modalidad=anterior.modalidad,
                                  variante_documental=anterior.variante_documental)
        nuevo = await permisos.registrar_en_transaccion(sesion, peticion, actor, lector, sustituye=permiso)
        return PermisoEditado(**nuevo.model_dump(), sustituye=permiso)


@router.patch("/permisos/{permiso}/cancelar", summary="Registrar por TH el retiro de un permiso pendiente")
async def cancelar_permiso(permiso: Identificador, datos: PeticionCancelacion,
                          actor: Actor, sesion: Sesion) -> Permiso:
    async with transaccion_documental(sesion):
        await retirar_en_transaccion(sesion, permiso, "PERMISO", actor, datos)
        return await permisos.leer(sesion, permiso, actor)
