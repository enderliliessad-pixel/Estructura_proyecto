from datetime import date
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .archivos import PDFVerificado
from .schema import SolicitudCrear


# El instante procede de la sentencia de previsión o del alta confirmada por el trigger.
FUENTES_DOCUMENTALES = """
    SELECT f.*, b.acreditacion,b.dias_asignados, coalesce(b.dias_utilizados,m.usados,0) AS utilizados
    FROM vacaciones_v3.fuentes(:empleado,{instante},:cupo) f
    LEFT JOIN vacaciones_v3.balance({instante}) b ON b.id_saldo=f.saldo
    LEFT JOIN vacaciones_v3.movimiento_al_corte({instante}) m ON m.credito=f.credito
"""


async def es_th(sesion: AsyncSession, empleado: int, actor: int) -> bool:
    return await sesion.scalar(text("""
        SELECT EXISTS (SELECT FROM vacaciones_v3.responsables
                        WHERE solicitante=:empleado AND rol='TH' AND empleado=:actor)
    """), {"empleado": empleado, "actor": actor})


async def validar_cruce_ausencias(
    sesion: AsyncSession, empleado: int, tipo: Literal["PERMISO", "VACACIONES"], inicio: date, fin: date
) -> None:
    await sesion.execute(text("""
        SELECT vacaciones_v3.validar_cruce_ausencias(:empleado, :tipo, :inicio, :fin)
    """), {"empleado": empleado, "tipo": tipo, "inicio": inicio, "fin": fin})


async def insertar_peticion(sesion: AsyncSession, datos: SolicitudCrear, actor: int):
    parametros = datos.model_dump(exclude={"documentos", "formulario"})
    parametros["redondeado_por"] = actor if datos.cupo_redondeado_th is not None else None
    resultado = await sesion.execute(text("""
        INSERT INTO vacaciones_v3.solicitudes
            (id_empleado, tipo, inicio, fin, motivo, justificacion_plazo, permite_anticipo,
             cupo_redondeado_th, redondeado_por, sustituye)
        VALUES (:id_empleado, 'VACACIONES', :fecha_inicio, :fecha_fin, :motivo,
                :justificacion_plazo, :permite_anticipo, :cupo_redondeado_th, :redondeado_por, :sustituye)
        RETURNING id AS id_solicitud, id_empleado, presentada_en, dias_computados,
                  proporcional_calculado, cupo_redondeado_th
    """), parametros)
    return resultado.mappings().one()


async def consultar_tramos(sesion: AsyncSession, solicitud: int):
    return (await sesion.execute(text("""
        SELECT id AS id_documento, tipo::text AS tipo, inicio, fin, dias, fraccion_inicio, fraccion_fin
        FROM vacaciones_v3.documentos_solicitud WHERE solicitud=:solicitud ORDER BY id
    """), {"solicitud": solicitud})).mappings().all()


async def registrar_archivo(sesion: AsyncSession, pdf: PDFVerificado) -> int:
    parametros = {"clave": pdf.clave, "huella": pdf.huella}
    archivo = await sesion.scalar(text("""
        INSERT INTO vacaciones_v3.archivos (clave_objeto, sha256) VALUES (:clave, :huella)
        ON CONFLICT (clave_objeto) DO NOTHING RETURNING id
    """), parametros)
    if archivo is None:
        archivo = await sesion.scalar(text("""
            SELECT id FROM vacaciones_v3.archivos WHERE clave_objeto=:clave AND sha256=:huella
        """), parametros)
        if archivo is None:
            raise HTTPException(409, "La clave del archivo ya está registrada con otra huella.")
    return archivo


async def registrar_version(sesion: AsyncSession, documento: int, pdf: PDFVerificado, actor: int):
    archivo = await registrar_archivo(sesion, pdf)
    resultado = await sesion.execute(text("""
        INSERT INTO vacaciones_v3.versiones (documento, archivo_base, creado_por)
        VALUES (:documento, :archivo, :actor)
        RETURNING id AS id_version, numero AS numero_version, archivo_base AS id_archivo
    """), {"documento": documento, "archivo": archivo, "actor": actor})
    return resultado.mappings().one()


async def consultar_reservas(sesion: AsyncSession, documento: int, solicitud):
    consulta = text(f"""
        WITH reservas AS (
            SELECT saldo, credito, sum(dias) AS dias, min(id) AS primera
            FROM vacaciones_v3.reservas_por_periodo WHERE documento=:documento
            GROUP BY saldo, credito
        )
        SELECT r.saldo AS id_saldo, r.credito AS id_credito, r.dias,
               f.utilizados, f.disponible AS disponibles
        FROM reservas r JOIN ({FUENTES_DOCUMENTALES.format(instante=":instante")}) f
          ON f.saldo=r.saldo OR f.credito=r.credito
        ORDER BY r.primera
    """)
    return (await sesion.execute(consulta, {
        "documento": documento, "empleado": solicitud["id_empleado"],
        "instante": solicitud["presentada_en"], "cupo": solicitud["cupo_redondeado_th"],
    })).mappings().all()


