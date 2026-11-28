from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.database import obtener_sesion
from app.main import crear_app
from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF
from test_postgresql_vacaciones_v3 import (
    base_de_pruebas, escenario_v3, _preparar_pdf, _proximo_lunes_habil,
)

BASE = "/api/v2/vacaciones"


def test_calendario_crud_calculo_y_autorizacion(escenario_v3):
    async def comprobar(factory):
        migracion = Path(__file__).resolve().parents[1] / "sql/14_v3_calendario_prevision.sql"
        async with factory() as sesion:
            conexion = await sesion.connection()
            raw = await conexion.get_raw_connection()
            for _ in range(2):
                await raw.driver_connection.execute(migracion.read_text(encoding="utf-8"))
            lunes = await _proximo_lunes_habil(sesion)
        app = crear_app()
        app.state.sesiones = factory
        ruta = BASE + "/feriados"
        viernes = lunes - timedelta(days=3)
        f = {"fecha": viernes.isoformat(), "descripcion": "Ensayo", "obligatorio": True}
        periodo = {"fecha_inicio": viernes.isoformat(), "fecha_fin": lunes.isoformat()}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as c:
            assert (await c.get(ruta)).status_code == 401
            app.state.actor_vacaciones_local = 1
            assert (await c.post(ruta, json=f)).status_code == 403
            app.state.actor_vacaciones_local = 4
            assert (await c.post(ruta, json=f)).status_code == 201
            assert (await c.post(ruta, json=f)).status_code == 409
            dia = ruta + "/" + f["fecha"]
            assert (await c.get(dia)).json() == f
            assert f in (await c.get(ruta)).json()
            calculo = BASE + "/calculos/dias"
            info = (await c.get(calculo, params=periodo)).json()
            assert info["dias_computados"] == 3 and info["dias_calendario"] == 4
            assert info["feriados_excluidos"] == [f["fecha"]]
            app.state.actor_vacaciones_local = 1
            assert (await c.put(dia, json={**f,"obligatorio":False})).status_code == 403
            app.state.actor_vacaciones_local = 4
            assert (await c.put(dia, json={**f,"obligatorio":False})).status_code == 200
            assert (await c.get(calculo, params=periodo)).json()["dias_computados"] == 4
            assert (await c.put(dia, json={**f,"fecha":lunes.isoformat()})).status_code == 200
            assert (await c.get(dia)).status_code == 404
            assert (await c.get(calculo, params={"fecha_inicio":lunes,"fecha_fin":viernes})).status_code == 422
            assert (await c.get(calculo, params={"fecha_inicio":lunes,"fecha_fin":lunes})).json()["dias_computados"] == 0
    escenario_v3(comprobar)


