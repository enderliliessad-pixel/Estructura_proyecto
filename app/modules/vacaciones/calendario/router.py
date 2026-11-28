from datetime import date
from decimal import Decimal
from math import ceil, floor
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy.exc import DBAPIError

from app.modules.vacaciones.documentos.router import Actor, Identificador, Sesion
from app.modules.vacaciones.solicitudes.v2.repository import es_th, existe_empleado
from . import repository
from .schema import CalculoDias, Feriado, Prevision, TramoPrevisto

router = APIRouter(tags=["Calendario y previsión"])


def dias_calendario(inicio: date, fin: date) -> int:
    if inicio > fin:
        raise HTTPException(422, "La fecha final debe ser igual o posterior al inicio.")
    return (fin - inicio).days + 1


@router.get("/feriados", summary="Consultar el calendario institucional")
async def listar_feriados(actor: Actor, sesion: Sesion) -> list[Feriado]:
    return await repository.listar(sesion)


@router.get("/feriados/{fecha}", summary="Consultar un feriado por su fecha")
async def consultar_feriado(fecha: date, actor: Actor, sesion: Sesion) -> Feriado:
    fila = await repository.obtener(sesion, fecha)
    if fila is None:
        raise HTTPException(404, "Feriado no registrado.")
    return fila


@router.post("/feriados", status_code=201, summary="Registrar un feriado como TH")
async def crear_feriado(datos: Feriado, actor: Actor, sesion: Sesion) -> Feriado:
    return await repository.mantener(sesion, actor, datos, None)


@router.put("/feriados/{fecha}", summary="Actualizar un feriado como TH")
async def editar_feriado(fecha: date, datos: Feriado, actor: Actor, sesion: Sesion) -> Feriado:
    return await repository.mantener(sesion, actor, datos, fecha)


@router.get("/calculos/dias", summary="Calcular los días computables del rango")
async def calcular_dias(fecha_inicio: date, fecha_fin: date, actor: Actor, sesion: Sesion) -> CalculoDias:
    cantidad = dias_calendario(fecha_inicio, fecha_fin)
    fila = await repository.calcular(sesion, fecha_inicio, fecha_fin)
    return CalculoDias(fecha_inicio=fecha_inicio, fecha_fin=fecha_fin, dias_calendario=cantidad, **fila)


@router.get("/saldos/{id_empleado}/prevision", summary="Prever la cobertura y los formularios por tramo")
async def prevision(id_empleado: Identificador, fecha_inicio: date, fecha_fin: date, actor: Actor,
                    sesion: Sesion, permite_anticipo: bool = False,
                    cupo_redondeado_th: Annotated[Decimal | None, Query(ge=0, le=15)] = None) -> Prevision:
    cantidad = dias_calendario(fecha_inicio, fecha_fin)
    if (actor != id_empleado or cupo_redondeado_th is not None) and not await es_th(sesion, id_empleado, actor):
        raise HTTPException(403, "La consulta de terceros y el ajuste de cupo requieren al TH asignado.")
    if cupo_redondeado_th is not None and not permite_anticipo:
        raise HTTPException(422, "El ajuste de cupo requiere habilitar el anticipo.")
    if not await existe_empleado(sesion, id_empleado):
        raise HTTPException(404, "El empleado no existe.")
    try:
        filas = await repository.prever(sesion, id_empleado, fecha_inicio, fecha_fin,
                                       permite_anticipo, cupo_redondeado_th)
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "P0001":
            raise HTTPException(409, "Revisa los períodos de saldo y la apertura del trabajador.") from error
        raise
    cabecera = filas[0]
    if not 1 <= cabecera["dias_computados"] <= 15:
        raise HTTPException(422, "La solicitud admite entre 1 y 15 días computables.")
    proporcional = cabecera["proporcional_base_periodo_actual"]
    if cupo_redondeado_th is not None and not floor(proporcional) <= cupo_redondeado_th <= ceil(proporcional):
        raise HTTPException(422, "El ajuste debe respetar los límites del proporcional.")
    tramos = [
        TramoPrevisto(**{campo: fila[campo] for campo in TramoPrevisto.model_fields})
        for fila in filas if fila["tipo"] is not None
    ]
    return Prevision(id_empleado=id_empleado, fecha_inicio=fecha_inicio, fecha_fin=fecha_fin,
                     dias_calendario=cantidad, tramos=tramos, **cabecera)
