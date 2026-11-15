from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.parametros.model import Parametro


# todas las escrituras leen esta fila primero; un cambio de reglas toma el bloqueo exclusivo
# PostgreSQL permite varios lectores, pero espera a que terminen antes de insertar una versión
async def bloquear_reglas(sesion: AsyncSession, exclusivo=False):
    fila = await sesion.scalar(
        select(Parametro)
        .where(Parametro.id_parametro == 1)
        .with_for_update(read=not exclusivo)
    )
    if fila is None:
        raise HTTPException(
            503, "Falta la versión inicial de parámetros. Aplica SQL 08."
        )


# ordenamos las versiones por vigencia para conservar el historial del acuerdo
async def consultar_versiones(sesion: AsyncSession):
    return list(
        (
            await sesion.scalars(select(Parametro).order_by(Parametro.vigente_desde))
        ).all()
    )


# flush obtiene el identificador, pero la confirmación depende del servicio
async def insertar_version(sesion: AsyncSession, version):
    sesion.add(version)
    await sesion.flush()
    return version
