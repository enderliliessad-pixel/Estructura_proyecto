from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def consultar_balance_consolidado(
    sesion: AsyncSession, id_empleado: int, instante: datetime
):
    # Una sola sentencia comparte el corte y la misma instantánea de movimientos.
    resultado = await sesion.execute(text("""
        SELECT r.*, p.id_saldo, p.inicio, p.acreditacion, p.dias_asignados,
               p.dias_utilizados, p.dias_reservados,
               CASE WHEN p.acreditacion <= :dia THEN p.dias_libres
                    ELSE 0 END AS dias_libres_acreditados
        FROM core.empleados e
        CROSS JOIN LATERAL vacaciones_v3.resumen_saldo(e.id_empleado, :instante) r
        LEFT JOIN vacaciones_v3.balance(:instante) p ON p.id_empleado = e.id_empleado
        WHERE e.id_empleado = :empleado
        ORDER BY p.inicio
    """), {"empleado": id_empleado, "instante": instante, "dia": instante.date()})
    return resultado.mappings().all()
