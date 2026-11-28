import asyncio
from decimal import Decimal
from pathlib import Path
from hashlib import sha256

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.main import crear_app
from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF
from test_postgresql_vacaciones_v3 import base_de_pruebas, escenario_v3, _proximo_lunes_habil

BASE = "/api/v2/vacaciones"


async def preparar(factory, ingreso_sql):
    async with factory.begin() as s:
        await s.execute(text(f"""
            INSERT INTO core.empleados(id_empleado,id_unidad,cargo,fecha_ingreso)
            SELECT 5,1,'Analista',{ingreso_sql}
        """))
        await s.execute(text("""
            INSERT INTO vacaciones_v3.responsables SELECT 5,rol,empleado
            FROM vacaciones_v3.responsables WHERE solicitante=1
        """))
        return await s.scalar(text("SELECT fecha_ingreso FROM core.empleados WHERE id_empleado=5"))


def cliente(factory, carpeta):
    app = crear_app()
    app.state.sesiones = factory
    app.state.lector_pdf = DirectorioPDF(carpeta)
    return app, AsyncClient(transport=ASGITransport(app=app),base_url="http://itq")


def respaldo(carpeta, identificador, contenido):
    pdf = b"%PDF-1.4\n" + contenido
    huella = sha256(pdf).hexdigest()
    ruta = Path(carpeta)/"vacaciones"/str(identificador)/(huella+".pdf")
    ruta.parent.mkdir(parents=True,exist_ok=True)
    ruta.write_bytes(pdf)
    return huella


def test_provision_concurrente_y_prevision_primer_anio(escenario_v3, tmp_path):
    async def probar(factory):
        await preparar(factory, "(now() AT TIME ZONE 'America/Guayaquil')::date-120")
        app,c = cliente(factory,tmp_path)
        ruta = BASE+"/saldos/5/periodos"
        async with c:
            assert (await c.post(ruta)).status_code == 401
            for actor in (1,2,5):
                app.state.actor_vacaciones_local = actor
                assert (await c.post(ruta)).status_code == 403
            app.state.actor_vacaciones_local = 4
            a,b = await asyncio.gather(c.post(ruta),c.post(ruta))
            assert a.status_code == b.status_code == 200, (a.text,b.text)
            assert sorted(len(r.json()["periodos_creados"]) for r in (a,b)) == [0,1]
            nuevo = (a.json()["periodos_creados"] or b.json()["periodos_creados"])[0]
            assert (await c.post(ruta)).json()["periodos_conservados"] == [nuevo]
            for lectura in ("apertura","conciliacion"):
                assert (await c.get(BASE+"/historicos/5/"+lectura)).status_code == 404
            app.state.actor_vacaciones_local = 5
            saldo = (await c.get(BASE+"/saldos/5/resumen")).json()
            assert Decimal(saldo["total_disponible"]) == 0 and Decimal(saldo["total_anticipable"]) > 0
            async with factory() as s:
                dia = (await _proximo_lunes_habil(s)).isoformat()
            previs = await c.get(BASE+"/saldos/5/prevision",params={
                "fecha_inicio":dia, "fecha_fin":dia,"permite_anticipo":True})
            assert previs.status_code == 200, previs.text
            tramo, = previs.json()["tramos"]
            assert tramo.pop("tipo") == "ANTICIPADAS"
            tramo["sha256"] = respaldo(tmp_path,5,b"anticipo")
            alta = await c.post(BASE+"/solicitudes",json={"fecha_inicio":dia,"fecha_fin":dia,
                "motivo":"Ensayo", "id_empleado":5,"permite_anticipo":True,"documentos":{"ANTICIPADAS":tramo}})
            assert alta.status_code == 201, alta.text
    escenario_v3(probar)


