from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.modules.vacaciones.documentos.router import Actor, Identificador, Sesion
from app.modules.vacaciones.solicitudes.v2.repository import es_th

router = APIRouter(prefix="/historicos", tags=["Períodos y apertura de saldos"])


class PeriodoApertura(BaseModel):
    id_saldo: int
    inicio: date
    acreditacion: date
    dias_asignados: Decimal
    utilizados_apertura: Decimal
    corte_apertura: date
    respaldo_apertura: int
    sha256: str


class Comprobante(BaseModel):
    id_empleado: int
    periodos: list[PeriodoApertura]


class MovimientoPeriodo(BaseModel):
    id_reserva: int
    documento: int | None
    conversion: int | None
    dias: Decimal
    estado: str


class PeriodoConciliado(BaseModel):
    id_saldo: int
    inicio: date
    dias_asignados: Decimal
    utilizados_apertura: Decimal
    dias_cargados: Decimal
    dias_reintegrados: Decimal
    dias_reservados: Decimal
    libres_reconstruidos: Decimal
    libres_en_balance: Decimal
    coincide: bool
    movimientos: list[MovimientoPeriodo]


class Conciliacion(BaseModel):
    id_empleado: int
    fecha_consulta: date
    coincide: bool
    periodos: list[PeriodoConciliado]


async def leer_certificado(empleado: int, actor: int, sesion: Sesion):
    if not await es_th(sesion, empleado, actor):
        raise HTTPException(403, "Se requiere el responsable de TH asignado al trabajador.")
    filas = (await sesion.execute(text("""
        SELECT s.id_saldo,s.inicio,s.acreditacion,s.dias_asignados,s.utilizados_apertura,
               s.corte_apertura,s.respaldo_apertura,encode(a.sha256,'hex') AS sha256
        FROM vacaciones_v3.saldos s JOIN vacaciones_v3.archivos a ON a.id=s.respaldo_apertura
        WHERE s.id_empleado=:empleado ORDER BY s.inicio
    """), {"empleado": empleado})).mappings().all()
    if not filas:
        raise HTTPException(404, "El trabajador carece de apertura certificada.")
    return filas


@router.get("/{id_empleado}/apertura", summary="Consultar el comprobante certificado por período")
async def apertura(id_empleado: Identificador, actor: Actor, sesion: Sesion) -> Comprobante:
    filas = await leer_certificado(id_empleado, actor, sesion)
    return Comprobante(id_empleado=id_empleado, periodos=filas)


@router.get("/{id_empleado}/conciliacion", summary="Conciliar los períodos con la apertura y sus movimientos")
async def conciliar(id_empleado: Identificador, actor: Actor, sesion: Sesion,
                    fecha_consulta: date | None = None) -> Conciliacion:
    # Todos los SELECT ven las mismas versiones, incluso si TH confirma otro trámite.
    await sesion.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    certificados = await leer_certificado(id_empleado, actor, sesion)
    zona = ZoneInfo("America/Guayaquil")
    ahora = datetime.now(zona)
    dia = fecha_consulta or ahora.date()
    if dia > ahora.date():
        raise HTTPException(422, "La fecha de consulta no puede ser futura.")
    if dia < min(p["corte_apertura"] for p in certificados):
        raise HTTPException(409, "La apertura no cubre esa fecha.")
    parametros = {"empleado": id_empleado, "dia": dia,
                  "instante": ahora if dia == ahora.date() else datetime.combine(dia, time.max, zona)}
    try:
        await sesion.execute(text("SELECT vacaciones_v3.verificar_serie(:empleado,:dia)"), parametros)
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "P0001":
            raise HTTPException(409, "La serie de períodos no cubre esa fecha.") from error
        raise
    filas = (await sesion.execute(text("""
        WITH movimientos AS (
            SELECT r.saldo, r.id AS id_reserva,r.documento,r.conversion,r.dias,
                   CASE WHEN i.reserva IS NOT NULL THEN 'REINTEGRADO'
                        WHEN r.conversion IS NOT NULL OR e.efecto='APLICADO' THEN 'CARGADO'
                        WHEN e.efecto='LIBERADO' THEN 'LIBERADO' ELSE 'RESERVADO' END AS estado
            FROM vacaciones_v3.reservas_por_periodo r
            LEFT JOIN vacaciones_v3.efectos_documento e ON e.documento=r.documento AND e.fecha<=:instante
            LEFT JOIN vacaciones_v3.reintegros i ON i.reserva=r.id AND i.fecha<=:instante
            WHERE r.id_empleado=:empleado AND r.saldo IS NOT NULL AND r.fecha<=:instante
        )
        SELECT s.id_saldo,s.inicio,s.dias_asignados,s.utilizados_apertura,
               b.dias_libres AS libres_en_balance,b.dias_utilizados,b.dias_reservados AS reservas_balance,
               m.id_reserva,m.documento,m.conversion,m.dias,m.estado
        FROM vacaciones_v3.saldos s
        JOIN vacaciones_v3.balance(:instante) b ON b.id_saldo=s.id_saldo
        LEFT JOIN movimientos m ON m.saldo=s.id_saldo
        WHERE s.id_empleado=:empleado ORDER BY s.inicio,m.id_reserva
    """), parametros)).mappings()
    from itertools import groupby
    from operator import itemgetter

    periodos = []
    for _, grupo in groupby(filas, key=itemgetter("id_saldo")):
        registros = list(grupo)
        p = registros[0]
        movimientos = [MovimientoPeriodo.model_validate(r) for r in registros if r["id_reserva"] is not None]
        cargos = sum(m.dias for m in movimientos if m.estado in ("CARGADO","REINTEGRADO"))
        reintegros = sum(m.dias for m in movimientos if m.estado == "REINTEGRADO")
        reservas = sum(m.dias for m in movimientos if m.estado == "RESERVADO")
        utilizados = p["utilizados_apertura"] + cargos - reintegros
        libres = p["dias_asignados"] - utilizados - reservas
        periodos.append(PeriodoConciliado(**p,dias_cargados=cargos,dias_reintegrados=reintegros,
            dias_reservados=reservas,libres_reconstruidos=libres,movimientos=movimientos,
            coincide=(libres == p["libres_en_balance"] and utilizados == p["dias_utilizados"]
                      and reservas == p["reservas_balance"])))
    return Conciliacion(id_empleado=id_empleado,fecha_consulta=dia,periodos=periodos,
                        coincide=all(p.coincide for p in periodos))
