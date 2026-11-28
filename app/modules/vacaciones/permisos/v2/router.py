from fastapi import APIRouter

from app.modules.vacaciones.documentos.router import Actor, Identificador, Lector, Sesion
from . import service
from .schema import AnulacionMinutosCrear, CierreCrear, LiquidacionPendientes, Permiso, PermisoCrear, RespaldoCrear, ReversionCrear


router = APIRouter(prefix="/permisos", tags=["Permisos por horas"])


@router.post("", status_code=201, summary="Registrar un permiso por minutos y su formulario inicial")
async def crear(datos: PermisoCrear, actor: Actor, lector: Lector, sesion: Sesion) -> Permiso:
    return await service.crear(sesion, datos, actor, lector)


@router.get("/{permiso}", summary="Consultar los minutos, respaldos, cierres y cargos del permiso")
async def consultar(permiso: Identificador, actor: Actor, sesion: Sesion) -> Permiso:
    return await service.leer(sesion, permiso, actor)


@router.post("/{permiso}/respaldos", summary="Presentar un PDF justificativo para evaluación de TH")
async def adjuntar(permiso: Identificador, datos: RespaldoCrear, actor: Actor, lector: Lector, sesion: Sesion) -> Permiso:
    return await service.adjuntar(sesion, permiso, datos.sha256, actor, lector)


@router.post("/{permiso}/cierres", status_code=201, summary="Liquidar minutos o corregir el último cierre")
async def cerrar(permiso: Identificador, datos: CierreCrear, actor: Actor, sesion: Sesion) -> Permiso:
    return await service.cerrar(sesion, permiso, datos, actor)


@router.post("/{permiso}/anulaciones-minutos", status_code=201, summary="Anular definitivamente minutos imputables por decisión de TH")
async def anular_minutos(permiso: Identificador, datos: AnulacionMinutosCrear, actor: Actor, sesion: Sesion) -> Permiso:
    return await service.anular_minutos(sesion, permiso, datos, actor)


@router.post("/{permiso}/conversiones/{conversion}/reversion", summary="Revertir un lote de conversión por error")
async def revertir(permiso: Identificador, conversion: Identificador, datos: ReversionCrear,
                   actor: Actor, sesion: Sesion) -> Permiso:
    return await service.revertir(sesion, permiso, conversion, datos.motivo, actor)


@router.post("/empleados/{empleado}/liquidar-pendientes", summary="Volver a liquidar minutos pendientes con saldo acreditado")
async def liquidar(empleado: Identificador, actor: Actor, sesion: Sesion) -> LiquidacionPendientes:
    return await service.liquidar_pendientes(sesion, empleado, actor)
