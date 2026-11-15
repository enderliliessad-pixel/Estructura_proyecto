from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vacaciones.empleados.repository import consultar_empleados
from app.modules.vacaciones.empleados.schema import EmpleadoEstadoRespuesta


# traducimos el booleano para que la interfaz muestre el estado laboral de cada trabajador
async def listar_empleados(sesion: AsyncSession, estado, limite, desplazamiento):
    filas = await consultar_empleados(sesion, estado, limite, desplazamiento)
    return [
        EmpleadoEstadoRespuesta(
            **fila,
            estado_laboral=(
                "SIN_DEFINIR"
                if fila["estado"] is None
                else ("ACTIVO" if fila["estado"] else "INACTIVO")
            ),
        )
        for fila in filas
    ]
