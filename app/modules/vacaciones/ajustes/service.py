from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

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


# convertimos el ajuste de la base de datos al esquema que devolverá la API
async def respuesta_ajuste(sesion: AsyncSession, ajuste):
    # model_validate obtiene los campos del ajuste y valida su estructura
    r = AjusteRespuesta.model_validate(ajuste)

    # consultamos las devoluciones relacionadas con este ajuste
    # convertimos cada registro al esquema de respuesta de reintegros
    r.reintegros = [
        ReintegroRespuesta.model_validate(x)
        for x in await repo.consultar_reintegros(sesion, ajuste.id_aprobacion)
    ]

    # devolvemos el ajuste con su lista de reintegros
    return r


# consultamos las correcciones y anulaciones registradas para un empleado
async def obtener_historial(sesion: AsyncSession, id_empleado: int):
    # comprobamos que el empleado exista antes de consultar su historial
    if not await existe_empleado(sesion, id_empleado):
        raise HTTPException(status_code=404, detail="El empleado no existe.")

    # consultamos los ajustes y preparamos cada respuesta con sus reintegros
    return [
        await respuesta_ajuste(sesion, a)
        for a in await repo.consultar_historial(sesion, id_empleado)
    ]


# preparamos una copia del documento y sus saldos para conservar su estado
# se utiliza antes y después del ajuste para consultar qué cambió
async def fotografia(sesion: AsyncSession, documento, horas):
    # elegimos el esquema según sea un permiso por horas o una solicitud
    esquema = PermisoRespuesta if horas else SolicitudRespuesta

    resultado = {
        # convertimos el documento a un diccionario compatible con JSON
        "documento": esquema.model_validate(documento).model_dump(mode="json"),

        # consultamos y convertimos también el resumen de saldos del empleado
        "saldos": (
            await obtener_resumen_saldo(sesion, documento.id_empleado)
        ).model_dump(mode="json"),
    }

    # para los permisos guardamos además el estado de la acumulación de horas
    if horas:
        # recibimos minutos aprobados, pendientes, días netos y minutos sobrantes
        # el guion bajo indica que no utilizaremos el último valor devuelto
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


# devolvemos los días a los períodos de donde se descontaron originalmente
async def reintegrar(sesion: AsyncSession, ajuste, saldos, descuentos, cantidad, horas):
    # Decimal permite trabajar con cantidades decimales exactas
    # faltan contiene los días que todavía debemos devolver
    faltan = Decimal(cantidad)

    # cada elemento incluye el descuento original y lo que aún se puede devolver
    for descuento, reintegrable in descuentos:
        # comprobamos que la cantidad reintegrable sea coherente con el descuento
        if reintegrable < 0 or reintegrable > descuento.dias_descontados:
            raise HTTPException(
                status_code=409,
                detail="El historial de reintegros es inconsistente.",
            )

        # terminamos el recorrido cuando ya devolvimos toda la cantidad
        if faltan <= 0:
            break

        # tomamos la menor cantidad entre lo pendiente y lo reintegrable
        tomar = min(faltan, reintegrable)

        # pasamos al siguiente descuento si este ya no tiene días por devolver
        if tomar <= 0:
            continue

        # buscamos el saldo del período que recibió el descuento original
        saldo = saldos.get(descuento.id_saldo)

        # el saldo debe existir y tener suficientes días utilizados para devolverlos
        if saldo is None or saldo.dias_utilizados < tomar:
            raise HTTPException(
                status_code=409,
                detail="El saldo no respalda el reintegro. Revisa ajustes externos o datos históricos.",
            )

        # reducimos los días utilizados y aumentamos los disponibles
        saldo.dias_utilizados -= tomar
        saldo.dias_disponibles += tomar

        # añadimos el movimiento de devolución a la sesión
        # la transacción del ajuste confirmará todos los cambios al finalizar
        sesion.add(
            Descuento(
                # relacionamos la devolución con el ajuste que la autorizó
                id_aprobacion=ajuste.id_aprobacion,
                id_empleado=ajuste.id_empleado,
                id_saldo=saldo.id_saldo,

                # conservamos la referencia al documento del descuento original
                id_solicitud=descuento.id_solicitud,
                id_permiso=descuento.id_permiso,

                # identificamos exactamente qué descuento estamos compensando
                id_descuento_origen=descuento.id_descuento,

                # el tipo indica que esta cantidad corresponde a una devolución
                tipo_movimiento="REINTEGRO",

                # guardamos los días devueltos como una cantidad positiva
                dias_descontados=tomar,

                # conservamos si el descuento original correspondía a un anticipo
                es_anticipo=descuento.es_anticipo,

                # registramos la fecha y hora de la devolución en UTC
                fecha_registro=datetime.now(timezone.utc),
            )
        )

        # restamos lo devuelto de la cantidad que todavía falta reintegrar
        faltan -= tomar

    # si quedan días pendientes, el historial no respalda la devolución completa
    # la excepción hará que la transacción del ajuste revierta sus cambios
    if faltan:
        raise HTTPException(
            status_code=409,
            detail="Faltan descuentos trazables para devolver los días.",
        )


