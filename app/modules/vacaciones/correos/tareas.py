import asyncio
import logging

from celery import Celery
from sqlalchemy import text

from app.core.config import obtener_configuracion
from app.core.database import crear_conexion
from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF
from .gmail import CorreoConfig, enviar_gmail, mensaje


app = Celery("vacaciones", broker=CorreoConfig().redis_url)
app.conf.update(task_ignore_result=True, task_default_queue="vacaciones.correos",
                beat_schedule={"procesar-correos": {"task": "vacaciones.correos.procesar", "schedule": 15.0}})

PENDIENTE = text("""
    SELECT c.*,a.clave_objeto,encode(a.sha256,'hex') huella,v.numero,
           c.evento IN ('REVISION','OBSERVADA') AND (
              EXISTS(SELECT FROM vacaciones_v3.resoluciones WHERE documento=c.documento)
              OR EXISTS(SELECT FROM vacaciones_v3.efectos_documento WHERE documento=c.documento)
              OR EXISTS(SELECT FROM vacaciones_v3.versiones WHERE documento=c.documento AND numero>v.numero)
              OR (c.evento='REVISION' AND EXISTS(SELECT FROM vacaciones_v3.intervenciones
                                                  WHERE version=c.version AND orden=c.orden))
           ) AS superado
    FROM vacaciones_v3.correos_documentales c JOIN vacaciones_v3.archivos a ON a.id=c.archivo
    JOIN vacaciones_v3.versiones v ON v.id=c.version
    WHERE c.aceptado_en IS NULL AND NOT c.omitido AND c.disponible_en<=now()
    ORDER BY c.id LIMIT 1 FOR UPDATE OF c SKIP LOCKED
""")


async def procesar_uno(engine, config, lector, enviar=enviar_gmail):
    async with engine.begin() as conn:
        fila = (await conn.execute(PENDIENTE)).mappings().one_or_none()
        if fila is None:
            return False
        params = {"id": fila["id"]}
        if fila["superado"]:
            await conn.execute(text("UPDATE vacaciones_v3.correos_documentales SET omitido=true WHERE id=:id"), params)
            return True
        try:
            correo = await asyncio.to_thread(mensaje, fila, config, lector)
            params["gmail"] = await asyncio.to_thread(enviar, correo, config)
        except Exception as error:
            params.update(error=type(error).__name__, demora=min(3600, 30 * 2 ** min(fila["intentos"], 7)))
            logging.getLogger(__name__).warning("Correo %s pendiente de reintento (%s)", fila["id"], params["error"])
            await conn.execute(text("""
                UPDATE vacaciones_v3.correos_documentales SET intentos=intentos+1,ultimo_error=:error,
                    disponible_en=clock_timestamp()+make_interval(secs=>:demora) WHERE id=:id
            """), params)
        else:
            await conn.execute(text("""
                UPDATE vacaciones_v3.correos_documentales SET aceptado_en=clock_timestamp(),id_gmail=:gmail,
                    intentos=intentos+1,ultimo_error=NULL WHERE id=:id
            """), params)
        return True


async def drenar():
    config = CorreoConfig()
    if not config.correo_pruebas_activo:
        return
    db = obtener_configuracion()
    if not all((db.directorio_pdf_vacaciones, config.gmail_token, config.correo_remitente,
                config.correo_titular_prueba, config.correo_responsable_prueba)):
        raise RuntimeError("Complete la configuración del correo de prueba y del directorio de PDF.")
    engine = crear_conexion(db)
    try:
        lector = DirectorioPDF(db.directorio_pdf_vacaciones)
        for _ in range(25):
            if not await procesar_uno(engine, config, lector):
                break
    finally:
        await engine.dispose()


@app.task(name="vacaciones.correos.procesar")
def procesar():
    asyncio.run(drenar())
