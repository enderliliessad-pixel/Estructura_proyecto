from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .schema import Documento, IntervencionCrear


async def consultar_documento(sesion: AsyncSession, documento: int, actor: int) -> Documento | None:
    # Una instantánea incluye la ruta asignada y la cadena completa de cada versión.
    resultado = await sesion.execute(text("""
        SELECT d.id AS id_documento, d.solicitud AS id_solicitud, s.justificacion_plazo, d.id_empleado, d.tipo,
               CASE WHEN d.tipo='PERMISO' THEN p.variante_documental ELSE d.tipo::text END AS variante_documental,
               d.inicio, d.fin, d.dias, d.fraccion_inicio, d.fraccion_fin,
               e.decision_documental, e.efecto, e.causa,
               (SELECT jsonb_agg(to_jsonb(p) - 'documento' ORDER BY p.orden)
                  FROM vacaciones_v3.pasos_documento p WHERE p.documento=d.id) AS pasos,
               (SELECT jsonb_agg(to_jsonb(historial) ORDER BY historial.numero)
                  FROM (
                    SELECT v.id, v.numero, v.archivo_base, encode(a.sha256,'hex') AS sha256_base,
                           v.creado_por, v.creado_en, COALESCE((
                              SELECT jsonb_agg((to_jsonb(i) - 'documento' - 'version') ||
                                         jsonb_build_object('sha256_entrada', encode(ent.sha256,'hex'),
                                                            'sha256_salida', encode(sal.sha256,'hex'))
                                         ORDER BY i.orden)
                              FROM vacaciones_v3.intervenciones i
                              JOIN vacaciones_v3.archivos ent ON ent.id=i.entrada
                              JOIN vacaciones_v3.archivos sal ON sal.id=i.salida
                              WHERE i.version=v.id
                           ), '[]'::jsonb) AS intervenciones
                      FROM vacaciones_v3.versiones v
                      JOIN vacaciones_v3.archivos a ON a.id=v.archivo_base
                     WHERE v.documento=d.id
                  ) historial) AS versiones
          FROM vacaciones_v3.documentos_solicitud d
          JOIN vacaciones_v3.solicitudes s ON s.id=d.solicitud
          LEFT JOIN vacaciones_v3.permisos p ON p.solicitud=d.solicitud
          JOIN vacaciones_v3.estado_documentos e ON e.id=d.id
         WHERE d.id=:documento AND (d.id_empleado=:actor
               OR EXISTS (SELECT FROM vacaciones_v3.pasos_documento p WHERE p.documento=d.id AND p.actor=:actor)
               OR EXISTS (SELECT FROM vacaciones_v3.responsables r
                           WHERE r.solicitante=d.id_empleado AND r.rol='TH' AND r.empleado=:actor))
    """), {"documento": documento, "actor": actor})
    fila = resultado.mappings().one_or_none()
    return Documento.model_validate(fila) if fila else None


async def clave_archivo(sesion: AsyncSession, archivo: int) -> str:
    return (await sesion.execute(text("""
        SELECT clave_objeto FROM vacaciones_v3.archivos WHERE id=:archivo
    """), {"archivo": archivo})).scalar_one()


async def insertar_intervencion(sesion: AsyncSession, documento: int, version: int, actor: int,
                               datos: IntervencionCrear, entrada: int, salida: int, constancia: str | None):
    await sesion.execute(text("""
        INSERT INTO vacaciones_v3.intervenciones
            (documento,version,orden,actor,registrado_por,decision,medio,entrada,salida,
             constancia,observacion,entrega_verificada)
        VALUES (:documento,:version,:orden,:actor,:actor,:decision,:medio,:entrada,:salida,
                :constancia,:observacion,:entrega_verificada)
    """), {"documento": documento, "version": version, "actor": actor, "orden": datos.orden,
           "decision": datos.decision, "medio": datos.medio, "entrada": entrada, "salida": salida,
           "constancia": constancia, "observacion": datos.observacion, "entrega_verificada": datos.entrega_verificada})


async def pdf_resuelto(sesion, documento):
    return (await sesion.execute(text("""
        SELECT a.id,a.clave_objeto,encode(a.sha256,'hex') AS sha256
        FROM vacaciones_v3.resoluciones r JOIN vacaciones_v3.archivos a ON a.id=r.archivo_final
        JOIN vacaciones_v3.efectos_documento e ON e.documento=r.documento
        WHERE r.documento=:documento AND r.resultado='APROBADA' AND e.efecto='APLICADO'
    """), {"documento": documento})).mappings().one_or_none()


async def acuse(sesion, documento):
    return (await sesion.execute(text("""
        SELECT x.documento AS id_documento,x.pdf_final AS id_pdf_final,encode(a.sha256,'hex') AS sha256,
               x.referencia_fisica,x.archivado_por,x.archivado_en
        FROM vacaciones_v3.archivo_expediente x JOIN vacaciones_v3.archivos a ON a.id=x.pdf_final
        WHERE x.documento=:documento
    """), {"documento": documento})).mappings().one_or_none()


async def archivar(sesion, documento, archivo, referencia, actor):
    await sesion.execute(text("""
        INSERT INTO vacaciones_v3.archivo_expediente(documento,pdf_final,referencia_fisica,archivado_por)
        VALUES (:documento,:archivo,:referencia,:actor) ON CONFLICT (documento) DO NOTHING
    """), {"documento": documento, "archivo": archivo, "referencia": referencia, "actor": actor})


async def cancelar_fecha(sesion, documento, datos, actor):
    await sesion.execute(text("""
        INSERT INTO vacaciones_v3.cancelaciones_parciales(documento,fecha_goce,autoriza,registra_th,motivo)
        SELECT :documento,:fecha_goce,:autoriza,:actor,:motivo
        WHERE EXISTS (SELECT FROM vacaciones_v3.reservas_por_periodo WHERE documento=:documento AND fecha_goce=:fecha_goce)
        ON CONFLICT(documento,fecha_goce) DO NOTHING
    """), {**datos.model_dump(), "documento": documento, "actor": actor})


async def cancelaciones(sesion, documento):
    return (await sesion.execute(text("""
        SELECT c.id,c.documento AS id_documento,c.fecha_goce,c.autoriza,c.registra_th,c.motivo,c.fecha,
               ARRAY(SELECT jsonb_build_object('id_reserva',r.id,'id_saldo',r.saldo,
                         'id_credito',r.credito,'dias',r.dias::text)
                     FROM vacaciones_v3.reintegros i JOIN vacaciones_v3.reservas_por_periodo r ON r.id=i.reserva
                     WHERE i.cancelacion=c.id ORDER BY r.id) AS devoluciones
        FROM vacaciones_v3.cancelaciones_parciales c WHERE c.documento=:documento ORDER BY c.fecha,c.id
    """), {"documento": documento})).mappings().all()
