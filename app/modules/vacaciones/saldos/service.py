from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.solicitudes.v2.repository import es_th
from .repository import consultar_balance_consolidado
from .schema import ResumenSaldoConsolidado, SaldoPeriodoConsolidado


async def obtener_resumen_consolidado(
    sesion: AsyncSession, id_empleado: int, fecha_consulta: date | None, actor: int
) -> ResumenSaldoConsolidado:
    zona = ZoneInfo("America/Guayaquil")
    ahora = datetime.now(zona)
    dia = fecha_consulta or ahora.date()
    if dia > ahora.date():
        raise HTTPException(422, "El resumen admite cortes hasta el día de hoy.")
    instante = ahora if dia == ahora.date() else datetime.combine(dia, time.max, zona)

    try:
        if actor != id_empleado and not await es_th(sesion, id_empleado, actor):
            raise HTTPException(403, "Solo el titular o su responsable de TH puede consultar este saldo.")
        filas = await consultar_balance_consolidado(sesion, id_empleado, instante)
    except DBAPIError as error:
        codigo = getattr(error.orig, "sqlstate", None)
        if codigo == "P0001":
            raise HTTPException(409, "Revisa la fecha de ingreso, los períodos y la apertura al corte solicitado.") from error
        if codigo in {"3F000", "42P01", "42883"}:
            raise HTTPException(503, "El esquema requerido para consultar el saldo consolidado está incompleto.") from error
        raise

    if not filas:
        raise HTTPException(404, "El empleado no existe.")

    acreditados = []
    pendientes = []
    for fila in filas:
        if fila["id_saldo"] is not None:
            periodo = SaldoPeriodoConsolidado.model_validate(fila)
            if periodo.acreditacion <= dia:
                acreditados.append(periodo)
            else:
                pendientes.append(periodo)

    return ResumenSaldoConsolidado(
        **filas[0], id_empleado=id_empleado, fecha_consulta=dia,
        periodos_acreditados=acreditados, periodos_no_acreditados=pendientes,
    )
