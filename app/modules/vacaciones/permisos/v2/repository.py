from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .schema import Permiso, PermisoRegistro, CierreCrear


async def crear(sesion: AsyncSession, datos: PermisoRegistro, sustituye: int | None = None):
    parametros = datos.model_dump(exclude={"sha256_formulario", "formulario"})
    parametros.update(inicio=datos.desde.date(), fin=(datos.hasta - timedelta(seconds=1)).date())
    parametros["sustituye"] = sustituye
    permiso = await sesion.scalar(text("""
        INSERT INTO vacaciones_v3.solicitudes(id_empleado,tipo,inicio,fin,motivo,sustituye)
        VALUES (:id_empleado,'PERMISO',:inicio,:fin,:motivo,:sustituye) RETURNING id
    """), parametros)
    parametros["permiso"] = permiso
    await sesion.execute(text("""
        INSERT INTO vacaciones_v3.permisos(solicitud,id_empleado,modalidad,variante_documental,desde,hasta)
        VALUES (:permiso,:id_empleado,:modalidad,:variante_documental,:desde,:hasta)
    """), parametros)
    documento = await sesion.scalar(text("""
        SELECT id FROM vacaciones_v3.documentos_solicitud WHERE solicitud=:permiso AND tipo='PERMISO'
    """), parametros)
    return permiso, documento


async def consultar(sesion: AsyncSession, permiso: int, actor: int) -> Permiso | None:
    resultado = await sesion.execute(text("""
        SELECT p.solicitud AS id_permiso, p.id_empleado, e.id AS id_documento,
               p.modalidad,p.variante_documental,p.desde,p.hasta,p.minutos,
               e.decision_documental,e.efecto,coalesce(m.pendientes,0) AS minutos_pendientes,
               ARRAY(SELECT jsonb_build_object('id_archivo',a.id,'sha256',encode(a.sha256,'hex'),
                           'presentado_por',rp.presentado_por,'fecha',rp.fecha)
                     FROM vacaciones_v3.archivos a
                     LEFT JOIN vacaciones_v3.respaldos_permiso rp ON rp.permiso=p.solicitud AND rp.archivo=a.id
                     WHERE rp.archivo IS NOT NULL OR a.id=p.certificado OR EXISTS (
                         SELECT FROM vacaciones_v3.cierres_permiso c WHERE c.permiso=p.solicitud AND c.documento_presentado=a.id)
                     ORDER BY rp.fecha NULLS FIRST,a.id) AS respaldos,
               ARRAY(SELECT to_jsonb(c) FROM vacaciones_v3.cierres_permiso c
                     WHERE c.permiso=p.solicitud ORDER BY c.id) AS cierres,
               ARRAY(SELECT jsonb_build_object('id_conversion',v.id,'minutos_del_permiso',mc.minutos,
                         'dias_del_lote',v.dias,'fecha_conversion',v.fecha,'id_reserva',r.id,
                         'id_saldo',r.saldo,'id_credito',r.credito,'dias_del_cargo',r.dias::text,
                         'fecha_reintegro',i.fecha,'actor_reversion',rh.actor,
                         'motivo_reversion',rh.motivo,'cierre_corrector',rh.cierre_corrector)
                     FROM vacaciones_v3.minutos_convertidos mc JOIN vacaciones_v3.conversiones v ON v.id=mc.conversion
                     JOIN vacaciones_v3.reservas_por_periodo r ON r.conversion=v.id
                     LEFT JOIN vacaciones_v3.reintegros i ON i.reserva=r.id
                     LEFT JOIN vacaciones_v3.reversiones_horas rh ON rh.conversion=i.reversion
                     WHERE mc.permiso=p.solicitud ORDER BY v.id,r.id) AS cargos
        FROM vacaciones_v3.permisos p JOIN vacaciones_v3.estado_documentos e ON e.solicitud=p.solicitud AND e.tipo='PERMISO'
        LEFT JOIN vacaciones_v3.minutos_pendientes m ON m.permiso=p.solicitud
        WHERE p.solicitud=:permiso AND (p.id_empleado=:actor OR EXISTS (
            SELECT FROM vacaciones_v3.responsables WHERE solicitante=p.id_empleado AND empleado=:actor AND rol='TH'))
    """), {"permiso": permiso, "actor": actor})
    fila = resultado.mappings().one_or_none()
    return Permiso.model_validate(fila) if fila is not None else None


async def adjuntar(sesion: AsyncSession, permiso: int, archivo: int, actor: int):
    await sesion.execute(text("""
        INSERT INTO vacaciones_v3.respaldos_permiso(permiso,archivo,presentado_por)
        VALUES (:permiso,:archivo,:actor) ON CONFLICT (permiso,archivo) DO NOTHING
    """), {"permiso": permiso, "archivo": archivo, "actor": actor})


async def cerrar(sesion: AsyncSession, permiso: int, datos: CierreCrear, actor: int):
    await sesion.execute(text("""
        INSERT INTO vacaciones_v3.cierres_permiso(permiso,anterior,documento_presentado,estado_respaldo,recuperados,actor,motivo,certificado_medico_aceptado)
        VALUES (:permiso,:id_cierre_anterior,:id_archivo,:estado_respaldo,:minutos_recuperados,:actor,:motivo,:certificado_medico_aceptado)
    """), {**datos.model_dump(), "permiso": permiso, "actor": actor})


async def anular_minutos(sesion: AsyncSession, permiso: int, cierre: int, minutos: int, actor: int, motivo: str):
    # Conserva la evaluación del respaldo. El trigger verifica el cierre bajo bloqueo por empleado.
    return await sesion.scalar(text("""
        INSERT INTO vacaciones_v3.cierres_permiso
            (permiso,anterior,documento_presentado,estado_respaldo,recuperados,
             certificado_medico_aceptado,anulados_excepcionales,actor,motivo)
        SELECT permiso,id,documento_presentado,estado_respaldo,recuperados,
               certificado_medico_aceptado,:minutos,:actor,:motivo
        FROM vacaciones_v3.cierres_permiso WHERE permiso=:permiso AND id=:cierre
        RETURNING id
    """), {"permiso": permiso, "cierre": cierre, "minutos": minutos, "actor": actor, "motivo": motivo})


async def revertir(sesion: AsyncSession, conversion: int, actor: int, motivo: str):
    await sesion.execute(text("SELECT vacaciones_v3.revertir_conversion(:conversion,:actor,:motivo)"),
                         {"conversion": conversion, "actor": actor, "motivo": motivo})


async def liquidar_pendientes(sesion: AsyncSession, empleado: int):
    parametros = {"empleado": empleado}
    dias = await sesion.scalar(text("SELECT vacaciones_v3.convertir_horas(:empleado)"), parametros)
    minutos = await sesion.scalar(text("""
        SELECT coalesce(sum(pendientes),0) FROM vacaciones_v3.minutos_pendientes WHERE id_empleado=:empleado
    """), parametros)
    return {"id_empleado": empleado, "dias_convertidos": dias, "minutos_pendientes": minutos}
