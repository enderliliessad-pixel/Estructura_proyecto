"""Operaciones publicadas por la versión integrada del módulo."""
import warnings

from app.main import crear_app


OPERACIONES = """
GET ajustes/empleados/{id_empleado}
GET calculos/dias
GET documentos/{id_documento}
GET documentos/{id_documento}/archivo
GET documentos/{id_documento}/cancelaciones-parciales
GET documentos/{id_documento}/versiones/{id_version}/pdf
GET estado
GET estado/bd
GET feriados
GET feriados/{fecha}
GET historicos/{id_empleado}/apertura
GET historicos/{id_empleado}/conciliacion
GET permisos/empleados/{id_empleado}
GET permisos/empleados/{id_empleado}/resumen
GET permisos/{permiso}
GET reglas
GET saldos/{id_empleado}/prevision
GET saldos/{id_empleado}/resumen
GET solicitudes/empleados/{id_empleado}
GET solicitudes/mis-avisos
GET solicitudes/{id_solicitud}/resultado
PATCH permisos/{permiso}/cancelar
PATCH solicitudes/{id_solicitud}/cancelar
POST documentos/empleados/{id_empleado}/pdf
POST documentos/{id_documento}/archivo
POST documentos/{id_documento}/cancelaciones-parciales
POST documentos/{id_documento}/versiones
POST documentos/{id_documento}/versiones/{id_version}/intervenciones
POST documentos/{id_documento}/versiones/{id_version}/pdf
POST feriados
POST historicos/{id_empleado}/apertura
POST permisos
POST permisos/borrador
POST permisos/empleados/{empleado}/liquidar-pendientes
POST permisos/{permiso}/anulaciones-minutos
POST permisos/{permiso}/cierres
POST permisos/{permiso}/conversiones/{conversion}/reversion
POST permisos/{permiso}/respaldos
POST saldos/{id_empleado}/periodos
POST solicitudes
POST solicitudes/borrador
PUT feriados/{fecha}
PUT permisos/{permiso}
PUT solicitudes/{id_solicitud}
""".strip().splitlines()


def test_operaciones_publicadas_de_vacaciones():
    prefijo = "/api/v2/vacaciones/"
    with warnings.catch_warnings():
        warnings.filterwarnings("error", message="Duplicate Operation ID.*")
        rutas = crear_app().openapi()["paths"]
    publicadas = {
        f"{metodo.upper()} {ruta[len(prefijo):]}"
        for ruta, operaciones in rutas.items() if ruta.startswith(prefijo)
        for metodo in operaciones
    }
    assert publicadas == set(OPERACIONES)