def test_apertura_certificada_corte_reintentos_y_conflicto(escenario_v3, tmp_path):
    async def probar(factory):
        inicio = await preparar(factory, "date '2020-02-29'")
        app,c = cliente(factory,tmp_path)
        generar = BASE+"/saldos/5/periodos"
        abrir = BASE+"/historicos/5/apertura"
        huella = respaldo(tmp_path,5,b"certificado TH")
        datos = {"fecha_corte":"2021-03-01","sha256_respaldo":huella,"periodos":[
            {"inicio":inicio.isoformat(),"dias_asignados":15,"utilizados_apertura":"4.5"},
            {"inicio":"2021-02-28","dias_asignados":15,"utilizados_apertura":"0.5"}]}
        async with c:
            app.state.actor_vacaciones_local = 5
            assert (await c.post(abrir,json=datos)).status_code == 403
            app.state.actor_vacaciones_local = 4
            assert (await c.post(generar)).status_code == 409
            assert (await c.post(abrir,json={**datos,"periodos":datos["periodos"][:1]})).status_code == 422
            assert (await c.post(abrir,json={**datos,"sha256_respaldo":"a"*64})).status_code == 422
            async with factory() as s:
                assert await s.scalar(text("SELECT count(*) FROM vacaciones_v3.saldos WHERE id_empleado=5")) == 0
                assert await s.scalar(text("SELECT count(*) FROM vacaciones_v3.archivos WHERE sha256=decode(:h,'hex')"),{"h":huella}) == 0
            primera,reintento = await asyncio.gather(c.post(abrir,json=datos),c.post(abrir,json=datos))
            assert primera.status_code == reintento.status_code == 200,(primera.text,reintento.text)
            assert primera.json()["id_archivo_apertura"] == reintento.json()["id_archivo_apertura"]
            assert sum(bool(r.json()["periodos_creados"]) for r in (primera,reintento)) == 1
            historicos = BASE+"/historicos/5"
            informe = (await c.get(abrir)).json()
            assert len(informe["periodos"]) == 2
            assert {p["sha256"] for p in informe["periodos"]} == {huella}
            conc = historicos+"/conciliacion"
            al_corte = await c.get(conc,params={"fecha_consulta":datos["fecha_corte"]})
            assert al_corte.status_code == 200,al_corte.text
            assert al_corte.json()["coincide"]
            assert Decimal(al_corte.json()["periodos"][0]["libres_reconstruidos"]) == Decimal("10.5")
            assert (await c.get(conc,params={"fecha_consulta":"2021-02-28"})).status_code == 409
            assert (await c.get(conc,params={"fecha_consulta":"2099-01-01"})).status_code == 422
            for actor, esperado in [(5,403),(2,403),(None,401)]:
                app.state.actor_vacaciones_local = actor
                for url in (abrir,conc):
                    assert (await c.get(url)).status_code == esperado
            app.state.actor_vacaciones_local = 4
            diferentes = [{**p,"utilizados_apertura":0} for p in datos["periodos"]]
            assert (await c.post(abrir,json={**datos,"periodos":diferentes})).status_code == 409
            resumen = BASE+"/saldos/5/resumen"
            r = await c.get(resumen,params={"fecha_consulta":datos["fecha_corte"]})
            assert r.status_code == 200,r.text
            assert Decimal(r.json()["total_disponible"]) == Decimal("10.5")
            assert Decimal(r.json()["periodos_no_acreditados"][0]["dias_utilizados"]) == Decimal("0.5")
            assert (await c.get(resumen,params={"fecha_consulta":"2021-02-28"})).status_code == 409
            assert (await c.post(generar)).json()["periodos_creados"] == []
            async with factory() as s:
                filas = (await s.execute(text("""SELECT inicio,acreditacion,dias_asignados FROM vacaciones_v3.saldos
                    WHERE id_empleado=5 ORDER BY inicio"""))).all()
                assert any(p.inicio.isoformat()=="2024-02-29" for p in filas)
                if filas[-1].acreditacion.year >= 2026:
                    sexto = next(p for p in filas if p.acreditacion.year==2026)
                    assert sexto.acreditacion.isoformat()=="2026-02-28" and sexto.dias_asignados==16
    escenario_v3(probar)


def test_provision_completa_serie_iniciada_en_aniversario(escenario_v3, tmp_path):
    async def probar(factory):
        await preparar(factory, "((now() AT TIME ZONE 'America/Guayaquil')::date - interval '2 years')::date")
        async with factory.begin() as s:
            primero = await s.scalar(text("""
                INSERT INTO vacaciones_v3.saldos(id_empleado,inicio,acreditacion)
                SELECT 5,fecha_ingreso,(fecha_ingreso+interval '1 year')::date
                FROM core.empleados WHERE id_empleado=5 RETURNING id_saldo
            """))
        app,c = cliente(factory,tmp_path)
        app.state.actor_vacaciones_local = 4
        async with c:
            consulta = BASE+"/saldos/5/resumen"
            assert (await c.get(consulta)).status_code == 409
            res = await c.post(BASE+"/saldos/5/periodos")
            assert res.status_code == 200,res.text
            assert res.json()["periodos_conservados"] == [primero]
            assert len(res.json()["periodos_creados"]) == 2
            saldo = (await c.get(consulta)).json()
            assert Decimal(saldo["total_disponible"]) == 30
            assert len(saldo["periodos_acreditados"]) == 2
            assert len(saldo["periodos_no_acreditados"]) == 1
            assert (await c.post(BASE+"/saldos/5/periodos")).json()["periodos_creados"] == []
    escenario_v3(probar)
