from datetime import date
from decimal import Decimal
from typing import Self

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.modules.vacaciones.documentos.router import Actor, Identificador, Lector, Sesion
from app.modules.vacaciones.documentos.schema import Huella
from app.modules.vacaciones.solicitudes.v2.archivos import LectorPDF, verificar_pdf
from app.modules.vacaciones.solicitudes.v2.repository import es_th, registrar_archivo

router = APIRouter(tags=["Períodos y apertura de saldos"])


class PeriodoCertificado(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inicio: date
    dias_asignados: Decimal = Field(ge=0, le=30)
    utilizados_apertura: Decimal = Field(ge=0, le=30)

    @model_validator(mode="after")
    def validar_consumo(self) -> Self:
        if self.utilizados_apertura > self.dias_asignados:
            raise ValueError("Los días utilizados superan la asignación certificada.")
        return self


class Apertura(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fecha_corte: date
    sha256_respaldo: Huella
    periodos: list[PeriodoCertificado] = Field(min_length=1)

    @model_validator(mode="after")
    def periodos_distintos(self) -> Self:
        if len({p.inicio for p in self.periodos}) != len(self.periodos):
            raise ValueError("Hay períodos repetidos en la certificación.")
        return self


class Provision(BaseModel):
    id_empleado: int
    fecha_ingreso: date
    fecha_provision: date
    id_archivo_apertura: int | None
    periodos_creados: list[int]
    periodos_conservados: list[int]


async def serie_anual(sesion: AsyncSession, empleado: int, ingreso: date, hoy: date):
    # Anclar cada aniversario al ingreso también al pasar de un 29/02 a un año no bisiesto.
    consulta = text("""
        WITH calendario AS (
            SELECT (CAST(:ingreso AS date) + make_interval(years=>n))::date AS inicio,
                   (CAST(:ingreso AS date) + make_interval(years=>n+1))::date AS acreditacion
            FROM generate_series(0,:anios) AS g(n)
        )
        SELECT c.*, s.id_saldo,s.dias_asignados,s.utilizados_apertura,s.respaldo_apertura,s.corte_apertura
        FROM calendario c LEFT JOIN vacaciones_v3.saldos s
              ON s.id_empleado=:empleado AND s.inicio=c.inicio
        WHERE c.inicio<=:hoy ORDER BY c.inicio
    """)
    return (await sesion.execute(consulta, {"empleado": empleado, "ingreso": ingreso,
              "anios": hoy.year-ingreso.year, "hoy": hoy})).mappings().all()


async def provisionar(sesion: AsyncSession, empleado: int, actor: int,
                      apertura: Apertura | None = None, lector: LectorPDF | None = None) -> Provision:
    parametros = {"empleado": empleado}
    try:
        async with sesion.begin():
            if not await es_th(sesion, empleado, actor):
                raise HTTPException(403, "Se requiere el responsable de TH asignado al trabajador.")
            pdf = None
            if apertura is not None:
                pdf = await run_in_threadpool(verificar_pdf, lector, empleado, apertura.sha256_respaldo)
            # Serializa las dos operaciones incluso cuando todavía no existe ningún saldo.
            await sesion.execute(text("""
                SELECT pg_advisory_xact_lock(hashtextextended('vacaciones_v3.saldos:' || CAST(:empleado AS text),0))
            """), {"empleado": str(empleado)})
            fila = (await sesion.execute(text("""
                SELECT fecha_ingreso,(statement_timestamp() AT TIME ZONE 'America/Guayaquil')::date AS hoy
                FROM core.empleados WHERE id_empleado=:empleado
            """), parametros)).mappings().one_or_none()
            if fila is None:
                raise HTTPException(404, "Trabajador inexistente.")
            ingreso, hoy = fila["fecha_ingreso"], fila["hoy"]
            if ingreso is None or ingreso > hoy:
                raise HTTPException(409, "Se requiere una fecha de ingreso vigente.")
            serie = await serie_anual(sesion, empleado, ingreso, hoy)
            apertura_existente = [p["corte_apertura"] for p in serie if p["corte_apertura"]]
            certificados = {}
            archivo = None
            if apertura:
                if not ingreso <= apertura.fecha_corte <= hoy:
                    raise HTTPException(422, "El corte debe estar entre el ingreso y hoy en Quito.")
                certificados = {p.inicio: p for p in apertura.periodos}
                esperados = {p["inicio"] for p in serie if p["inicio"] <= apertura.fecha_corte}
                if certificados.keys() != esperados:
                    raise HTTPException(422, "Certifica cada período desde el ingreso hasta el que contiene el corte.")
                archivo = await registrar_archivo(sesion, pdf)
            elif len(serie) > 1 and not any(p["id_saldo"] for p in serie):
                raise HTTPException(409, "Se requiere la apertura certificada antes de generar períodos históricos.")

            creados, conservados = [], []
            for p in serie:
                certificado = certificados.get(p["inicio"])
                if p["id_saldo"] is not None:
                    if certificado and (p["respaldo_apertura"], p["corte_apertura"], p["dias_asignados"],
                                        p["utilizados_apertura"]) != (archivo, apertura.fecha_corte,
                                            certificado.dias_asignados, certificado.utilizados_apertura):
                        raise HTTPException(409, "La certificación difiere del período registrado. Revisa su historial.")
                    conservados.append(p["id_saldo"])
                    continue
                if not certificado and apertura_existente and p["inicio"] <= max(apertura_existente):
                    raise HTTPException(409, "El período faltante pertenece a la apertura. Se requiere su respaldo.")
                valores = {**parametros, "inicio": p["inicio"], "acreditacion": p["acreditacion"],
                           "asignados": certificado.dias_asignados if certificado else None,
                           "utilizados": certificado.utilizados_apertura if certificado else 0,
                           "corte": apertura.fecha_corte if certificado else None,
                           "archivo": archivo if certificado else None}
                nuevo = await sesion.scalar(text("""
                    INSERT INTO vacaciones_v3.saldos(id_empleado,inicio,acreditacion,dias_asignados,
                           utilizados_apertura,corte_apertura,respaldo_apertura)
                    VALUES (:empleado,:inicio,:acreditacion,:asignados,:utilizados,:corte,:archivo)
                    RETURNING id_saldo
                """), valores)
                creados.append(nuevo)
            await sesion.execute(text("SELECT vacaciones_v3.verificar_serie(:empleado,:hoy)"),
                                 {**parametros, "hoy": hoy})
            return Provision(id_empleado=empleado, fecha_ingreso=ingreso, fecha_provision=hoy,
                             id_archivo_apertura=archivo, periodos_creados=creados, periodos_conservados=conservados)
    except DBAPIError as error:
        codigo = getattr(error.orig, "sqlstate", None)
        if codigo == "P0002":
            raise HTTPException(409, "Revisa la fecha de ingreso y la vigencia de los parámetros para cada período.") from error
        if codigo in {"P0001", "23505", "23514", "23503", "40001", "40P01"}:
            raise HTTPException(409, "No se pudo confirmar la serie anual. Revisa los períodos y el respaldo.") from error
        raise


@router.post("/saldos/{id_empleado}/periodos", summary="Provisionar los períodos hasta hoy como TH")
async def generar_periodos(id_empleado: Identificador, actor: Actor, sesion: Sesion) -> Provision:
    return await provisionar(sesion, id_empleado, actor)


@router.post("/historicos/{id_empleado}/apertura", summary="Registrar la apertura certificada por período")
async def abrir_saldos(id_empleado: Identificador, datos: Apertura, actor: Actor, sesion: Sesion,
                      lector: Lector) -> Provision:
    return await provisionar(sesion, id_empleado, actor, datos, lector)
