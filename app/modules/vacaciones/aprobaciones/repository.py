from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.aprobaciones.model import Aprobacion


# funcion asyn para aceptar varias consultas
# recibe la sesion para conectar con la base y busca la id de la solicitud
async def consultar_aprobaciones_por_solicitud(
    sesion: AsyncSession,
    id_solicitud: int,
    # va a devolver una lista
) -> list[Aprobacion]:
    # como el nombre dice, esta es la consulta con la base, seleccionamos de la tabla aprobaciones
    # donde la id de la solicitud sea igual a la id de la solicitud
    # ordenadas por fecha de mayor a menor, y si son nulos se van al final
    # si existen 2 aprobaciones iguales de tiempo, se ordenaran por su id
    consulta = (
        select(Aprobacion)
        .where(
            Aprobacion.id_solicitud == id_solicitud,
            Aprobacion.tipo_intervencion == "DECISION",
        )
        .order_by(Aprobacion.fecha.desc().nulls_last(), Aprobacion.id_aprobacion.desc())
    )
    # espera a la consulta con la base y devulve el resultado como lista
    resultado = await sesion.scalars(consulta)
    return list(resultado.all())


# comprobamos que exista el empleado que registra la decisión
async def existe_aprobador(sesion: AsyncSession, id_aprobador: int) -> bool:
    # la consulta en tipo texto para vere si existe el empleado, solo trae true o false
    consulta = text(
        "SELECT EXISTS (SELECT 1 FROM core.empleados WHERE id_empleado = :id_aprobador)"
    )
    return bool(await sesion.scalar(consulta, {"id_aprobador": id_aprobador}))


# guardamos la decisión dentro de la transacción que controla el servicio
async def insertar_aprobacion(
    sesion: AsyncSession, aprobacion: Aprobacion
) -> Aprobacion:
    sesion.add(aprobacion)
    await sesion.flush()
    await sesion.refresh(aprobacion)
    return aprobacion


# funcion para comprobar que el empleado esta habilitado como responsable de talento humano
async def es_responsable_talento_humano(sesion: AsyncSession, id_empleado: int) -> bool:
    consulta = text(
        "SELECT EXISTS (SELECT 1 FROM vacaciones.responsables_talento_humano "
        "WHERE id_empleado = :id AND activo = true AND rol = 'TH')"
    )
    return bool(await sesion.scalar(consulta, {"id": id_empleado}))


# la asignación local sirve para probar el módulo; Core deberá entregar la identidad real
async def consultar_rol(sesion: AsyncSession, id_empleado: int):
    return await sesion.scalar(
        text(
            "SELECT rol FROM vacaciones.responsables_talento_humano "
            "WHERE id_empleado=:id AND activo=true"
        ),
        {"id": id_empleado},
    )


# las vacaciones y permisos del personal registrado como TH los resuelve Financiero
# registrar un documento en nombre del empleado no permite aprobarlo por cuenta propia
async def validar_decisor(sesion: AsyncSession, id_aprobador: int, id_empleado: int):
    from fastapi import HTTPException

    if not await existe_aprobador(sesion, id_aprobador):
        raise HTTPException(404, "El empleado aprobador no existe.")
    if id_aprobador == id_empleado:
        raise HTTPException(
            403,
            "No se permite aprobar ni resolver el propio documento. TH requiere Vicerrectorado Financiero.",
        )
    rol_empleado = await consultar_rol(sesion, id_empleado)
    requerido = "VICERRECTORADO_FINANCIERO" if rol_empleado == "TH" else "TH"
    if await consultar_rol(sesion, id_aprobador) != requerido:
        raise HTTPException(403, f"Esta decisión corresponde a {requerido}.")
