"""Preparación de Word sin crear solicitudes, versiones, reservas ni correos."""

from datetime import datetime
from decimal import Decimal
from itertools import groupby
from operator import itemgetter
from io import BytesIO
import json
from math import ceil, floor
from zipfile import ZipFile, ZIP_DEFLATED
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from pydantic import Field
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.modules.vacaciones.documentos.router import (
    Actor,
    Identificador,
    Sesion,
    Lector,
)
from app.modules.vacaciones.documentos.schema import Huella
from app.modules.vacaciones.documentos.service import (
    leer_documento,
    transaccion_documental,
)
from app.modules.vacaciones.solicitudes.v2.repository import (
    es_th,
    existe_empleado,
    FUENTES_DOCUMENTALES,
)
from app.modules.vacaciones.solicitudes.v2.schema import SolicitudCrear, FuenteFormulario
from app.modules.vacaciones.permisos.v2.schema import Variante
from app.modules.vacaciones.permisos.v2.service import leer as leer_permiso
from app.modules.vacaciones.permisos.v2.schema import PermisoCrear
from .campos import CamposVacaciones, CamposPermiso
from . import plantillas

router = APIRouter(tags=["Preparación documental"])


class BorradorVacaciones(SolicitudCrear):
    formulario: CamposVacaciones
    documentos: None = None


class BorradorPermiso(PermisoCrear):
    formulario: CamposPermiso
    sha256_formulario: None = None
    variante_documental: Variante | None = None
    sustituye: int | None = Field(default=None, gt=0, le=9223372036854775807)


async def acceso(sesion, empleado, actor):
    if not await existe_empleado(sesion, empleado):
        raise HTTPException(404, "El empleado no existe.")
    if actor != empleado and not await es_th(sesion, empleado, actor):
        raise HTTPException(403, "Se requiere al titular o a su TH asignado.")


async def validar_sustitucion(sesion, solicitud, empleado, tipo, actor):
    if solicitud is None:
        return
    documentos = (
        (
            await sesion.execute(
                text("""
        SELECT id FROM vacaciones_v3.documentos_solicitud
        WHERE solicitud=:solicitud AND id_empleado=:empleado
          AND ((:tipo='PERMISO' AND tipo='PERMISO') OR (:tipo='VACACIONES' AND tipo<>'PERMISO'))
    """),
                {"solicitud": solicitud, "empleado": empleado, "tipo": tipo},
            )
        )
        .scalars()
        .all()
    )
    if not documentos:
        raise HTTPException(
            404, "El trámite a editar no corresponde al empleado o tipo indicado."
        )
    for doc in documentos:
        estado = await leer_documento(sesion, doc, actor)
        if (
            estado.decision_documental
            or estado.efecto != "PENDIENTE"
            or any(v.intervenciones for v in estado.versiones)
        ):
            raise HTTPException(
                409, "El trámite ya tiene intervenciones o una decisión."
            )
    if tipo == "PERMISO" and await sesion.scalar(
        text(
            "SELECT EXISTS(SELECT FROM vacaciones_v3.cierres_permiso WHERE permiso=:id)"
        ),
        {"id": solicitud},
    ):
        raise HTTPException(409, "El permiso ya tiene cierres.")


async def ficha(sesion, empleado, tipo, fecha):
    filas = await sesion.execute(
        text("""
        SELECT r.formulario,r.cargo FROM vacaciones_v3.rutas r JOIN core.empleados e
        ON e.id_unidad=r.unidad AND e.cargo=r.cargo
        WHERE e.id_empleado=:empleado AND r.tipo=CAST(:tipo AS vacaciones_v3.clase)
          AND r.vigente_desde<=:fecha ORDER BY r.vigente_desde DESC LIMIT 1
    """),
        {"empleado": empleado, "tipo": tipo, "fecha": fecha},
    )
    ruta = filas.mappings().one_or_none()
    if ruta is None:
        raise HTTPException(409, "Falta la ruta documental vigente.")
    return {**ruta, "fecha": fecha}


def paquete(archivos, presentacion, editar):
    salida = BytesIO()
    with ZipFile(salida, "w", ZIP_DEFLATED) as zip:
        for nombre, contenido in archivos.items():
            zip.writestr(nombre, contenido)
        zip.writestr(
            "presentacion.json",
            json.dumps(jsonable_encoder(presentacion, custom_encoder={Decimal: str}), ensure_ascii=False, indent=2),
        )
    return Response(
        salida.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="borrador-vacaciones.zip"',
            "Cache-Control": "private, no-store",
            "X-Operacion-Presentacion": "PUT" if editar else "POST",
        },
    )


