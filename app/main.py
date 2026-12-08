from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import Configuracion, obtener_configuracion
from app.core.database import crear_conexion, crear_sesiones
from app.modules.vacaciones.calendario.router import router as calendario_router
from app.modules.vacaciones.consultas.router import router as consultas_router
from app.modules.vacaciones.documentos.borradores import router as borradores_router
from app.modules.vacaciones.documentos.router import router as documentos_router
from app.modules.vacaciones.documentos.firmas import VerificadorFirmas
from app.modules.vacaciones.documentos.verificacion_pdf import VerificadorPDF
from app.modules.diagnostico.router import router as diagnostico_router
from app.modules.vacaciones.pendientes import router as pendientes_router
from app.modules.vacaciones.permisos.v2.router import router as permisos_consolidados
from app.modules.vacaciones.reglas.router import router as reglas_router
from app.modules.vacaciones.saldos.lecturas_apertura import router as lecturas_apertura
from app.modules.vacaciones.saldos.periodos import router as periodos_router
from app.modules.vacaciones.saldos.router import router as saldos_router
from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF
from app.modules.vacaciones.solicitudes.v2.router import router as solicitudes_consolidadas


# crearmos una funcion que traiga la configuracion o nada si no resive datos.
def crear_app(configuracion: Configuracion | None = None, *, verificador_firmas: VerificadorFirmas | None = None) -> FastAPI:
    # usamos el asynccontextmanager para definir el momento de aranque y cierre del servidor
    @asynccontextmanager
    async def produccion_app(app: FastAPI):
        # indicamos que no resive una configuracion traela directamente de app.config

        if configuracion is None:
            ajustes = obtener_configuracion()
        else:
            # caso contrario trae la configuracion
            ajustes = configuracion
        # iniciamos la conexion con la base y la guardamos en conexion
        conexion = crear_conexion(ajustes)

        try:
            # uso de try para indicar que se guarde la conexion
            app.state.sesiones = crear_sesiones(conexion)

            app.state.actor_vacaciones_local = ajustes.actor_vacaciones_local
            if ajustes.directorio_pdf_vacaciones is not None:
                app.state.lector_pdf = DirectorioPDF(ajustes.directorio_pdf_vacaciones)

            yield
        # uso de await para cerrar cualquier operacion una vez se apague el servidor
        finally:

            await conexion.dispose()

    # interfaz visual del fastAPI
    aplicacion = FastAPI(
        title="ITQConecta · Vacaciones, Permisos y Talento Humano",
        version="0.1.0",
        description=(
            "Gestión de solicitudes de vacaciones, permisos y saldos por período. "
            "Reservas, anticipos, reglas con vigencia y operaciones documentadas de TH. "
            "Identidad y permisos de sesión pendientes de integración con Core; los IDs recibidos no autentican al usuario."
        ),
        lifespan=produccion_app,
    )

    aplicacion.state.verificador_firmas = VerificadorPDF() if verificador_firmas is None else verificador_firmas

    prefijo = "/api/v2/vacaciones"
    aplicacion.include_router(diagnostico_router, prefix=prefijo)
    aplicacion.include_router(calendario_router, prefix=prefijo)
    aplicacion.include_router(consultas_router, prefix=prefijo)
    aplicacion.include_router(reglas_router, prefix=prefijo)
    aplicacion.include_router(saldos_router, prefix=prefijo)
    aplicacion.include_router(periodos_router, prefix=prefijo)
    aplicacion.include_router(lecturas_apertura, prefix=prefijo)
    aplicacion.include_router(documentos_router, prefix=prefijo)
    aplicacion.include_router(permisos_consolidados, prefix=prefijo)
    aplicacion.include_router(solicitudes_consolidadas, prefix=prefijo)
    aplicacion.include_router(pendientes_router, prefix=prefijo)

    aplicacion.include_router(borradores_router, prefix=prefijo)

    return aplicacion


app = crear_app()