# creamos la solicitud corregida para reemplazar a la original
async def reemplazar_solicitud(sesion: AsyncSession, original, datos):
    # recalculamos los días usando las fechas y las validaciones de solicitudes
    dias = await calcular_dias_solicitud(sesion, datos.datos)

    nueva = Solicitud(
        # la solicitud corregida pertenece al mismo empleado
        id_empleado=original.id_empleado,
        tipo="VACACIONES",

        # model_dump convierte los datos corregidos a un diccionario
        # ** pasa sus campos como argumentos al crear la solicitud
        # excluimos los días recibidos porque utilizaremos el cálculo del servidor
        **datos.datos.model_dump(exclude={"dias_solicitados"}),
        dias_solicitados=dias,
        horas_solicitadas=Decimal("0.00"),

        # comienza pendiente para pasar por el proceso de reserva y descuento
        estado="PENDIENTE",
        reserva_gestionada=False,

        # esta columna guarda UTC sin información de zona horaria
        fecha_solicitud=datetime.now(timezone.utc).replace(tzinfo=None),
    )

    # añadimos la nueva solicitud a la sesión
    sesion.add(nueva)

    # enviamos la inserción a la base para obtener su ID
    # flush todavía permite revertir los cambios de la transacción
    await sesion.flush()

    # validamos la solicitud y reservamos los días de los períodos disponibles
    await reservar_dias(sesion, nueva)

    # convertimos las reservas en descuentos y actualizamos los saldos
    await descontar_reservas(sesion, nueva)

    # el reemplazo queda aprobado como parte de la corrección de Talento Humano
    nueva.estado = "APROBADA"

    # registramos quién aprobó la nueva solicitud y el motivo del ajuste
    sesion.add(
        Aprobacion(
            id_empleado=nueva.id_empleado,
            id_solicitud=nueva.id_solicitud,
            id_aprobador=datos.id_responsable,
            fecha=datetime.now(timezone.utc).replace(tzinfo=None),
            decision="APROBADA",
            observacion=datos.motivo,
        )
    )

    # enviamos los cambios pendientes dentro de la misma transacción
    await sesion.flush()

    return nueva


# creamos el permiso corregido para reemplazar al original
async def reemplazar_permiso(sesion: AsyncSession, original, datos):
    nuevo = Permiso(
        id_empleado=original.id_empleado,
        estado="PENDIENTE",

        # indicamos que este permiso utiliza el control de acumulación del sistema
        gestionado=True,
        observacion=OBSERVACION,
        fecha_registro=datetime.now(timezone.utc),
    )

    # asignamos la fecha, el horario y el motivo, y calculamos su duración
    asignar_intervalo(nuevo, datos.datos)

    # comprobamos que cumpla el corte histórico y no se cruce con otros documentos
    await validar_cruces(sesion, nuevo)

    sesion.add(nuevo)

    # obtenemos el ID del nuevo permiso para relacionar sus movimientos
    await sesion.flush()

    # recalculamos la reserva compartida de los permisos pendientes del empleado
    await recalcular_reserva_comun(sesion, nuevo)

    # aprobamos el permiso y convertimos las horas acumuladas en días cuando corresponda
    # también se conservan los minutos sobrantes y se registra la aprobación
    await convertir_horas_aprobadas(
        sesion,
        nuevo,
        AprobacionCrear(
            id_aprobador=datos.id_responsable,
            observacion=datos.motivo,
        ),
    )

    return nuevo