@router.post(
    "/solicitudes/borrador",
    summary="Descargar Word y desglose previstos sin reservar saldo",
    responses={
        200: {
            "content": {
                "application/zip": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
async def vacaciones(
    datos: BorradorVacaciones, sesion: Sesion, actor: Actor
) -> Response:
    async with transaccion_documental(sesion):
        await sesion.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        await acceso(sesion, datos.id_empleado, actor)
        await validar_sustitucion(
            sesion, datos.sustituye, datos.id_empleado, "VACACIONES", actor
        )
        if datos.cupo_redondeado_th is not None and not await es_th(
            sesion, datos.id_empleado, actor
        ):
            raise HTTPException(403, "El cupo redondeado corresponde a TH.")
        if datos.cupo_redondeado_th is not None and not datos.permite_anticipo:
            raise HTTPException(
                422, "El cupo redondeado requiere habilitar el anticipo."
            )
        proporcional = await sesion.scalar(
            text("SELECT proporcional_base_periodo_actual FROM vacaciones_v3.resumen_saldo(:empleado,now())"),
            {"empleado": datos.id_empleado},
        )
        calendario = (
            (
                await sesion.execute(
                    text("SELECT * FROM vacaciones_v3.calendario_goce(:inicio,:fin)"),
                    {"inicio": datos.fecha_inicio, "fin": datos.fecha_fin},
                )
            )
            .mappings()
            .one()
        )
        dias = calendario["dias_computados"]
        if not 1 <= dias <= 15:
            raise HTTPException(
                422, "La solicitud admite entre 1 y 15 días computables."
            )
        if datos.cupo_redondeado_th is not None and not (
            floor(proporcional) <= datos.cupo_redondeado_th <= ceil(proporcional)
        ):
            raise HTTPException(422, "El ajuste debe respetar los límites del proporcional.")

        # La edición descuenta su propia reserva del total comprometido antes de
        # aplicar el piso de cero. Las reservas de otros trámites siguen contando.
        consulta = text(f"""
            WITH propias AS (
                SELECT r.saldo,r.credito,sum(r.dias) AS dias
                FROM vacaciones_v3.reservas_por_periodo r
                JOIN vacaciones_v3.documentos_solicitud d ON d.id=r.documento
                WHERE d.solicitud=:sustituye GROUP BY r.saldo,r.credito
            ), libres AS (
                SELECT f.*, CASE WHEN f.prioridad=4 AND p.dias IS NOT NULL THEN
                    greatest(0,least(15,f.dias_asignados,coalesce(:cupo,:proporcional))
                        - f.utilizados - (f.reservado-p.dias))
                    ELSE f.disponible+coalesce(p.dias,0) END AS libre
                FROM ({FUENTES_DOCUMENTALES.format(instante="now()")}) f
                LEFT JOIN propias p ON p.saldo=f.saldo OR p.credito=f.credito
            ), cobertura AS (
                SELECT least(CAST(:dias AS numeric),coalesce(sum(libre) FILTER (WHERE prioridad<4),0)) AS normales,
                       coalesce(sum(libre) FILTER (WHERE prioridad=4),0) AS anticipables
                FROM libres
            ), tramos AS (
                SELECT t.* FROM cobertura c
                CROSS JOIN LATERAL vacaciones_v3.tramos_goce(:inicio,:fin,:fechas,c.normales) t
                WHERE :dias=c.normales OR (:permite AND :dias-c.normales<=c.anticipables)
            ), ordenadas AS (
                SELECT l.*, coalesce(sum(libre) OVER (
                    PARTITION BY (prioridad=4) ORDER BY prioridad,fecha_origen,saldo,credito
                    ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),0) AS anteriores
                FROM libres l WHERE libre>0
            )
            SELECT t.*, f.saldo,f.credito,f.fecha_origen,f.acreditacion,f.utilizados,
                   a.tomados,f.libre-a.tomados AS disponible,
                   sum(f.utilizados) OVER (PARTITION BY t.tipo) AS utilizados_tramo,
                   sum(f.libre-a.tomados) OVER (PARTITION BY t.tipo) AS disponibles_tramo
            FROM tramos t JOIN ordenadas f ON (t.tipo='ANTICIPADAS')=(f.prioridad=4)
            CROSS JOIN LATERAL (SELECT least(t.dias-f.anteriores,f.libre) AS tomados) a
            WHERE a.tomados>0 ORDER BY t.inicio,t.fraccion_inicio,f.prioridad,f.fecha_origen,f.saldo,f.credito
        """)
        fechas = [
            datos.fecha_inicio.fromordinal(i)
            for i in range(datos.fecha_inicio.toordinal(), datos.fecha_fin.toordinal() + 1)
            if datos.fecha_inicio.fromordinal(i) not in calendario["feriados_excluidos"]
        ]
        filas = (await sesion.execute(consulta, {
            "empleado": datos.id_empleado, "sustituye": datos.sustituye, "dias": dias,
            "inicio": datos.fecha_inicio, "fin": datos.fecha_fin, "fechas": fechas,
            "cupo": datos.cupo_redondeado_th, "proporcional": proporcional,
            "permite": datos.permite_anticipo,
        })).mappings().all()
        if not filas:
            raise HTTPException(409, "El saldo previsto no cubre el borrador.")
        archivos = {}
        documentos = {}
        for _, grupo in groupby(filas, key=itemgetter("tipo")):
            consumos = list(grupo)
            tramo = consumos[0]
            cabecera = await ficha(
                sesion,
                datos.id_empleado,
                tramo["tipo"],
                datetime.now(ZoneInfo("America/Guayaquil")).date(),
            )
            archivos[cabecera["formulario"] + ".docx"] = await run_in_threadpool(
                plantillas.vacaciones, datos.formulario, cabecera, tramo, consumos
            )
            documentos[tramo["tipo"]] = {
                k: tramo[k]
                for k in ("inicio", "fin", "dias", "fraccion_inicio", "fraccion_fin")
            }
            documentos[tramo["tipo"]]["sha256"] = "0" * 64
            documentos[tramo["tipo"]]["fuentes_previstas"] = [
                FuenteFormulario(
                    id_saldo=f["saldo"], id_credito=f["credito"], dias=f["tomados"],
                    utilizados=f["utilizados"], disponibles=f["disponible"],
                ).model_dump(mode="json")
                for f in consumos
            ]
        presentacion = datos.model_dump(
            exclude={"formulario", "documentos", "sustituye"}
        )
        presentacion["documentos"] = documentos
        if datos.sustituye is not None:
            presentacion.pop("id_empleado")
        return paquete(archivos, presentacion, datos.sustituye is not None)


@router.post(
    "/permisos/borrador",
    summary="Descargar el permiso Word sin registrar el trámite",
    responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def permiso(datos: BorradorPermiso, sesion: Sesion, actor: Actor) -> Response:
    async with transaccion_documental(sesion):
        await acceso(sesion, datos.id_empleado, actor)
        await validar_sustitucion(
            sesion, datos.sustituye, datos.id_empleado, "PERMISO", actor
        )
        if datos.sustituye is not None:
            original = await leer_permiso(sesion, datos.sustituye, actor)
            if datos.modalidad != original.modalidad or (
                "variante_documental" in datos.model_fields_set
                and datos.variante_documental != original.variante_documental
            ):
                raise HTTPException(409, "La modalidad y la variante deben coincidir con el permiso que se edita.")
            datos = datos.model_copy(update={
                "modalidad": original.modalidad,
                "variante_documental": original.variante_documental,
            })
        elif datos.variante_documental is None:
            raise HTTPException(422, "Seleccione la variante documental para el nuevo permiso.")
        if datos.formulario.recuperacion and datos.modalidad != "RECUPERABLE":
            raise HTTPException(
                422, "La recuperación corresponde a la modalidad recuperable."
            )
        if datos.formulario.calamidad_domestica and datos.modalidad == "MEDICO":
            raise HTTPException(
                422, "La casilla de calamidad es incompatible con la modalidad médica."
            )
        minutos = int((datos.hasta - datos.desde).total_seconds() / 60)
        cabecera = await ficha(
            sesion,
            datos.id_empleado,
            "PERMISO",
            datetime.now(ZoneInfo("America/Guayaquil")).date(),
        )
        word = await run_in_threadpool(
            plantillas.permiso, datos.formulario, cabecera, datos, minutos
        )
        presentacion = datos.model_dump(exclude={"formulario", "sustituye"})
        presentacion["sha256_formulario"] = "0" * 64
        if datos.sustituye is not None:
            for k in ("id_empleado", "modalidad", "variante_documental"):
                presentacion.pop(k)
        return paquete(
            {"TTHH.002.docx": word}, presentacion, datos.sustituye is not None
        )


@router.post(
    "/documentos/empleados/{id_empleado}/pdf",
    summary="Cargar el PDF del titular antes de presentar el trámite",
)
async def cargar_pdf(
    id_empleado: Identificador,
    archivo: UploadFile,
    sesion: Sesion,
    actor: Actor,
    lector: Lector,
) -> dict[str, Huella]:
    await acceso(sesion, id_empleado, actor)
    guardar = getattr(lector, "guardar_flujo", None)
    if guardar is None:
        raise HTTPException(503, "El almacén privado no admite cargar PDF.")
    pdf = await run_in_threadpool(guardar, id_empleado, archivo.file)
    return {"sha256": pdf.huella.hex()}
