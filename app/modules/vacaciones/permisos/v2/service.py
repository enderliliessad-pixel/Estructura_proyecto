from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.modules.vacaciones.documentos.service import transaccion_documental
from app.modules.vacaciones.solicitudes.v2.repository import existe_empleado
from app.modules.vacaciones.solicitudes.v2.archivos import LectorPDF, verificar_pdf
from app.modules.vacaciones.solicitudes.v2.repository import es_th, registrar_archivo, registrar_version
from app.modules.vacaciones.solicitudes.v2.repository import validar_cruce_ausencias
from . import repository
from .schema import AnulacionMinutosCrear, CierreCrear, Permiso, PermisoCrear, PermisoRegistro


async def exigir_th(sesion: AsyncSession, empleado: int, actor: int):
    if not await es_th(sesion, empleado, actor):
        raise HTTPException(403, "Se requiere el responsable de TH del empleado.")


async def leer(sesion: AsyncSession, permiso: int, actor: int) -> Permiso:
    detalle = await repository.consultar(sesion, permiso, actor)
    if detalle is None:
        raise HTTPException(404, "Permiso no disponible para este actor.")
    return detalle


async def crear(sesion: AsyncSession, datos: PermisoCrear, actor: int, lector: LectorPDF):
    async with transaccion_documental(sesion):
        return await registrar_en_transaccion(sesion, datos, actor, lector)


async def registrar_en_transaccion(sesion: AsyncSession, datos: PermisoRegistro, actor: int,
                                  lector: LectorPDF, sustituye: int | None = None) -> Permiso:
    if datos.formulario is not None:
        raise HTTPException(422, "Use POST /permisos/borrador para preparar Word. Presente el permiso con sha256_formulario del PDF.")
    if not await existe_empleado(sesion, datos.id_empleado):
        raise HTTPException(404, "Empleado inexistente.")
    if datos.id_empleado != actor:
        await exigir_th(sesion, datos.id_empleado, actor)
    await validar_cruce_ausencias(
        sesion, datos.id_empleado, "PERMISO", datos.desde.date(), datos.hasta.date()
    )
    pdf = await run_in_threadpool(verificar_pdf, lector, datos.id_empleado, datos.sha256_formulario)
    permiso, documento = await repository.crear(sesion, datos, sustituye)
    await registrar_version(sesion, documento, pdf, actor)
    return await leer(sesion, permiso, actor)


async def adjuntar(sesion: AsyncSession, permiso: int, huella: str, actor: int, lector: LectorPDF):
    async with transaccion_documental(sesion):
        detalle = await leer(sesion, permiso, actor)
        pdf = await run_in_threadpool(verificar_pdf, lector, detalle.id_empleado, huella)
        archivo = await registrar_archivo(sesion, pdf)
        await repository.adjuntar(sesion, permiso, archivo, actor)
        return await leer(sesion, permiso, actor)


async def cerrar(sesion: AsyncSession, permiso: int, datos: CierreCrear, actor: int):
    async with transaccion_documental(sesion):
        detalle = await leer(sesion, permiso, actor)
        await exigir_th(sesion, detalle.id_empleado, actor)
        if detalle.modalidad == "MEDICO" and datos.estado_respaldo == "ACEPTADO" and datos.minutos_recuperados:
            raise HTTPException(422, "Un permiso médico con certificado aceptado no admite recuperación.")
        if datos.id_archivo is not None and not any(r.id_archivo == datos.id_archivo for r in detalle.respaldos):
            raise HTTPException(409, "El respaldo debe presentarse previamente para este permiso.")
        await repository.cerrar(sesion, permiso, datos, actor)
        return await leer(sesion, permiso, actor)


async def anular_minutos(sesion: AsyncSession, permiso: int, datos: AnulacionMinutosCrear, actor: int):
    async with transaccion_documental(sesion):
        detalle = await leer(sesion, permiso, actor)
        await exigir_th(sesion, detalle.id_empleado, actor)
        nuevo = await repository.anular_minutos(sesion, permiso, datos.id_cierre_anterior, datos.minutos, actor, datos.motivo)
        if nuevo is None:
            raise HTTPException(409, "El cierre indicado no pertenece al permiso.")
        return await leer(sesion, permiso, actor)


async def revertir(sesion: AsyncSession, permiso: int, conversion: int, motivo: str, actor: int):
    async with transaccion_documental(sesion):
        detalle = await leer(sesion, permiso, actor)
        await exigir_th(sesion, detalle.id_empleado, actor)
        if not any(c.id_conversion == conversion for c in detalle.cargos):
            raise HTTPException(404, "La conversión no contiene minutos de este permiso.")
        await repository.revertir(sesion, conversion, actor, motivo)
        return await leer(sesion, permiso, actor)


async def liquidar_pendientes(sesion: AsyncSession, empleado: int, actor: int):
    async with transaccion_documental(sesion):
        await exigir_th(sesion, empleado, actor)
        return await repository.liquidar_pendientes(sesion, empleado)
