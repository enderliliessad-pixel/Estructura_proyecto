from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.aprobaciones.repository import validar_decisor
from app.modules.vacaciones.parametros.service import validar_cola
from app.modules.vacaciones.ajustes import repository as repo
from app.modules.vacaciones.ajustes.schema import AjusteRespuesta, ReintegroRespuesta
from app.modules.vacaciones.aprobaciones.model import Aprobacion
from app.modules.vacaciones.aprobaciones.repository import (
    consultar_aprobaciones_por_solicitud,
)
from app.modules.vacaciones.aprobaciones.schema import AprobacionCrear
from app.modules.vacaciones.calculos.service import calcular_dias_solicitud
from app.modules.vacaciones.permisos.contabilidad import (
    consultar_acumulacion,
    convertir_horas_aprobadas,
    recalcular_reserva_comun,
)
from app.modules.vacaciones.permisos.model import Permiso
from app.modules.vacaciones.permisos.repository import bloquear_permiso_y_empleado
from app.modules.vacaciones.permisos.schema import PermisoRespuesta
from app.modules.vacaciones.permisos.service import (
    OBSERVACION,
    asignar_intervalo,
    validar_cruces,
    validar_historial,
    validar_responsable,
)
from app.modules.vacaciones.reservas.model import Descuento
from app.modules.vacaciones.reservas.repository import (
    bloquear_saldos,
    consultar_reservas,
)
from app.modules.vacaciones.reservas.service import descontar_reservas, reservar_dias
from app.modules.vacaciones.saldos.service import obtener_resumen_saldo
from app.modules.vacaciones.solicitudes.model import Solicitud
from app.modules.vacaciones.solicitudes.repository import (
    bloquear_solicitud_y_empleado,
    existe_empleado,
)
from app.modules.vacaciones.solicitudes.schema import SolicitudRespuesta


# función para respuesta ajuste
async def respuesta_ajuste(sesion: AsyncSession, ajuste):
    r = AjusteRespuesta.model_validate(ajuste)
    r.reintegros = [
        ReintegroRespuesta.model_validate(x)
        for x in await repo.consultar_reintegros(sesion, ajuste.id_aprobacion)
    ]
    return r


# función para obtener historial
async def obtener_historial(sesion: AsyncSession, id_empleado: int):
    if not await existe_empleado(sesion, id_empleado):
        raise HTTPException(status_code=404, detail="El empleado no existe.")
    return [
        await respuesta_ajuste(sesion, a)
        for a in await repo.consultar_historial(sesion, id_empleado)
    ]


# guardamos el documento y sus saldos antes o después del ajuste
async def fotografia(sesion: AsyncSession, documento, horas):
    esquema = PermisoRespuesta if horas else SolicitudRespuesta
    resultado = {
        "documento": esquema.model_validate(documento).model_dump(mode="json"),
        "saldos": (
            await obtener_resumen_saldo(sesion, documento.id_empleado)
        ).model_dump(mode="json"),
    }
    if horas:
        aprobados, pendientes, dias, resto, _ = await consultar_acumulacion(
            sesion, documento.id_empleado
        )
        resultado["acumulacion"] = {
            "minutos_aprobados": aprobados,
            "minutos_pendientes": pendientes,
            "dias_descontados_netos": dias,
            "minutos_restantes": resto,
        }
    return resultado


# devolvemos los días al período del descuento original y registramos la devolución
async def reintegrar(sesion: AsyncSession, ajuste, saldos, descuentos, cantidad, horas):
    faltan = Decimal(cantidad)
    for descuento, reintegrable in descuentos:
        if reintegrable < 0 or reintegrable > descuento.dias_descontados:
            raise HTTPException(
                status_code=409, detail="El historial de reintegros es inconsistente."
            )
        if faltan <= 0:
            break
        tomar = min(faltan, reintegrable)
        if tomar <= 0:
            continue
        saldo = saldos.get(descuento.id_saldo)
        if saldo is None or saldo.dias_utilizados < tomar:
            raise HTTPException(
                status_code=409,
                detail="El saldo no respalda el reintegro. Revisa ajustes externos o datos históricos.",
            )
        saldo.dias_utilizados -= tomar
        saldo.dias_disponibles += tomar
        sesion.add(
            Descuento(
                id_aprobacion=ajuste.id_aprobacion,
                id_empleado=ajuste.id_empleado,
                id_saldo=saldo.id_saldo,
                id_solicitud=descuento.id_solicitud,
                id_permiso=descuento.id_permiso,
                id_descuento_origen=descuento.id_descuento,
                tipo_movimiento="REINTEGRO",
                dias_descontados=tomar,
                es_anticipo=descuento.es_anticipo,
                fecha_registro=datetime.now(timezone.utc),
            )
        )
        faltan -= tomar
    if faltan:
        raise HTTPException(
            status_code=409,
            detail="Faltan descuentos trazables para devolver los días.",
        )


