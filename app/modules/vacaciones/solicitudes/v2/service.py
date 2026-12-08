from itertools import groupby
from operator import itemgetter

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.modules.vacaciones.solicitudes.v2.repository import existe_empleado

from . import repository
from .archivos import LectorPDF, verificar_pdf
from .schema import DesgloseTramo, FuenteFormulario, SolicitudCrear, SolicitudCreada, TramoCreado
from .schema import EstadoTramo, MovimientoFuente, ResultadoSolicitud, ResultadoTramo


async def crear_solicitud(
    sesion: AsyncSession, datos: SolicitudCrear, actor: int, lector: LectorPDF
) -> SolicitudCreada:
    try:
        async with sesion.begin():
            respuesta = await registrar_en_transaccion(sesion, datos, actor, lector)
        return respuesta
    except DBAPIError as error:
        codigo = getattr(error.orig, "sqlstate", None)
        if codigo == "V3001":
            mensaje = getattr(error.orig.__cause__, "message", None)
            raise HTTPException(422, mensaje or "Las vacaciones y el permiso coinciden en una fecha activa.") from error
        if codigo == "P0001":
            mensaje = getattr(error.orig.__cause__, "message", None)
            raise HTTPException(409, mensaje or "La regla de vacaciones impide registrar la petición.") from error
        if codigo in {"P0002", "23502", "23503", "23505", "23514"}:
            raise HTTPException(409, "Revisa las referencias, los períodos, la ruta y los responsables del trámite.") from error
        if codigo in {"3F000", "42P01", "42883"}:
            raise HTTPException(503, "Faltan dependencias del esquema consolidado.") from error
        raise


async def registrar_en_transaccion(
    sesion: AsyncSession, datos: SolicitudCrear, actor: int, lector: LectorPDF
) -> SolicitudCreada:
    if datos.formulario is not None:
        raise HTTPException(422, "Use POST /solicitudes/borrador para preparar Word. Presente la solicitud con documentos PDF.")
    if not await existe_empleado(sesion, datos.id_empleado):
        raise HTTPException(404, "El empleado no existe en Core.")
    if actor != datos.id_empleado or datos.cupo_redondeado_th is not None:
        if not await repository.es_th(sesion, datos.id_empleado, actor):
            raise HTTPException(403, "Se requiere el responsable de TH asignado al empleado.")

    await repository.validar_cruce_ausencias(
        sesion, datos.id_empleado, "VACACIONES", datos.fecha_inicio, datos.fecha_fin
    )
    # Leer antes del INSERT evita retener el bloqueo del saldo durante el acceso al almacén.
    archivos = {}
    for tipo, formulario in (datos.documentos or {}).items():
        archivos[tipo] = await run_in_threadpool(
            verificar_pdf, lector, datos.id_empleado, formulario.sha256
        )

    solicitud = await repository.insertar_peticion(sesion, datos, actor)
    tramos = await repository.consultar_tramos(sesion, solicitud["id_solicitud"])
    # El desglose declarado acompaña al PDF. PostgreSQL determina el definitivo.
    desgloses = {
        tramo["tipo"]: DesgloseTramo(**{campo: tramo[campo] for campo in DesgloseTramo.model_fields})
        for tramo in tramos
    }
    declarados = {tipo: pdf.model_dump(include=set(DesgloseTramo.model_fields)) for tipo, pdf in datos.documentos.items()}
    if declarados != {tipo: desglose.model_dump() for tipo, desglose in desgloses.items()}:
        raise HTTPException(409, {
            "mensaje": "Los formularios deben coincidir con los tramos calculados.",
            "tramos": jsonable_encoder(desgloses),
        })

    documentos = []
    for tramo in tramos:
        tipo = tramo["tipo"]
        reservas = await repository.consultar_reservas(sesion, tramo["id_documento"], solicitud)
        definitivas = [FuenteFormulario.model_validate(r) for r in reservas]
        if datos.documentos[tipo].fuentes_previstas != definitivas:
            raise HTTPException(409, {
                "mensaje": "Cambió la distribución del saldo del formulario. Prepare un nuevo borrador y exporte su PDF.",
                "tipo": tipo,
            })
        version = await repository.registrar_version(
            sesion, tramo["id_documento"], archivos[tipo], actor
        )
        documentos.append(TramoCreado(**tramo, **version, sha256=archivos[tipo].huella.hex(), reservas=reservas))
    return SolicitudCreada(**solicitud, documentos=documentos)


async def obtener_resultado(sesion: AsyncSession, solicitud: int, actor: int) -> ResultadoSolicitud:
    filas = await repository.consultar_resultado(sesion, solicitud, actor)
    if not filas:
        raise HTTPException(404, "Solicitud de vacaciones no disponible para este empleado.")
    tramos = []
    for _, grupo in groupby(filas, key=itemgetter("id_documento")):
        filas_tramo = list(grupo)
        fuentes = [MovimientoFuente.model_validate(fila) for fila in filas_tramo if fila["primera_reserva"] is not None]
        tramos.append(ResultadoTramo(
            **{campo: filas_tramo[0][campo] for campo in EstadoTramo.model_fields}, fuentes=fuentes
        ))
    return ResultadoSolicitud(**filas[0], tramos=tramos)
