from datetime import date, datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.aprobaciones.model import Aprobacion
from app.modules.vacaciones.calculos.service import calcular_dias_solicitud
from app.modules.vacaciones.historicos.repository import consultar_apertura
from app.modules.vacaciones.permisos.model import Permiso
from app.modules.vacaciones.permisos.schema import PermisoRespuesta
from app.modules.vacaciones.permisos.service import (
    asignar_intervalo,
    validar_cruces,
    validar_responsable,
    validar_historial,
)
from app.modules.vacaciones.permisos.contabilidad import recalcular_reserva_comun
from app.modules.vacaciones.regularizaciones.repository import referencia_registrada
from app.modules.vacaciones.reservas.service import (
    reservar_dias,
    validar_solicitud_reservable,
)
from app.modules.vacaciones.saldos.service import fecha_actual
from app.modules.vacaciones.solicitudes.model import Solicitud
from app.modules.vacaciones.solicitudes.repository import bloquear_empleado
from app.modules.vacaciones.solicitudes.schema import SolicitudRespuesta


# comprobamos el respaldo antes de permitir un registro anterior al corte histórico
async def validar_respaldo(sesion: AsyncSession, datos, inicio, fin):
    await validar_responsable(sesion, datos.id_responsable)
    from app.modules.vacaciones.saldos.repository import consultar_datos_empleado

    empleado = await consultar_datos_empleado(sesion, datos.datos.id_empleado)
    if empleado["fecha_ingreso"] is None or inicio < empleado["fecha_ingreso"]:
        raise HTTPException(
            422,
            "Revisa la fecha de ingreso: la ausencia no puede ser anterior al vínculo laboral.",
        )
    if fin >= fecha_actual():
        raise HTTPException(
            422,
            "La regularización corresponde a una ausencia que terminó antes de hoy.",
        )
    if await referencia_registrada(sesion, datos.datos.id_empleado, datos.referencia):
        raise HTTPException(409, "La referencia ya se registró para este empleado.")
    apertura = await consultar_apertura(sesion, datos.datos.id_empleado)
    if datos.incluida_en_apertura:
        if not apertura or fin > date.fromisoformat(apertura["datos"]["fecha_corte"]):
            raise HTTPException(
                409,
                "Para marcarla como contabilizada debe existir una apertura cuyo corte cubra toda la ausencia.",
            )
    respaldo = datos.model_dump(mode="json", exclude={"datos"})
    respaldo["fecha_registro"] = datetime.now(timezone.utc).isoformat()
    respaldo["fecha_inicio"] = inicio.isoformat()
    respaldo["fecha_fin"] = fin.isoformat()
    return respaldo


# el documento, su reserva y el evento del historial se confirman juntos
# una ausencia ya incluida solamente aporta evidencia; no vuelve a consumir días ni minutos
async def registrar(sesion: AsyncSession, datos, horas=False):
    try:
        async with sesion.begin():
            empleado = datos.datos.id_empleado
            await bloquear_empleado(sesion, empleado)
            inicio = datos.datos.fecha if horas else datos.datos.fecha_inicio
            fin = inicio if horas else datos.datos.fecha_fin
            respaldo = await validar_respaldo(sesion, datos, inicio, fin)
            incluida = datos.incluida_en_apertura
            if horas:
                documento = Permiso(
                    id_empleado=empleado,
                    gestionado=not incluida,
                    estado="HISTORICO" if incluida else "PENDIENTE",
                    observacion="Regularización documentada por Talento Humano",
                    fecha_registro=datetime.now(timezone.utc),
                    gestion_th=respaldo,
                )
                asignar_intervalo(documento, datos.datos)
                # validamos el cruce en ambos casos; el respaldo habilita la fecha anterior al corte
                # para el caso contabilizado omitimos solo esa validación de corte, no los cruces
                await validar_cruces(sesion, documento, validar_corte=False)
                if not incluida:
                    await validar_historial(sesion, empleado)
                sesion.add(documento)
                await sesion.flush()
                if not incluida:
                    await recalcular_reserva_comun(sesion, documento)
                respuesta = PermisoRespuesta.model_validate(documento)
            else:
                # los días ya contabilizados vienen certificados en la hoja, no se recalculan con feriados actuales
                dias = (
                    datos.datos.dias_solicitados
                    if incluida
                    else await calcular_dias_solicitud(sesion, datos.datos)
                )
                if dias is None:
                    raise HTTPException(
                        422, "Indica los días certificados en la hoja histórica."
                    )
                documento = Solicitud(
                    **datos.datos.model_dump(exclude={"dias_solicitados"}),
                    dias_solicitados=dias,
                    gestion_th=respaldo,
                    reserva_gestionada=False,
                    estado="HISTORICA" if incluida else "PENDIENTE",
                    fecha_solicitud=datetime.now(timezone.utc).replace(tzinfo=None)
                )
                await validar_solicitud_reservable(sesion, documento)
                sesion.add(documento)
                await sesion.flush()
                if not incluida:
                    await reservar_dias(sesion, documento)
                respuesta = SolicitudRespuesta.model_validate(documento)
            # reutilizamos aprobaciones como historial, sin fingir una aprobación del documento
            sesion.add(
                Aprobacion(
                    id_empleado=empleado,
                    id_aprobador=datos.id_responsable,
                    tipo_intervencion="REGULARIZACION",
                    decision="REGISTRADA",
                    fecha=datetime.now(timezone.utc).replace(tzinfo=None),
                    observacion=datos.motivo,
                    antes={},
                    despues=respuesta.model_dump(mode="json"),
                )
            )
            await sesion.flush()
            return respuesta
    except IntegrityError:
        raise HTTPException(
            409,
            "El registro entra en conflicto con los datos existentes. No se guardó ningún cambio.",
        ) from None
