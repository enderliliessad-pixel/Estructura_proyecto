from tempfile import TemporaryFile

from fastapi import HTTPException
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from app.modules.vacaciones.solicitudes.v2.archivos import verificar_pdf_por_clave
from app.modules.vacaciones.solicitudes.v2.repository import es_th
from .repository import clave_archivo
from .schema import PDFPreparado
from .service import leer_documento


async def cargar(sesion, lector, documento, version, actor, archivo):
    estado = await leer_documento(sesion, documento, actor)
    actual = estado.versiones[-1]
    if version != actual.id or estado.decision_documental or estado.efecto != "PENDIENTE":
        raise HTTPException(409, "La carga requiere la versión vigente de un documento pendiente.")
    if actual.intervenciones and actual.intervenciones[-1].decision == "OBSERVADA":
        if actor != estado.id_empleado and not await es_th(sesion, estado.id_empleado, actor):
            raise HTTPException(403, "La corrección corresponde al titular o a su responsable de TH.")
    else:
        paso = estado.siguiente_paso
        if paso is None:
            raise HTTPException(409, "El documento no tiene un paso pendiente.")
        if paso.actor != actor:
            raise HTTPException(403, "El paso corresponde a otro responsable.")
    guardar = getattr(lector, "guardar_flujo", None)
    if guardar is None:
        raise HTTPException(503, "El almacén privado no admite la carga de PDF.")
    pdf = await run_in_threadpool(guardar, estado.id_empleado, archivo)
    return PDFPreparado(id_documento=documento, id_version=version, sha256=pdf.huella.hex())


def preparar_descarga(lector, clave, huella):
    copia = TemporaryFile()
    try:
        verificar_pdf_por_clave(lector, clave, huella, destino=copia)
        longitud = copia.tell()
        copia.seek(0)
        return copia, longitud
    except BaseException:
        copia.close()
        raise


async def descargar(sesion, lector, documento, version, actor, id_archivo):
    estado = await leer_documento(sesion, documento, actor)
    elegida = next((v for v in estado.versiones if v.id == version), None)
    if elegida is None:
        raise HTTPException(404, "La versión no pertenece al documento.")
    archivos = {elegida.archivo_base: elegida.sha256_base}
    ultimo = elegida.archivo_base
    for paso in elegida.intervenciones:
        archivos[paso.salida] = paso.sha256_salida
        ultimo = paso.salida
    seleccionado = id_archivo if id_archivo is not None else ultimo
    if seleccionado not in archivos:
        raise HTTPException(404, "El archivo no pertenece a esta versión.")
    clave = await clave_archivo(sesion, seleccionado)
    copia, longitud = await run_in_threadpool(preparar_descarga, lector, clave, archivos[seleccionado])
    nombre = f"documento-{documento}-version-{version}-archivo-{seleccionado}.pdf"
    def bloques():
        try:
            while bloque := copia.read(65536):
                yield bloque
        finally:
            copia.close()
    return StreamingResponse(bloques(), media_type="application/pdf", background=BackgroundTask(copia.close),
                             headers={"Content-Disposition": f'attachment; filename="{nombre}"',
                                      "Cache-Control": "private, no-store", "Content-Length": str(longitud)})