# La resolución puede preceder al efecto cuando el anticipo espera al tramo normal.
# Una liberación por dependencia puede tener efecto sin resolución propia.
_ESTADO_TRAMO = """
    SELECT d.id AS id_documento, d.solicitud AS id_solicitud, d.id_empleado,
           d.tipo::text AS tipo, d.inicio, d.fin, d.dias, d.fraccion_inicio, d.fraccion_fin,
           r.resultado AS decision_documental, r.version AS id_version_resuelta,
           r.actor AS id_responsable_decision, r.motivo AS motivo_decision, r.fecha AS fecha_decision,
           coalesce(e.efecto,'PENDIENTE') AS efecto, e.causa,
           e.resolucion_origen AS id_documento_origen, e.fecha AS fecha_efecto
    FROM vacaciones_v3.documentos_solicitud d
    LEFT JOIN vacaciones_v3.resoluciones r ON r.documento=d.id
    LEFT JOIN vacaciones_v3.efectos_documento e ON e.documento=d.id
    WHERE d.tipo IN ('VACACIONES','ANTICIPADAS')
"""


async def consultar_resultado(sesion: AsyncSession, solicitud: int, actor: int):
    # Una sentencia comparte la instantánea de ambas decisiones y todos sus movimientos.
    consulta = text(f"""
        WITH estado AS ({_ESTADO_TRAMO} AND d.solicitud=:solicitud
            AND (d.id_empleado=:actor OR EXISTS (
                 SELECT FROM vacaciones_v3.responsables th
                 WHERE th.solicitante=d.id_empleado AND th.rol='TH' AND th.empleado=:actor)))
        SELECT estado.*, s.motivo, s.presentada_en, s.inicio AS fecha_inicio, s.fin AS fecha_fin,
               s.justificacion_plazo, s.permite_anticipo, s.sustituye, s.dias_computados, s.proporcional_calculado,
               s.cupo_redondeado_th, s.redondeado_por, m.*
        FROM estado
        JOIN vacaciones_v3.solicitudes s ON s.id=estado.id_solicitud
        LEFT JOIN LATERAL (
            SELECT rp.saldo AS id_saldo, rp.credito AS id_credito, min(rp.id) AS primera_reserva,
                   coalesce(sum(rp.dias) FILTER (WHERE estado.efecto='PENDIENTE'),0) AS dias_reservados,
                   coalesce(sum(rp.dias) FILTER (WHERE estado.efecto='APLICADO' AND i.reserva IS NULL),0) AS dias_consumidos,
                   coalesce(sum(rp.dias) FILTER (WHERE estado.efecto='LIBERADO'),0) AS dias_liberados,
                   coalesce(sum(rp.dias) FILTER (WHERE i.reserva IS NOT NULL),0) AS dias_reintegrados
            FROM vacaciones_v3.reservas_por_periodo rp
            LEFT JOIN vacaciones_v3.reintegros i ON i.reserva=rp.id
            WHERE rp.documento=estado.id_documento
            GROUP BY rp.saldo,rp.credito
        ) m ON true
        ORDER BY estado.id_documento,m.primera_reserva
    """)
    return (await sesion.execute(consulta, {"solicitud": solicitud, "actor": actor})).mappings().all()


async def consultar_avisos(sesion: AsyncSession, actor: int, limite: int, desplazamiento: int):
    consulta = text(_ESTADO_TRAMO + """
        AND d.id_empleado=:actor AND e.documento IS NOT NULL
        ORDER BY e.fecha DESC,d.id DESC LIMIT :limite OFFSET :desplazamiento
    """)
    return (await sesion.execute(consulta, {
        "actor": actor, "limite": limite, "desplazamiento": desplazamiento
    })).mappings().all()


async def existe_empleado(sesion: AsyncSession, id_empleado: int) -> bool:
    # la consulta esta en texto para indicar que solo traiga una existensi
    consulta = text(
        "SELECT EXISTS (SELECT 1 FROM core.empleados WHERE id_empleado = :id_empleado)"
    )
    # devolvera un booleano del texto con la solicitud.
    return bool(await sesion.scalar(consulta, {"id_empleado": id_empleado}))
