from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.solicitudes.v2.repository import FUENTES_DOCUMENTALES
from .schema import Feriado


async def listar(sesion: AsyncSession):
    return (await sesion.execute(text("""
        SELECT fecha, descripcion, obligatorio FROM vacaciones_v3.feriados ORDER BY fecha
    """))).mappings().all()


async def obtener(sesion: AsyncSession, fecha: date):
    return (await sesion.execute(text("""
        SELECT fecha, descripcion, obligatorio FROM vacaciones_v3.feriados WHERE fecha=:fecha
    """), {"fecha": fecha})).mappings().one_or_none()


async def mantener(sesion: AsyncSession, actor: int, datos: Feriado, fecha_actual: date | None):
    try:
        async with sesion.begin():
            autorizado = await sesion.scalar(text("""
                SELECT EXISTS (SELECT FROM vacaciones_v3.responsables WHERE empleado=:actor AND rol='TH')
            """), {"actor": actor})
            if not autorizado:
                raise HTTPException(403, "Se requiere un responsable designado de Talento Humano.")
            if fecha_actual is None:
                sql = """INSERT INTO vacaciones_v3.feriados(fecha, descripcion, obligatorio)
                         VALUES (:fecha, :descripcion, :obligatorio)"""
            else:
                sql = """UPDATE vacaciones_v3.feriados SET fecha=:fecha, descripcion=:descripcion,
                         obligatorio=:obligatorio WHERE fecha=:fecha_actual"""
            fila = (await sesion.execute(text(sql + " RETURNING fecha, descripcion, obligatorio"),
                        {**datos.model_dump(), "fecha_actual": fecha_actual})).mappings().one_or_none()
            if fila is None:
                raise HTTPException(404, "Feriado no registrado.")
            return fila
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) == "23505":
            raise HTTPException(409, "Ya existe un feriado con esa fecha.") from error
        raise


async def calcular(sesion: AsyncSession, inicio: date, fin: date):
    return (await sesion.execute(text("""
        SELECT * FROM vacaciones_v3.calendario_goce(:inicio,:fin)
    """), {"inicio": inicio, "fin": fin})).mappings().one()


async def prever(sesion: AsyncSession, empleado: int, inicio: date, fin: date,
                 permite: bool, cupo: Decimal | None):
    # Una instantánea para calendario, saldo y reparto. Generar las fechas
    # únicamente para rangos que podrían formar una solicitud válida.
    consulta = text(f"""
        WITH calendario AS (
            SELECT * FROM vacaciones_v3.calendario_goce(:inicio,:fin)
        ), saldo AS (
            SELECT r.*, CASE WHEN CAST(:cupo AS numeric) IS NULL THEN r.total_anticipable ELSE
                (SELECT coalesce(sum(disponible),0) FROM vacaciones_v3.fuentes(
                    :empleado,statement_timestamp(),:cupo) WHERE prioridad=4) END AS cupo_disponible
            FROM vacaciones_v3.resumen_saldo(:empleado,statement_timestamp()) r
        ), normal AS (
            SELECT c.*, s.proporcional_base_periodo_actual, s.cupo_disponible,
                   least(c.dias_computados,s.total_disponible) AS dias_normales
            FROM calendario c CROSS JOIN saldo s
        ), cobertura AS (
            SELECT n.*, CASE WHEN :permite THEN least(dias_computados-dias_normales,cupo_disponible)
                             ELSE 0 END AS dias_anticipados FROM normal n
        ), fuentes_ordenadas AS (
            SELECT f.*, coalesce(sum(disponible) OVER (
                PARTITION BY (prioridad=4) ORDER BY prioridad,fecha_origen,saldo,credito
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS previos
            FROM ({FUENTES_DOCUMENTALES.format(instante="statement_timestamp()")}) f
            WHERE disponible>0
        )
        SELECT c.*, dias_computados-dias_normales-dias_anticipados AS dias_sin_cobertura, t.*,
               (SELECT jsonb_agg(jsonb_build_object(
                    'id_saldo',saldo,'id_credito',credito,'dias',tomados::text,
                    'utilizados',utilizados::text,'disponibles',(disponible-tomados)::text)
                    ORDER BY prioridad,fecha_origen,saldo,credito)
                FROM fuentes_ordenadas
                CROSS JOIN LATERAL (SELECT least(disponible,t.dias-previos) AS tomados) a
                WHERE (prioridad=4)=(t.tipo='ANTICIPADAS') AND tomados>0) AS fuentes_previstas
        FROM cobertura c LEFT JOIN LATERAL vacaciones_v3.tramos_goce(
            :inicio,:fin, CASE WHEN dias_computados BETWEEN 1 AND 15
                AND dias_computados=dias_normales+dias_anticipados THEN ARRAY(
                    SELECT CAST(:inicio AS date)+i FROM generate_series(0,CAST(:fin AS date)-CAST(:inicio AS date)) g(i)
                    WHERE NOT (CAST(:inicio AS date)+i=ANY(c.feriados_excluidos)) ORDER BY i
                ) END, dias_normales) t ON true ORDER BY t.tipo
    """)
    return (await sesion.execute(consulta, {"empleado": empleado, "inicio": inicio, "fin": fin,
                                           "permite": permite, "cupo": cupo})).mappings().all()