# gestionamos la anulación o corrección de solicitudes y permisos aprobados
# horas=True selecciona permisos por horas
# corregir=True indica que debemos crear un reemplazo aprobado
async def ajustar_documento(
    sesion: AsyncSession, identificador, datos, horas=False, corregir=False
):
    try:
        # iniciamos una transacción para guardar todos los cambios juntos
        # si ocurre una excepción, se revierten los cambios de esta operación
        async with sesion.begin():
            # buscamos y bloqueamos al empleado y al documento correspondiente
            # el bloqueo coordina esta operación con otras modificaciones simultáneas
            documento = (
                await bloquear_permiso_y_empleado(sesion, identificador)
                if horas
                else await bloquear_solicitud_y_empleado(sesion, identificador)
            )

            if documento is None:
                raise HTTPException(
                    status_code=404,
                    detail="La solicitud no existe.",
                )

            # verificamos que el responsable esté habilitado en Talento Humano
            await validar_responsable(sesion, datos.id_responsable)

            # permisos y solicitudes utilizan estas formas distintas del estado
            esperado = "APROBADO" if horas else "APROBADA"

            # exigimos que el documento esté aprobado y no tenga un ajuste anterior
            if documento.estado != esperado or await repo.consultar_ajuste_documento(
                sesion, identificador, horas
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Solo se ajustan documentos aprobados que no hayan sido anulados o sustituidos.",
                )

            if horas:
                # un permiso antiguo debe estar incorporado al control de horas
                if not documento.gestionado:
                    raise HTTPException(
                        status_code=409,
                        detail="El permiso histórico requiere conciliación antes de ajustar.",
                    )

                # revisamos que el historial permita recalcular la acumulación
                await validar_historial(sesion, documento.id_empleado)

            else:
                # exigimos una solicitud de vacaciones con descuentos gestionados
                if documento.tipo != "VACACIONES" or not documento.reserva_gestionada:
                    raise HTTPException(
                        status_code=409,
                        detail="Se requieren vacaciones aprobadas con descuentos gestionados.",
                    )

                # consultamos la decisión registrada para la solicitud original
                decisiones = await consultar_aprobaciones_por_solicitud(
                    sesion, identificador
                )

                # este flujo espera una única decisión original de aprobación
                if len(decisiones) != 1 or decisiones[0].decision != "APROBADA":
                    raise HTTPException(
                        status_code=409,
                        detail="Revisa la decisión de aprobación original.",
                    )

                # una solicitud aprobada ya debió consumir sus reservas
                # si alguna sigue activa, detenemos el ajuste para revisar la inconsistencia
                if any(
                    r.estado == "ACTIVA"
                    for r in await consultar_reservas(sesion, identificador)
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="La solicitud aprobada conserva reservas activas inconsistentes.",
                    )

            # bloqueamos los saldos y los organizamos por ID para encontrarlos fácilmente
            saldos = {
                s.id_saldo: s
                for s in await bloquear_saldos(sesion, documento.id_empleado)
            }

            # obtenemos una copia del documento y los saldos antes de modificarlos
            antes = await fotografia(sesion, documento, horas)

            # creamos el registro del ajuste inicialmente como una anulación
            # si hay reemplazo, más adelante se completa como una corrección
            ajuste = Aprobacion(
                id_empleado=documento.id_empleado,
                id_aprobador=datos.id_responsable,
                tipo_intervencion="REVERSO",
                decision="ANULADA",
                observacion=datos.motivo,
                fecha=datetime.now(timezone.utc).replace(tzinfo=None),

                # relacionamos el ajuste con una solicitud o con un permiso
                id_solicitud=None if horas else identificador,
                id_permiso=identificador if horas else None,

                # guardamos la situación inicial y dejamos pendiente la final
                antes=antes,
                despues={},
            )

            sesion.add(ajuste)

            # obtenemos el ID del ajuste para relacionarlo con los reintegros
            await sesion.flush()

            # consultamos los descuentos y las cantidades que todavía pueden devolverse
            # para vacaciones se filtra por la solicitud original
            # para horas se consideran los descuentos por horas del empleado
            descuentos = await repo.consultar_descuentos_reintegrables(
                sesion, documento.id_empleado, None if horas else identificador
            )

            if horas:
                # obtenemos los minutos aprobados y los días netos ya descontados
                aprobados, _, dias, _, _ = await consultar_acumulacion(
                    sesion, documento.id_empleado
                )

                # restamos los minutos del permiso que se está anulando
                # // 480 calcula cuántos días completos quedarían, porque 8 horas son 480 minutos
                # la diferencia indica cuántos días debemos devolver
                cantidad = dias - (aprobados - documento.total_minutos) // 480

            else:
                # en vacaciones devolvemos los días de la solicitud original
                cantidad = documento.dias_solicitados

                # verificamos que existan descuentos por la cantidad completa
                # también comprobamos que ninguno tenga devoluciones anteriores
                if (
                    cantidad is None
                    or cantidad <= 0
                    or not descuentos
                    or any(
                        disponible != d.dias_descontados
                        for d, disponible in descuentos
                    )
                    or sum(
                        (d.dias_descontados for d, _ in descuentos),
                        Decimal("0.00"),
                    )
                    != cantidad
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="Los descuentos no coinciden con el documento original.",
                    )

            # devolvemos los días calculados y registramos los movimientos de reintegro
            await reintegrar(
                sesion, ajuste, saldos, descuentos, cantidad, horas
            )

            # conservamos el documento original con estado de anulación
            documento.estado = "ANULADO" if horas else "ANULADA"

            # enviamos el cambio para que las siguientes consultas consideren la anulación
            await sesion.flush()

            if horas:
                # recalculamos las reservas con la nueva acumulación del empleado
                await recalcular_reserva_comun(sesion, documento)

            # en una anulación simple no se crea otro documento
            nuevo = None

            if corregir:
                # creamos el reemplazo utilizando los datos corregidos
                nuevo = (
                    await reemplazar_permiso(sesion, documento, datos)
                    if horas
                    else await reemplazar_solicitud(sesion, documento, datos)
                )

                # completamos el registro para indicar que fue una corrección
                ajuste.tipo_intervencion = "CORRECCION"
                ajuste.decision = "CORREGIDA"

                # guardamos el ID del reemplazo para relacionarlo con el original
                if horas:
                    ajuste.id_permiso_nuevo = nuevo.id_permiso
                else:
                    ajuste.id_solicitud_nueva = nuevo.id_solicitud

            # obtenemos el estado del documento original y los saldos después del ajuste
            despues = await fotografia(sesion, documento, horas)

            if nuevo is not None:
                # añadimos los datos del reemplazo a la información final del ajuste
                esquema = PermisoRespuesta if horas else SolicitudRespuesta
                despues["reemplazo"] = esquema.model_validate(nuevo).model_dump(
                    mode="json"
                )

            # guardamos la situación final para poder consultar qué cambió
            ajuste.despues = despues

            await sesion.flush()

            # preparamos la respuesta con el ajuste y sus reintegros
            respuesta = await respuesta_ajuste(sesion, ajuste)

        # al salir correctamente de sesion.begin se confirma la transacción

    except IntegrityError:
        # convertimos un conflicto de integridad de la base en una respuesta HTTP 409
        # la transacción ya habrá revertido los cambios
        raise HTTPException(
            status_code=409,
            detail="El ajuste entra en conflicto con el historial o las referencias. No se guardó ningún cambio.",
        ) from None

    return respuesta