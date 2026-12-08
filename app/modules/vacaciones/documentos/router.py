from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, UploadFile
from starlette.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import obtener_sesion
from app.core.identidad import obtener_actor
from app.modules.vacaciones.solicitudes.v2.archivos import LectorPDF, obtener_lector_pdf

from .schema import PDFPreparado
from .transferencia import cargar, descargar
from .firmas import VerificadorFirmas, obtener_verificador
from . import repository
from .schema import ArchivoTH, AcuseArchivo, CancelacionFecha, CancelacionRegistrada
from .service import archivar, cancelar_fecha
from .schema import Documento, IntervencionCrear, VersionCorregida
from .service import corregir, intervenir, leer_documento, transaccion_documental


router = APIRouter(prefix="/documentos", tags=["Documentos y firmas"])
Identificador = Annotated[int, Path(ge=1, le=9223372036854775807)]
Sesion = Annotated[AsyncSession, Depends(obtener_sesion)]
Actor = Annotated[int, Depends(obtener_actor)]
Lector = Annotated[LectorPDF, Depends(obtener_lector_pdf)]


@router.get("/{id_documento}", summary="Consultar ruta, versiones e intervenciones del documento")
async def consultar(id_documento: Identificador, sesion: Sesion, actor: Actor) -> Documento:
    async with transaccion_documental(sesion):
        return await leer_documento(sesion, id_documento, actor)


@router.post("/{id_documento}/versiones/{id_version}/intervenciones", status_code=201,
             summary="Registrar la intervención del responsable del paso vigente")
async def registrar_intervencion(
    id_documento: Identificador, id_version: Identificador, datos: IntervencionCrear,
    sesion: Sesion, actor: Actor, lector: Lector,
    verificador: Annotated[VerificadorFirmas | None, Depends(obtener_verificador)],
) -> Documento:
    return await intervenir(sesion, id_documento, id_version, actor, datos, lector, verificador)


@router.post("/{id_documento}/versiones", status_code=201,
             summary="Vincular la corrección de una versión observada")
async def registrar_correccion(
    id_documento: Identificador, datos: VersionCorregida, sesion: Sesion, actor: Actor, lector: Lector,
) -> Documento:
    return await corregir(sesion, id_documento, actor, datos, lector)


@router.post("/{id_documento}/archivo", summary="Registrar en TH el PDF aprobado y su referencia física")
async def archivar_documento(id_documento: Identificador, datos: ArchivoTH, sesion: Sesion, actor: Actor,
                             lector: Lector) -> AcuseArchivo:
    return await archivar(sesion, id_documento, datos, actor, lector)


@router.get("/{id_documento}/archivo", summary="Consultar el acuse del expediente")
async def consultar_archivo(id_documento: Identificador, sesion: Sesion, actor: Actor) -> AcuseArchivo:
    await leer_documento(sesion, id_documento, actor)
    acuse = await repository.acuse(sesion, id_documento)
    if acuse is None:
        raise HTTPException(404, "Pendiente de archivo en TH.")
    return acuse


@router.post("/{id_documento}/cancelaciones-parciales", summary="Registrar la cancelación autorizada de una fecha")
async def cancelar_goce(id_documento: Identificador, datos: CancelacionFecha, sesion: Sesion,
                        actor: Actor) -> CancelacionRegistrada:
    return await cancelar_fecha(sesion, id_documento, datos, actor)


@router.get("/{id_documento}/cancelaciones-parciales", summary="Consultar los reintegros por fecha y fuente")
async def consultar_cancelaciones(id_documento: Identificador, sesion: Sesion, actor: Actor) -> list[CancelacionRegistrada]:
    await leer_documento(sesion, id_documento, actor)
    return await repository.cancelaciones(sesion, id_documento)


@router.post("/{id_documento}/versiones/{id_version}/pdf", summary="Preparar el PDF de corrección o intervención")
async def cargar_pdf(id_documento: Identificador, id_version: Identificador, archivo: UploadFile,
                     sesion: Sesion, actor: Actor, lector: Lector) -> PDFPreparado:
    return await cargar(sesion, lector, id_documento, id_version, actor, archivo.file)


@router.get("/{id_documento}/versiones/{id_version}/pdf", summary="Descargar el PDF de una versión",
            response_class=StreamingResponse, responses={200: {"content": {"application/pdf": {
                "schema": {"type": "string", "format": "binary"}}}}})
async def descargar_pdf(id_documento: Identificador, id_version: Identificador, sesion: Sesion,
                        actor: Actor, lector: Lector,
                        id_archivo: Annotated[int | None, Query(gt=0, le=9223372036854775807)] = None):
    return await descargar(sesion, lector, id_documento, id_version, actor, id_archivo)
