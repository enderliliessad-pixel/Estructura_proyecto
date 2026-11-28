from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def solicitudes(sesion: AsyncSession, empleado: int, limite: int, desplazamiento: int):
    consulta = text("""
        SELECT s.id AS id_solicitud, s.id_empleado, s.inicio AS fecha_inicio, s.fin AS fecha_fin,
               s.motivo, s.presentada_en, s.dias_computados,
               ARRAY(SELECT jsonb_build_object('id_documento', d.id, 'tipo', d.tipo,
                          'decision_documental', d.decision_documental, 'efecto', d.efecto)
                     FROM vacaciones_v3.estado_documentos d WHERE d.solicitud=s.id
                     ORDER BY d.id) AS documentos
        FROM vacaciones_v3.solicitudes s WHERE s.id_empleado=:empleado AND s.tipo='VACACIONES'
        ORDER BY s.presentada_en DESC, s.id DESC LIMIT :limite OFFSET :desplazamiento
    """)
    return (await sesion.execute(consulta, {"empleado": empleado, "limite": limite,
                                            "desplazamiento": desplazamiento})).mappings().all()


async def permisos(sesion: AsyncSession, empleado: int, limite: int, desplazamiento: int):
    consulta = text("""
        SELECT p.solicitud AS id_permiso, p.id_empleado, d.id AS id_documento, s.motivo,
               p.desde, p.hasta, p.minutos, p.modalidad, p.variante_documental,
               d.decision_documental, d.efecto
        FROM vacaciones_v3.permisos p
        JOIN vacaciones_v3.solicitudes s ON s.id=p.solicitud
        JOIN vacaciones_v3.estado_documentos d ON d.solicitud=s.id AND d.tipo='PERMISO'
        WHERE p.id_empleado=:empleado
        ORDER BY s.presentada_en DESC, p.solicitud DESC LIMIT :limite OFFSET :desplazamiento
    """)
    return (await sesion.execute(consulta, {"empleado": empleado, "limite": limite,
                                            "desplazamiento": desplazamiento})).mappings().all()


async def resumen_horas(sesion: AsyncSession, empleado: int):
    # La unidad de la suma es la contribución del permiso al lote, independiente
    # de cuántos períodos o créditos hayan financiado el descuento.
    consulta = text("""
        WITH totales AS (
            SELECT coalesce(sum(m.minutos) FILTER (WHERE r.conversion IS NULL),0) AS convertidos,
                   coalesce(sum(m.minutos) FILTER (WHERE r.conversion IS NOT NULL),0) AS reintegrados
            FROM vacaciones_v3.minutos_convertidos m
            LEFT JOIN vacaciones_v3.reversiones_horas r ON r.conversion=m.conversion
            WHERE m.id_empleado=:empleado
        ), pendientes AS (
            SELECT coalesce(sum(pendientes),0) AS minutos FROM vacaciones_v3.minutos_pendientes
            WHERE id_empleado=:empleado
        )
        SELECT minutos+convertidos AS minutos_imputables, minutos AS minutos_pendientes,
               convertidos AS minutos_convertidos, reintegrados AS minutos_reintegrados
        FROM pendientes CROSS JOIN totales
    """)
    return {"id_empleado": empleado, **(await sesion.execute(consulta, {"empleado": empleado})).mappings().one()}


async def historial(sesion: AsyncSession, empleado: int, limite: int, desplazamiento: int):
    # Un reintegro se identifica por su reserva. Un lote puede reunir varios
    # permisos y varias fuentes: informar los documentos sin multiplicar el cargo.
    consulta = text("""
        WITH documentos AS (
            SELECT id, solicitud, tipo FROM vacaciones_v3.documentos_solicitud WHERE id_empleado=:empleado
        ), movimientos AS (
            SELECT 'VERSION_CORREGIDA' AS tipo, v.id AS id_movimiento, v.creado_en AS fecha,
                   v.creado_por AS actor, NULL::text AS motivo, ARRAY[d.id] AS documentos,
                   NULL::bigint AS id_saldo, NULL::bigint AS id_credito, NULL::numeric AS dias_reintegrados,
                   NULL::bigint AS id_conversion, NULL::bigint AS id_cancelacion, NULL::bigint AS id_cierre_corrector
            FROM vacaciones_v3.versiones v JOIN documentos d ON d.id=v.documento WHERE v.numero>1
            UNION ALL
            SELECT 'CIERRE_CORREGIDO', c.id, c.fecha, c.actor, c.motivo, ARRAY[d.id],
                   NULL,NULL,NULL,NULL,NULL,c.id
            FROM vacaciones_v3.cierres_permiso c JOIN documentos d ON d.solicitud=c.permiso AND d.tipo='PERMISO'
            WHERE c.anterior IS NOT NULL
            UNION ALL
            SELECT 'CANCELACION_FECHA', c.id, c.fecha, c.registra_th, c.motivo, ARRAY[d.id],
                   NULL,NULL,NULL,NULL,c.id,NULL
            FROM vacaciones_v3.cancelaciones_parciales c JOIN documentos d ON d.id=c.documento
            UNION ALL
            SELECT 'REINTEGRO', r.id, i.fecha, coalesce(c.registra_th,h.actor), coalesce(c.motivo,h.motivo),
                   CASE WHEN r.documento IS NOT NULL THEN ARRAY[r.documento] ELSE ARRAY(
                         SELECT d.id FROM vacaciones_v3.minutos_convertidos m
                         JOIN documentos d ON d.solicitud=m.permiso AND d.tipo='PERMISO'
                         WHERE m.conversion=r.conversion ORDER BY d.id) END,
                   r.saldo,r.credito,r.dias,r.conversion,i.cancelacion,h.cierre_corrector
            FROM vacaciones_v3.reintegros i JOIN vacaciones_v3.reservas_por_periodo r ON r.id=i.reserva
            LEFT JOIN vacaciones_v3.cancelaciones_parciales c ON c.id=i.cancelacion
            LEFT JOIN vacaciones_v3.reversiones_horas h ON h.conversion=i.reversion
            WHERE r.id_empleado=:empleado
        )
        SELECT * FROM movimientos ORDER BY fecha DESC, tipo, id_movimiento DESC
        LIMIT :limite OFFSET :desplazamiento
    """)
    return (await sesion.execute(consulta, {"empleado": empleado, "limite": limite,
                                            "desplazamiento": desplazamiento})).mappings().all()