# función para reemplazar solicitud
async def reemplazar_solicitud(sesion: AsyncSession, original, datos, pendiente=False):
    dias = await calcular_dias_solicitud(sesion, datos.datos)
    nueva = Solicitud(
        id_empleado=original.id_empleado,
        tipo="VACACIONES",
        **datos.datos.model_dump(exclude={"dias_solicitados"}),
        dias_solicitados=dias,
        horas_solicitadas=Decimal("0.00"),
        estado="PENDIENTE",
        reserva_gestionada=False,
        fecha_solicitud=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    if original.gestion_th:
        nueva.gestion_th = {
            **original.gestion_th,
            "referencia": f"CORRECCION-SOL-{original.id_solicitud}",
            "referencia_original": original.gestion_th["referencia"],
            "motivo_correccion": datos.motivo,
            "id_responsable_correccion": datos.id_responsable,
        }
    if pendiente and not nueva.gestion_th:
        nueva.gestion_th = {
            "incluida_en_apertura": False,
            "referencia": f"CORRECCION-SOL-{original.id_solicitud}",
            "id_responsable": datos.id_responsable,
            "motivo": datos.motivo,
        }
    sesion.add(nueva)
    await sesion.flush()
    await reservar_dias(sesion, nueva)
    # la corrección del trabajador vuelve al circuito habitual de aprobación
    if pendiente:
        return nueva
    await descontar_reservas(sesion, nueva)
    nueva.estado = "APROBADA"
    sesion.add(
        Aprobacion(
            id_empleado=nueva.id_empleado,
            id_solicitud=nueva.id_solicitud,
            id_aprobador=datos.id_responsable,
            fecha=datetime.now(timezone.utc).replace(tzinfo=None),
            decision="APROBADA",
            despues={
                "id_parametro": await validar_cola(sesion),
                "autoaprobacion": False,
            },
            observacion=datos.motivo,
        )
    )
    await sesion.flush()
    return nueva


# función para reemplazar permiso
async def reemplazar_permiso(sesion: AsyncSession, original, datos):
    nuevo = Permiso(
        id_empleado=original.id_empleado,
        estado="PENDIENTE",
        gestionado=True,
        observacion=OBSERVACION,
        fecha_registro=datetime.now(timezone.utc),
    )
    if original.gestion_th:
        nuevo.gestion_th = {
            **original.gestion_th,
            "referencia": f"CORRECCION-PER-{original.id_permiso}",
            "referencia_original": original.gestion_th["referencia"],
            "motivo_correccion": datos.motivo,
            "id_responsable_correccion": datos.id_responsable,
        }
    asignar_intervalo(nuevo, datos.datos)
    await validar_cruces(sesion, nuevo)
    sesion.add(nuevo)
    await sesion.flush()
    await recalcular_reserva_comun(sesion, nuevo)
    await convertir_horas_aprobadas(
        sesion,
        nuevo,
        AprobacionCrear(id_aprobador=datos.id_responsable, observacion=datos.motivo),
    )
    return nuevo


# validamos el responsable y guardamos la anulación o corrección en una sola transacción
async def ajustar_documento(
    sesion: AsyncSession, identificador, datos, horas=False, corregir=False
):
    # Revierte y, opcionalmente, aprueba un reemplazo en UNA transacción.
    try:
        async with sesion.begin():
            respuesta = await procesar_ajuste(
                sesion, identificador, datos, horas, corregir
            )
    except IntegrityError:
        raise HTTPException(
            status_code=409,
            detail="El ajuste entra en conflicto con el historial o las referencias. No se guardó ningún cambio.",
        ) from None
    return respuesta


# el llamador abre la transacción; reutilizamos reintegros y reservas sin confirmar a medias
async def procesar_ajuste(
    sesion, identificador, datos, horas=False, corregir=False, pendiente=False
):
    documento = (
        await bloquear_permiso_y_empleado(sesion, identificador)
        if horas
        else await bloquear_solicitud_y_empleado(sesion, identificador)
    )
    if documento is None:
        raise HTTPException(status_code=404, detail="La solicitud no existe.")
    if corregir:
        from app.modules.vacaciones.saldos.service import fecha_actual

        # las fechas históricas las corrige el trabajador después de la verificación registrada
        if (
            not horas
            and not pendiente
            and (
                documento.fecha_inicio < fecha_actual()
                or datos.datos.fecha_inicio < fecha_actual()
            )
        ):
            raise HTTPException(
                409,
                "Usa revisión-fechas y corrección-fechas: TH verifica y el trabajador aplica el cambio.",
            )
        await validar_decisor(sesion, datos.id_responsable, documento.id_empleado)
        await validar_cola(sesion)
    else:
        from app.modules.vacaciones.solicitudes.service import (
            validar_peticion_cancelacion,
        )

        await validar_peticion_cancelacion(sesion, documento.id_empleado, datos)
    esperado = "APROBADO" if horas else "APROBADA"
    if documento.estado != esperado or await repo.consultar_ajuste_documento(
        sesion, identificador, horas
    ):
        raise HTTPException(
            status_code=409,
            detail="Solo se ajustan documentos aprobados que no hayan sido anulados o sustituidos.",
        )
    if horas:
        if not documento.gestionado:
            raise HTTPException(
                status_code=409,
                detail="El permiso histórico requiere conciliación antes de ajustar.",
            )
        await validar_historial(sesion, documento.id_empleado)
    else:
        if documento.tipo != "VACACIONES" or not documento.reserva_gestionada:
            raise HTTPException(
                status_code=409,
                detail="Se requieren vacaciones aprobadas con descuentos gestionados.",
            )
        decisiones = await consultar_aprobaciones_por_solicitud(sesion, identificador)
        if len(decisiones) != 1 or decisiones[0].decision != "APROBADA":
            raise HTTPException(
                status_code=409,
                detail="Revisa la decisión de aprobación original.",
            )
        if any(
            r.estado == "ACTIVA"
            for r in await consultar_reservas(sesion, identificador)
        ):
            raise HTTPException(
                status_code=409,
                detail="La solicitud aprobada conserva reservas activas inconsistentes.",
            )
    saldos = {
        s.id_saldo: s for s in await bloquear_saldos(sesion, documento.id_empleado)
    }
    antes = await fotografia(sesion, documento, horas)
    # Se completa como CORRECCION al enlazar el reemplazo; nada se confirma a mitad del flujo.
    ajuste = Aprobacion(
        id_empleado=documento.id_empleado,
        id_aprobador=datos.id_responsable,
        tipo_intervencion="REVERSO",
        decision="ANULADA",
        observacion=datos.motivo,
        fecha=datetime.now(timezone.utc).replace(tzinfo=None),
        id_solicitud=None if horas else identificador,
        id_permiso=identificador if horas else None,
        antes=antes,
        despues={},
    )
    sesion.add(ajuste)
    await sesion.flush()
    descuentos = await repo.consultar_descuentos_reintegrables(
        sesion, documento.id_empleado, None if horas else identificador
    )
    if horas:
        aprobados, _, dias, _, _ = await consultar_acumulacion(
            sesion, documento.id_empleado
        )
        cantidad = dias - (aprobados - documento.total_minutos) // 480
    else:
        cantidad = documento.dias_solicitados
        if (
            cantidad is None
            or cantidad <= 0
            or not descuentos
            or any(disponible != d.dias_descontados for d, disponible in descuentos)
            or sum((d.dias_descontados for d, _ in descuentos), Decimal("0.00"))
            != cantidad
        ):
            raise HTTPException(
                status_code=409,
                detail="Los descuentos no coinciden con el documento original.",
            )
    await reintegrar(sesion, ajuste, saldos, descuentos, cantidad, horas)
    documento.estado = "ANULADO" if horas else "ANULADA"
    await sesion.flush()
    if horas:
        await recalcular_reserva_comun(sesion, documento)
    nuevo = None
    if corregir:
        nuevo = (
            await reemplazar_permiso(sesion, documento, datos)
            if horas
            else await reemplazar_solicitud(
                sesion, documento, datos, pendiente=pendiente
            )
        )
        ajuste.tipo_intervencion = "CORRECCION"
        ajuste.decision = "CORREGIDA"
        if horas:
            ajuste.id_permiso_nuevo = nuevo.id_permiso
        else:
            ajuste.id_solicitud_nueva = nuevo.id_solicitud
    despues = await fotografia(sesion, documento, horas)
    if nuevo is not None:
        esquema = PermisoRespuesta if horas else SolicitudRespuesta
        despues["reemplazo"] = esquema.model_validate(nuevo).model_dump(mode="json")
    if not corregir:
        despues["peticion_cancelacion"] = datos.model_dump(mode="json")
    ajuste.despues = despues
    await sesion.flush()
    respuesta = await respuesta_ajuste(sesion, ajuste)
    return respuesta


# solo tratamos aquí solicitudes ya ocurridas; no confundimos sus fechas con la base del saldo
async def validar_fechas_historicas(sesion, solicitud, datos):
    from app.modules.vacaciones.saldos.service import fecha_actual
    from app.modules.vacaciones.saldos.repository import consultar_datos_empleado

    if solicitud is None:
        raise HTTPException(404, "La solicitud no existe.")
    if solicitud.tipo != "VACACIONES" or solicitud.estado not in {
        "PENDIENTE",
        "APROBADA",
        "HISTORICA",
    }:
        raise HTTPException(
            409,
            "Solo se revisan vacaciones pendientes, aprobadas o históricas vigentes.",
        )
    if (
        solicitud.fecha_fin is None
        or solicitud.fecha_fin >= fecha_actual()
        or datos.fecha_fin >= fecha_actual()
    ):
        raise HTTPException(
            422,
            "Esta operación corrige una ausencia que ya terminó; las fechas corregidas también deben ser pasadas.",
        )
    empleado = await consultar_datos_empleado(sesion, solicitud.id_empleado)
    if (
        empleado["fecha_ingreso"] is None
        or datos.fecha_inicio < empleado["fecha_ingreso"]
    ):
        raise HTTPException(
            422, "Las fechas deben pertenecer al vínculo laboral del trabajador."
        )
    if (solicitud.fecha_inicio, solicitud.fecha_fin) == (
        datos.fecha_inicio,
        datos.fecha_fin,
    ):
        raise HTTPException(422, "Indica una fecha diferente para corregir.")
    if solicitud.estado == "HISTORICA" or (
        solicitud.estado == "APROBADA" and not solicitud.reserva_gestionada
    ):
        # el Excel certifica el consumo anterior: una edición de fechas no reescribe la apertura
        if (
            datos.dias_certificados is None
            or datos.dias_certificados != solicitud.dias_solicitados
        ):
            raise HTTPException(
                409,
                "Confirma los días certificados del registro. Si cambia la cantidad histórica, TH debe revisar también el saldo; esta operación solo corrige fechas.",
            )
        from app.modules.vacaciones.historicos.repository import consultar_apertura
        from datetime import date

        if (solicitud.gestion_th or {}).get("incluida_en_apertura"):
            apertura = await consultar_apertura(sesion, solicitud.id_empleado)
            if not apertura or datos.fecha_fin > date.fromisoformat(
                apertura["datos"]["fecha_corte"]
            ):
                raise HTTPException(
                    409,
                    "Las fechas corregidas no están cubiertas por el corte que certificó ese consumo.",
                )


# la verificación guarda una fotografía del documento y las fechas exactas que TH revisó
async def revisar_fechas(sesion: AsyncSession, id_solicitud, datos):
    async with sesion.begin():
        solicitud = await bloquear_solicitud_y_empleado(sesion, id_solicitud)
        await validar_fechas_historicas(sesion, solicitud, datos)
        await validar_decisor(sesion, datos.id_responsable, solicitud.id_empleado)
        evento = Aprobacion(
            id_empleado=solicitud.id_empleado,
            id_solicitud=id_solicitud,
            id_aprobador=datos.id_responsable,
            tipo_intervencion="REVISION_FECHAS",
            decision="VERIFICADA",
            observacion=datos.motivo,
            fecha=datetime.now(timezone.utc).replace(tzinfo=None),
            antes=SolicitudRespuesta.model_validate(solicitud).model_dump(mode="json"),
            despues={"propuesta": datos.model_dump(mode="json")},
        )
        sesion.add(evento)
        await sesion.flush()
        return await respuesta_ajuste(sesion, evento)


# el trabajador ejecuta únicamente las fechas revisadas y conservamos ambos responsables
async def aplicar_fechas(sesion: AsyncSession, id_solicitud, datos):
    from app.modules.vacaciones.ajustes.schema import (
        RevisionFechasCrear,
        CorreccionSolicitudCrear,
    )
    from app.modules.vacaciones.solicitudes.schema import SolicitudActualizar
    from app.modules.vacaciones.reservas.service import (
        liberar_reservas,
        validar_solicitud_reservable,
    )

    try:
        async with sesion.begin():
            solicitud = await bloquear_solicitud_y_empleado(sesion, id_solicitud)
            if solicitud is None:
                raise HTTPException(404, "La solicitud no existe.")
            if datos.id_trabajador != solicitud.id_empleado:
                raise HTTPException(
                    403,
                    "Solo el trabajador de la solicitud puede aplicar la corrección.",
                )
            revision = await repo.consultar_revision_fechas(sesion, datos.id_revision)
            if (
                revision is None
                or revision.id_solicitud != id_solicitud
                or revision.id_empleado != solicitud.id_empleado
            ):
                raise HTTPException(
                    404, "La verificación no pertenece a esta solicitud."
                )
            if await repo.revision_fechas_utilizada(
                sesion, solicitud.id_empleado, datos.id_revision
            ):
                raise HTTPException(409, "La verificación ya fue utilizada.")
            antes = SolicitudRespuesta.model_validate(solicitud).model_dump(mode="json")
            if antes != revision.antes:
                raise HTTPException(
                    409,
                    "La solicitud cambió desde la verificación; TH debe revisarla nuevamente.",
                )
            propuesta = RevisionFechasCrear.model_validate(
                revision.despues["propuesta"]
            )
            await validar_fechas_historicas(sesion, solicitud, propuesta)
            await validar_decisor(sesion, revision.id_aprobador, solicitud.id_empleado)
            nueva = solicitud
            if solicitud.estado == "APROBADA" and solicitud.reserva_gestionada:
                # devolvemos el consumo anterior y reservamos el reemplazo pendiente, en la misma transacción
                cambio = CorreccionSolicitudCrear(
                    id_responsable=revision.id_aprobador,
                    motivo=propuesta.motivo,
                    datos=SolicitudActualizar(
                        fecha_inicio=propuesta.fecha_inicio,
                        fecha_fin=propuesta.fecha_fin,
                        motivo=solicitud.motivo,
                    ),
                )
                ajuste = await procesar_ajuste(
                    sesion, id_solicitud, cambio, corregir=True, pendiente=True
                )
                nueva = await sesion.get(Solicitud, ajuste.id_solicitud_nueva)
            else:
                if solicitud.estado == "PENDIENTE":
                    if await consultar_aprobaciones_por_solicitud(sesion, id_solicitud):
                        raise HTTPException(
                            409, "La solicitud ya tiene decisiones; revisa su estado."
                        )
                    await liberar_reservas(sesion, id_solicitud)
                    solicitud.dias_solicitados = await calcular_dias_solicitud(
                        sesion,
                        SolicitudActualizar(
                            fecha_inicio=propuesta.fecha_inicio,
                            fecha_fin=propuesta.fecha_fin,
                            motivo=solicitud.motivo,
                        ),
                    )
                    if not solicitud.gestion_th:
                        solicitud.gestion_th = {
                            "incluida_en_apertura": False,
                            "referencia": f"REVISION-FECHAS-{revision.id_aprobacion}",
                            "id_responsable": revision.id_aprobador,
                            "motivo": propuesta.motivo,
                        }
                solicitud.fecha_inicio = propuesta.fecha_inicio
                solicitud.fecha_fin = propuesta.fecha_fin
                await validar_solicitud_reservable(sesion, solicitud, conciliacion=True)
                if solicitud.estado == "PENDIENTE":
                    await reservar_dias(sesion, solicitud, conciliacion=True)
            # el estado histórico conserva sus días certificados; nunca se descuenta nuevamente
            if nueva.gestion_th:
                nueva.gestion_th = {
                    **nueva.gestion_th,
                    "ultima_revision_fechas": revision.id_aprobacion,
                    "fecha_inicio": nueva.fecha_inicio.isoformat(),
                    "fecha_fin": nueva.fecha_fin.isoformat(),
                }
            await sesion.flush()
            despues = SolicitudRespuesta.model_validate(nueva).model_dump(mode="json")
            evento = Aprobacion(
                id_empleado=solicitud.id_empleado,
                id_solicitud=id_solicitud,
                id_aprobador=datos.id_trabajador,
                tipo_intervencion="EDICION_FECHAS",
                decision="CORREGIDA",
                observacion=propuesta.motivo,
                fecha=datetime.now(timezone.utc).replace(tzinfo=None),
                antes=antes,
                despues={
                    "documento": despues,
                    "id_revision": revision.id_aprobacion,
                    "id_revisor": revision.id_aprobador,
                    "id_trabajador": datos.id_trabajador,
                    "referencia": propuesta.referencia,
                },
            )
            sesion.add(evento)
            await sesion.flush()
            return await respuesta_ajuste(sesion, evento)
    except IntegrityError:
        raise HTTPException(
            409,
            "La corrección entra en conflicto con el historial. No se guardó ningún cambio.",
        ) from None