def test_prevision_solo_lectura_y_formularios_aceptados(escenario_v3, tmp_path):
    async def comprobar(factory):
        async with factory.begin() as sesion:
            lunes = await _proximo_lunes_habil(sesion)
            await sesion.execute(text("""
                INSERT INTO vacaciones_v3.creditos_compensatorios
                    (id_empleado,evento,fecha_evento,dias,otorgado_por) VALUES (1,'Actividad',CURRENT_DATE-1,0.5,4)
            """))
            await sesion.execute(text("INSERT INTO vacaciones_v3.feriados VALUES (:dia,'Ensayo',true)"),
                                 {"dia": lunes + timedelta(days=10)})
        app = crear_app()
        app.state.sesiones = factory
        app.state.lector_pdf = DirectorioPDF(tmp_path)
        async def solo_lectura():
            async with factory.begin() as sesion:
                await sesion.execute(text("SET TRANSACTION READ ONLY"))
                yield sesion
        app.dependency_overrides[obtener_sesion] = solo_lectura
        ruta = BASE + "/saldos/1/prevision"
        fechas = {"fecha_inicio":lunes, "fecha_fin":lunes+timedelta(days=14)}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as c:
            assert (await c.get(ruta, params=fechas)).status_code == 401
            app.state.actor_vacaciones_local = 2
            assert (await c.get(ruta, params=fechas)).status_code == 403
            app.state.actor_vacaciones_local = 1
            assert (await c.get(ruta, params={**fechas,"permite_anticipo":True,"cupo_redondeado_th":8})).status_code == 403
            saldo = BASE + "/saldos/1/resumen"
            inicial = (await c.get(saldo)).json()
            simple = (await c.get(ruta, params={**fechas, "fecha_fin":lunes+timedelta(days=2)})).json()
            assert len(simple["tramos"]) == 1 and Decimal(simple["dias_normales"]) == 3
            insuf = (await c.get(ruta, params=fechas)).json()
            assert Decimal(insuf["dias_sin_cobertura"]) == Decimal("3.5") and insuf["tramos"] == []
            app.state.actor_vacaciones_local = 4
            resp = await c.get(ruta, params={**fechas,"permite_anticipo":True})
            assert resp.status_code == 200, resp.text
            ajuste = await c.get(ruta, params={**fechas, "permite_anticipo":True,"cupo_redondeado_th":8})
            assert ajuste.status_code == 200, ajuste.text
            assert (await c.get(ruta, params={**fechas, "permite_anticipo":True,"cupo_redondeado_th":1})).status_code == 422
            assert (await c.get(ruta, params={**fechas, "fecha_fin":lunes+timedelta(days=20)})).status_code == 422
            mixta = resp.json()
            assert mixta["dias_computados"] == 14 and Decimal(mixta["dias_normales"]) == Decimal("10.5")
            assert Decimal(mixta["dias_anticipados"]) == Decimal("3.5")
            normal, anticipo = mixta["tramos"]
            assert normal["fin"] == anticipo["inicio"] == (lunes+timedelta(days=11)).isoformat()
            assert Decimal(normal["fraccion_fin"]) == Decimal(anticipo["fraccion_inicio"]) == Decimal(".5")
            assert (await c.get(saldo)).json() == inicial
            async with factory() as sesion:
                for tabla in ("solicitudes","documentos_solicitud","reservas_por_periodo"):
                    assert await sesion.scalar(text(f"SELECT count(*) FROM vacaciones_v3.{tabla}")) == 0
            del app.dependency_overrides[obtener_sesion]
            app.state.actor_vacaciones_local = 1
            documentos = {}
            for tramo in mixta["tramos"]:
                tipo = tramo["tipo"]
                documentos[tipo] = {k:v for k,v in tramo.items() if k!="tipo"}
                documentos[tipo]["sha256"] = _preparar_pdf(tmp_path,tipo)
            alta = await c.post(BASE+"/solicitudes",json={
                "id_empleado":1, "fecha_inicio":mixta["fecha_inicio"],"fecha_fin":mixta["fecha_fin"],
                "permite_anticipo":True,"motivo":"Ensayo de previsión","documentos":documentos})
            assert alta.status_code == 201, alta.text
            assert alta.json()["dias_computados"] == mixta["dias_computados"]
    escenario_v3(comprobar)


def test_prevision_anticipo_primer_anio(escenario_v3):
    async def comprobar(factory):
        async with factory.begin() as sesion:
            await sesion.execute(text("""
                INSERT INTO core.empleados(id_empleado,id_unidad,cargo,fecha_ingreso)
                VALUES (5,1,'Analista',(now() AT TIME ZONE 'America/Guayaquil')::date-120)
            """))
            await sesion.execute(text("""
                INSERT INTO vacaciones_v3.saldos(id_empleado,inicio,acreditacion)
                SELECT id_empleado,fecha_ingreso,fecha_ingreso + interval '1 year'
                FROM core.empleados WHERE id_empleado=5
            """))
            dia = await _proximo_lunes_habil(sesion)
        app = crear_app()
        app.state.sesiones = factory
        app.state.actor_vacaciones_local = 5
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as c:
            r = await c.get(BASE+"/saldos/5/prevision", params={
                "fecha_inicio":dia, "fecha_fin":dia,"permite_anticipo":True})
            assert r.status_code == 200, r.text
            respuesta = r.json()
            assert Decimal(respuesta["dias_normales"]) == Decimal(respuesta["dias_sin_cobertura"]) == 0
            assert Decimal(respuesta["dias_anticipados"]) == 1
            assert [t["tipo"] for t in respuesta["tramos"]] == ["ANTICIPADAS"]
    escenario_v3(comprobar)
