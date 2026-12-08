from contextlib import asynccontextmanager

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.modules.vacaciones.solicitudes.v2.archivos import LectorPDF, verificar_pdf, verificar_pdf_por_clave
from app.modules.vacaciones.solicitudes.v2.repository import es_th, registrar_archivo, registrar_version

from . import repository
from .firmas import EvidenciaFirma, FirmaInvalida, VerificadorFirmas
from .schema import Documento, IntervencionCrear, VersionCorregida


@asynccontextmanager
async def transaccion_documental(sesion: AsyncSession):
    try:
        async with sesion.begin():
            yield
    except DBAPIError as error:
        codigo = getattr(error.orig, "sqlstate", None)
        if codigo == "V3001":
            mensaje = getattr(error.orig.__cause__, "message", None)
            raise HTTPException(422, mensaje or "Las vacaciones y el permiso coinciden en una fecha activa.") from error
        if codigo == "P0001":
            mensaje = getattr(error.orig.__cause__, "message", None)
            raise HTTPException(409, mensaje or "El trámite no cumple la regla institucional.") from error
        if codigo in {"P0002", "23502", "23505", "23503", "23514", "40001", "40P01"}:
            raise HTTPException(409, "La operación entra en conflicto con la versión, la ruta o el estado del documento.") from error
        if codigo in {"3F000", "42P01", "42883", "42703"}:
            raise HTTPException(503, "Faltan dependencias del esquema consolidado.") from error
        raise


async def leer_documento(sesion: AsyncSession, documento: int, actor: int) -> Documento:
    estado = await repository.consultar_documento(sesion, documento, actor)
    if estado is None:
        raise HTTPException(404, "Documento no disponible para este actor.")
    return estado


def verificar_dependencia(estado: Documento) -> None:
    # El tramo normal puede haberse rechazado mientras se verificaba la firma del anticipo.
    if estado.causa == "REQUIERE_NUEVA_SOLICITUD":
        raise HTTPException(409, "El tramo normal se cerró sin aprobación. Corresponde una nueva petición.")


async def intervenir(sesion: AsyncSession, documento: int, version: int, actor: int,
                     datos: IntervencionCrear, lector: LectorPDF,
                     verificador: VerificadorFirmas | None) -> Documento:
    async with transaccion_documental(sesion):
        estado = await leer_documento(sesion, documento, actor)
        actual = estado.versiones[-1]
        paso = estado.siguiente_paso
        if actual.id != version or paso is None or datos.orden != paso.orden:
            raise HTTPException(409, "La versión o el paso solicitado ya no está disponible.")
        if actor != paso.actor:
            raise HTTPException(403, "El paso corresponde a otro responsable.")
        if datos.decision == "CONFORME" and paso.firma_requerida and datos.medio == "CHECK":
            raise HTTPException(422, "Este paso requiere una firma.")
        requiere_entrega = (datos.decision == "CONFORME" and paso.rol == "JEFE_INMEDIATO"
                            and estado.tipo != "PERMISO")
        if requiere_entrega != datos.entrega_verificada:
            raise HTTPException(422, "El visto bueno de entrega corresponde a la conformidad del jefe en vacaciones.")
        ultima = actual.intervenciones[-1] if actual.intervenciones else None
        entrada = ultima.salida if ultima else actual.archivo_base
        huella = ultima.sha256_salida if ultima else actual.sha256_base
        if datos.sha256_entrada != huella:
            raise HTTPException(409, "El PDF de entrada difiere del archivo vigente para este paso.")

        clave = await repository.clave_archivo(sesion, entrada)
        pdf_entrada = await run_in_threadpool(verificar_pdf_por_clave, lector, clave, huella)
        salida = entrada
        constancia = None
        if datos.medio != "CHECK":
            if verificador is None:
                raise HTTPException(503, "Falta conectar el verificador institucional de firmas.")
            pdf_salida = await run_in_threadpool(verificar_pdf, lector, estado.id_empleado, datos.sha256_salida)
            evidencia = EvidenciaFirma(documento, version, paso.orden, actor, datos.decision,
                                       datos.medio, pdf_entrada, pdf_salida, datos.referencia_evidencia,
                                       datos.entrega_verificada, datos.observacion)
            try:
                constancia = await verificador.verificar(evidencia, lector)
            except FirmaInvalida as error:
                raise HTTPException(422, "No se pudo validar el PDF presentado con el medio de firma elegido.") from error
            except OSError as error:
                raise HTTPException(503, "El verificador no está disponible. Revise la configuración de confianza y el almacén de PDF.") from error
            if not isinstance(constancia, str) or not constancia.strip():
                raise HTTPException(503, "El verificador no devolvió una constancia.")
            salida = await registrar_archivo(sesion, pdf_salida)

        await repository.insertar_intervencion(sesion, documento, version, actor, datos, entrada, salida, constancia)
        resultado = await leer_documento(sesion, documento, actor)
        # El trigger ya tomó el bloqueo del empleado. Se revierte si el otro tramo cerró la petición primero.
        verificar_dependencia(resultado)
    return resultado


