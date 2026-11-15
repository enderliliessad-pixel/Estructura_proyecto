from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.aprobaciones.repository import consultar_rol
from app.modules.vacaciones.parametros import repository as repo
from app.modules.vacaciones.parametros.model import Parametro
from app.modules.vacaciones.parametros.schema import ParametroRespuesta


# importamos la fecha dentro de la función para compartir el calendario sin crear un ciclo
def hoy():
    from app.modules.vacaciones.saldos.service import fecha_actual

    return fecha_actual()


# una versión empieza a regir al comienzo del día indicado, en la fecha local del instituto
async def obtener_estado(sesion: AsyncSession):
    versiones = await repo.consultar_versiones(sesion)
    vigentes = [v for v in versiones if v.vigente_desde <= hoy()]
    futuras = [v for v in versiones if v.vigente_desde > hoy()]
    if not vigentes:
        raise HTTPException(503, "No hay reglas vigentes. Revisa SQL 08.")
    return {
        "vigente": ParametroRespuesta.model_validate(vigentes[-1]),
        "programada": (
            ParametroRespuesta.model_validate(futuras[0]) if futuras else None
        ),
        "decisiones_en_espera": bool(futuras),
    }


# los cálculos consultan la versión vigente; no hay valores de respaldo ocultos en el código
async def obtener_valores(sesion: AsyncSession):
    return (await obtener_estado(sesion))["vigente"].valores


# dejamos la solicitud pendiente y conservamos su reserva mientras llega la nueva regla
async def validar_cola(sesion: AsyncSession):
    estado = await obtener_estado(sesion)
    if estado["decisiones_en_espera"]:
        raise HTTPException(
            409,
            f"Las decisiones están en cola hasta {estado['programada'].vigente_desde}.",
        )
    return estado["vigente"].id_parametro


# guardamos una versión nueva; nunca reescribimos una regla que ya se utilizó
async def programar(sesion: AsyncSession, datos):
    try:
        async with sesion.begin():
            await repo.bloquear_reglas(sesion, exclusivo=True)
            if await consultar_rol(sesion, datos.id_responsable) != "TH":
                raise HTTPException(
                    403, "El responsable debe estar habilitado en Talento Humano."
                )
            if (
                await consultar_rol(sesion, datos.id_financiero)
                != "VICERRECTORADO_FINANCIERO"
            ):
                raise HTTPException(
                    403, "Se requiere el responsable del Vicerrectorado Financiero."
                )
            if datos.vigente_desde <= hoy():
                raise HTTPException(
                    422,
                    "Programa una fecha futura; no se cambian reglas retroactivamente.",
                )
            if (await obtener_estado(sesion))["programada"]:
                raise HTTPException(
                    409, "Ya existe una versión pendiente de entrar en vigor."
                )
            version = Parametro(
                **datos.model_dump(exclude={"valores"}),
                valores=datos.valores.model_dump(),
                fecha_registro=datetime.now(timezone.utc).replace(tzinfo=None),
            )
            await repo.insertar_version(sesion, version)
            return ParametroRespuesta.model_validate(version)
    except IntegrityError:
        raise HTTPException(
            409,
            "La fecha, referencia o responsables entran en conflicto. No se guardó el cambio.",
        ) from None


# el historial permite explicar qué valores existían antes y quién respaldó cada cambio
async def obtener_historial(sesion: AsyncSession):
    return [
        ParametroRespuesta.model_validate(v)
        for v in await repo.consultar_versiones(sesion)
    ]
