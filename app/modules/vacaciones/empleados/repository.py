from sqlalchemy import BigInteger, Boolean, Date, column, select, table
from sqlalchemy.ext.asyncio import AsyncSession


# usamos la tabla de empleados existente, sin crear una copia dentro de vacaciones
async def consultar_empleados(sesion: AsyncSession, estado, limite, desplazamiento):
    empleados = table(
        "empleados",
        column("id_empleado", BigInteger),
        column("fecha_ingreso", Date),
        column("estado", Boolean),
        schema="core",
    )
    consulta = select(empleados).order_by(empleados.c.id_empleado)
    if estado is not None:
        consulta = consulta.where(empleados.c.estado == estado)
    resultado = await sesion.execute(consulta.limit(limite).offset(desplazamiento))
    return resultado.mappings().all()