async def corregir(sesion: AsyncSession, documento: int, actor: int, datos: VersionCorregida,
                   lector: LectorPDF) -> Documento:
    async with transaccion_documental(sesion):
        estado = await leer_documento(sesion, documento, actor)
        if actor != estado.id_empleado and not await es_th(sesion, estado.id_empleado, actor):
            raise HTTPException(403, "La corrección corresponde al titular o a su responsable de TH.")
        anterior = estado.versiones[-1]
        if (estado.decision_documental or estado.efecto != "PENDIENTE"
                or anterior.id != datos.id_version_observada or not anterior.intervenciones
                or anterior.intervenciones[-1].decision != "OBSERVADA"):
            raise HTTPException(409, "La corrección requiere la versión vigente observada.")
        pdf = await run_in_threadpool(verificar_pdf, lector, estado.id_empleado, datos.sha256)
        nueva = await registrar_version(sesion, documento, pdf, actor)
        if nueva["numero_version"] != anterior.numero + 1:
            raise HTTPException(409, "Otra corrección ya sustituyó la versión indicada.")
        resultado = await leer_documento(sesion, documento, actor)
        verificar_dependencia(resultado)
    return resultado


async def archivar(sesion, documento, datos, actor, lector):
    async with transaccion_documental(sesion):
        estado = await leer_documento(sesion, documento, actor)
        if not await es_th(sesion, estado.id_empleado, actor):
            raise HTTPException(403, "Sólo el responsable de TH registra el archivo.")
        final = await repository.pdf_resuelto(sesion, documento)
        if final is None:
            raise HTTPException(409, "El archivo requiere resolución aprobada y efecto aplicado.")
        if final["sha256"] != datos.sha256:
            raise HTTPException(409, "Se requiere la huella del PDF final de la resolución aprobada.")
        await run_in_threadpool(verificar_pdf_por_clave, lector, final["clave_objeto"], datos.sha256)
        await repository.archivar(sesion, documento, final["id"], datos.referencia_fisica, actor)
        acuse = await repository.acuse(sesion, documento)
        if acuse["referencia_fisica"] != datos.referencia_fisica or acuse["archivado_por"] != actor:
            raise HTTPException(409, "El documento ya tiene un acuse diferente.")
        return acuse


async def cancelar_fecha(sesion, documento, datos, actor):
    async with transaccion_documental(sesion):
        estado = await leer_documento(sesion, documento, actor)
        if not await es_th(sesion, estado.id_empleado, actor):
            raise HTTPException(403, "La cancelación debe registrarla TH.")
        await repository.cancelar_fecha(sesion, documento, datos, actor)
        for fila in await repository.cancelaciones(sesion, documento):
            if fila["fecha_goce"] == datos.fecha_goce:
                if (fila["motivo"], fila["autoriza"], fila["registra_th"]) != (datos.motivo, datos.autoriza, actor):
                    raise HTTPException(409, "La fecha ya tiene otra cancelación.")
                return fila
        raise HTTPException(409, "La fecha indicada carece de un cargo de vacaciones para devolver.")
