from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.permisos.model import Permiso
from app.modules.vacaciones.solicitudes.model import Solicitud


# revisamos ambos documentos bajo el bloqueo del empleado para evitar repetir la referencia
async def referencia_registrada(
    sesion: AsyncSession, id_empleado: int, referencia: str
):
    for modelo in (Solicitud, Permiso):
        registros = await sesion.scalars(
            select(modelo.gestion_th).where(
                modelo.id_empleado == id_empleado, modelo.gestion_th.is_not(None)
            )
        )
        if any(r and r.get("referencia") == referencia for r in registros):
            return True
    return False
