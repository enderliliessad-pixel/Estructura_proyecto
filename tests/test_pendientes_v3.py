import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.main import crear_app
from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF
from test_postgresql_vacaciones_v3 import (
    _preparar_pdf, _proximo_lunes_habil, _ruta_permiso, base_de_pruebas, escenario_v3, fuente_saldo,
)

BASE = "/api/v2/vacaciones"


def cliente(factory, carpeta):
    app = crear_app()
    app.state.sesiones = factory
    app.state.lector_pdf = DirectorioPDF(carpeta)
    app.state.actor_vacaciones_local = 1
    return app, AsyncClient(transport=ASGITransport(app=app), base_url="http://itq")


def vacaciones(inicio, fin, pdf, libres=10):
    dias = (fin-inicio).days + 1
    return {"fecha_inicio": str(inicio), "fecha_fin": str(fin), "motivo": "Vacaciones",
            "documentos": {"VACACIONES": {"inicio": str(inicio), "fin": str(fin),
                          "dias": dias, "sha256": pdf, "fuentes_previstas": [fuente_saldo(1,dias,5,libres-dias)]}}}


def permiso(dia, pdf):
    return {"desde": f"{dia}T09:00", "hasta": f"{dia}T10:00", "motivo": "Permiso",
            "sha256_formulario": pdf}


def retiro(*documentos):
    return {"motivo": "Petición del titular", "referencia": "TH-001", "id_solicitante": 1,
            "autorizaciones": [{"id_documento": d, "id_autoridad": 2} for d in documentos]}


async def alta(c, recurso, datos):
    if recurso == "permisos":
        datos = {"modalidad": "RECUPERABLE", "variante_documental": "HORAS_NORMAL", **datos}
    r = await c.post(f"{BASE}/{recurso}", json={**datos, "id_empleado": 1})
    assert r.status_code == 201, r.text
    return r.json()


def test_editar_normal_a_mixta_y_retirar_por_fuente(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as s:
            lunes = await _proximo_lunes_habil(s)
            await s.execute(text("INSERT INTO vacaciones_v3.feriados VALUES (:d,'Obligatorio',true)"),
                            {"d": lunes+timedelta(days=2)})
        fin = lunes+timedelta(days=12)
        frontera = lunes+timedelta(days=10)
        normal = _preparar_pdf(tmp_path, "normal")
        anticipo = _preparar_pdf(tmp_path, "anticipo")
        async with http as c:
            saldo = BASE+"/saldos/1/resumen"
            antes = (await c.get(saldo)).json()
            anterior = await alta(c, "solicitudes", vacaciones(lunes, lunes, normal))
            ruta = BASE+f'/solicitudes/{anterior["id_solicitud"]}'
            datos = vacaciones(lunes, fin, _preparar_pdf(tmp_path, "mixta-normal"))
            datos["permite_anticipo"] = True
            datos["documentos"]["VACACIONES"].update(fin=str(frontera), dias=10, fuentes_previstas=[fuente_saldo(1,10,5,0)])
            datos["documentos"]["ANTICIPADAS"] = {"inicio": str(frontera+timedelta(days=1)),
                                                   "fin": str(fin), "dias": 2, "sha256": anticipo,
                                                   "fuentes_previstas": [fuente_saldo(2,2,0,Decimal(antes["total_anticipable"])-2)]}
            saldo_reservado = (await c.get(saldo)).json()
            for huella, codigo in [("0"*64, 422), (normal, 409)]:
                datos["documentos"]["ANTICIPADAS"].update(sha256=huella, dias=3)
                assert (await c.put(ruta, json=datos)).status_code == codigo
                assert (await c.get(saldo)).json() == saldo_reservado
                assert (await c.get(ruta+"/resultado")).json()["tramos"][0]["efecto"] == "PENDIENTE"
            datos["documentos"]["ANTICIPADAS"].update(sha256=anticipo, dias=2)
            editada = await c.put(ruta, json=datos)
            assert editada.status_code == 200, editada.text
            nueva = editada.json()
            assert nueva["sustituye"] == anterior["id_solicitud"] != nueva["id_solicitud"]
            assert nueva["dias_computados"] == 12
            assert (await c.get(ruta+"/resultado")).json()["tramos"][0]["decision_documental"] == "SUSTITUIDA"
            assert (await c.put(ruta, json=datos)).status_code == 409
            nueva_ruta = BASE+f'/solicitudes/{nueva["id_solicitud"]}'
            peticion = retiro(*(d["id_documento"] for d in nueva["documentos"]))
            assert (await c.patch(nueva_ruta+"/cancelar", json=peticion)).status_code == 403
            app.state.actor_vacaciones_local = 4
            invalida = retiro(*(d["id_documento"] for d in nueva["documentos"]))
            invalida["autorizaciones"][0]["id_autoridad"] = 3
            assert (await c.patch(nueva_ruta+"/cancelar", json=invalida)).status_code == 409
            assert all(t["efecto"] == "PENDIENTE" for t in (await c.get(nueva_ruta+"/resultado")).json()["tramos"])
            cancelada = await c.patch(nueva_ruta+"/cancelar", json=peticion)
            assert cancelada.status_code == 200, cancelada.text
            for tramo in cancelada.json()["tramos"]:
                assert tramo["decision_documental"] == "CANCELADA" and tramo["efecto"] == "LIBERADO"
                inicial = next(d for d in nueva["documentos"] if d["id_documento"] == tramo["id_documento"])
                por_fuente = {(f["id_saldo"], f["id_credito"]): Decimal(f["dias"]) for f in inicial["reservas"]}
                for f in tramo["fuentes"]:
                    assert Decimal(f["dias_liberados"]) == por_fuente.pop((f["id_saldo"], f["id_credito"]))
                    assert all(Decimal(f[k]) == 0 for k in ("dias_reservados","dias_consumidos","dias_reintegrados"))
                assert not por_fuente
            assert (await c.get(saldo)).json() == antes
            assert (await c.patch(nueva_ruta+"/cancelar", json=peticion)).status_code == 409
    escenario_v3(caso)


def test_edicion_horario_cruces_acceso_y_cero_cargo(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as s:
            lunes = await _proximo_lunes_habil(s)
            await _ruta_permiso(s)
        pdf = _preparar_pdf(tmp_path, "permiso")
        async with http as c:
            datos = permiso(lunes, pdf)
            viejo = await alta(c, "permisos", datos)
            ruta = BASE+f'/permisos/{viejo["id_permiso"]}'
            await alta(c, "solicitudes", vacaciones(lunes+timedelta(days=1), lunes+timedelta(days=1), pdf))
            await alta(c, "permisos", {**datos, "desde": f"{lunes}T10:00", "hasta": f"{lunes}T11:00"})
            del app.state.actor_vacaciones_local
            assert (await c.put(ruta, json=datos)).status_code == 401
            app.state.actor_vacaciones_local = 3
            assert (await c.put(ruta, json=datos)).status_code == 403
            app.state.actor_vacaciones_local = 4
            assert (await c.put(BASE+"/permisos/9999", json=datos)).status_code == 404
            assert (await c.put(ruta, json={**datos, "hasta": f"{lunes}T16:01"})).status_code == 422
            assert (await c.put(ruta, json=permiso(lunes+timedelta(days=1), pdf))).status_code == 422
            assert (await c.put(ruta, json={**datos, "hasta": f"{lunes}T10:30"})).status_code == 409
            assert (await c.get(ruta)).json() == viejo
            editada = await c.put(ruta, json={**datos, "desde": f"{lunes}T11:00", "hasta": f"{lunes}T16:00",
                                               "sha256_formulario": _preparar_pdf(tmp_path, "horario")})
            assert editada.status_code == 200, editada.text
            p = editada.json()
            assert p["modalidad"] == viejo["modalidad"] and p["variante_documental"] == viejo["variante_documental"]
            assert p["minutos"] == 300 and p["sustituye"] == viejo["id_permiso"]
            ruta = BASE+f'/permisos/{p["id_permiso"]}/cancelar'
            peticion = retiro(p["id_documento"])
            assert (await c.patch(ruta, json={**peticion, "id_solicitante": 2})).status_code == 403
            cancelado = await c.patch(ruta, json=peticion)
            assert cancelado.status_code == 200, cancelado.text
            detalle = cancelado.json()
            assert detalle["decision_documental"] == "CANCELADA" and detalle["efecto"] == "LIBERADO"
            assert detalle["cargos"] == detalle["cierres"] == []
            assert detalle["minutos_pendientes"] == 0
            resumen = (await c.get(BASE+"/permisos/empleados/1/resumen")).json()
            assert resumen["minutos_imputables"] == resumen["minutos_convertidos"] == 0
            assert (await c.patch(ruta, json=peticion)).status_code == 409
    escenario_v3(caso)


@pytest.mark.parametrize("recurso,decision", [("solicitudes","OBSERVADA"), ("solicitudes","RECHAZADA"),
                                               ("permisos","CONFORME"), ("permisos","RECHAZADA")])
def test_edicion_y_retiro_bloqueados_por_intervencion(escenario_v3, tmp_path, recurso, decision):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as s:
            await _ruta_permiso(s)
            lunes = await _proximo_lunes_habil(s)
        pdf = _preparar_pdf(tmp_path, "intervencion")
        async with http as c:
            if recurso == "solicitudes":
                datos = vacaciones(lunes, lunes, pdf)
                viejo = await alta(c, recurso, datos)
                documento = viejo["documentos"][0]["id_documento"]
                tramite = viejo["id_solicitud"]
            else:
                datos = permiso(lunes, pdf)
                viejo = await alta(c, recurso, datos)
                documento, tramite = viejo["id_documento"], viejo["id_permiso"]
            doc = BASE+f"/documentos/{documento}"
            version = (await c.get(doc)).json()["versiones"][0]["id"]
            app.state.actor_vacaciones_local = 2
            res = await c.post(f"{doc}/versiones/{version}/intervenciones", json={
                "orden": 1, "decision": decision, "medio": "CHECK", "sha256_entrada": pdf, "observacion": "Revisado"})
            assert res.status_code == 201, res.text
            ruta = BASE+f"/{recurso}/{tramite}"
            app.state.actor_vacaciones_local = 4
            assert (await c.put(ruta, json=datos)).status_code == 409
            assert (await c.patch(ruta+"/cancelar", json=retiro(documento))).status_code == 409
    escenario_v3(caso)


def test_ediciones_simultaneas_y_sustitucion_incompleta(escenario_v3, tmp_path):
    async def caso(factory):
        _, http = cliente(factory, tmp_path)
        async with factory() as s:
            lunes = await _proximo_lunes_habil(s)
        original = vacaciones(lunes, lunes, _preparar_pdf(tmp_path, "original"))
        async with http as c:
            alta_original = await alta(c, "solicitudes", original)
            anterior = alta_original["id_solicitud"]
            with pytest.raises(DBAPIError, match="única sustitución"):
                async with factory.begin() as s:
                    await s.execute(text("""SELECT vacaciones_v3.retirar_pendiente(
                        :anterior,'VACACIONES',1,NULL,NULL,NULL,NULL)"""), {"anterior": anterior})
            ruta = BASE+f"/solicitudes/{anterior}"
            nueva = vacaciones(lunes, lunes+timedelta(days=1), _preparar_pdf(tmp_path, "edicion"))
            resultados = await asyncio.gather(c.put(ruta,json=nueva), c.put(ruta,json=nueva))
            assert sorted(r.status_code for r in resultados) == [200,409]
            async with factory() as s:
                assert await s.scalar(text("SELECT count(*) FROM vacaciones_v3.solicitudes WHERE sustituye=:id"),
                                      {"id": anterior}) == 1
    escenario_v3(caso)


def test_permiso_cerrado_con_cargo_consiste_despues_del_conflicto(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as s:
            await _ruta_permiso(s)
            lunes = await _proximo_lunes_habil(s)
        pdf = _preparar_pdf(tmp_path, "permiso-cerrado")
        pasado = lunes-timedelta(days=42)
        async with http as c:
            datos = {**permiso(pasado,pdf), "desde": f"{pasado}T08:00", "hasta": f"{pasado}T16:00"}
            p = await alta(c,"permisos",datos)
            ruta = BASE+f'/permisos/{p["id_permiso"]}'
            doc = BASE+f'/documentos/{p["id_documento"]}'
            version = (await c.get(doc)).json()["versiones"][0]["id"]
            app.state.actor_vacaciones_local = 2
            firmado = await c.post(f"{doc}/versiones/{version}/intervenciones", json={
                "orden": 1, "decision": "CONFORME", "medio": "CHECK", "sha256_entrada": pdf})
            assert firmado.status_code == 201, firmado.text
            app.state.actor_vacaciones_local = 4
            cerrado = await c.post(ruta+"/cierres", json={"estado_respaldo":"SIN_RESPALDO", "motivo":"Cierre TH"})
            assert cerrado.status_code == 201, cerrado.text
            assert cerrado.json()["cierres"][0]["imputables"] == 480
            assert cerrado.json()["cargos"][0]["dias_del_lote"] == 1
            assert (await c.put(ruta,json=permiso(lunes,pdf))).status_code == 409
            assert (await c.patch(ruta+"/cancelar",json=retiro(p["id_documento"]))).status_code == 409
            assert (await c.get(ruta)).json() == cerrado.json()
    escenario_v3(caso)


def test_rol_api_registra_retiro_sin_insertar_en_tablas_derivadas(escenario_v3, tmp_path):
    from uuid import uuid4

    async def caso(factory):
        _, http = cliente(factory, tmp_path)
        async with factory() as s:
            lunes = await _proximo_lunes_habil(s)
        async with http as c:
            original = await alta(c, "solicitudes", vacaciones(lunes, lunes, _preparar_pdf(tmp_path, "privilegios")))
        rol = "itq_test_" + uuid4().hex
        funcion = "vacaciones_v3.retirar_pendiente(bigint,vacaciones_v3.clase,bigint,bigint,text,text,jsonb)"
        async with factory() as s:
            await s.execute(text(f"CREATE ROLE {rol} NOLOGIN"))
            await s.execute(text(f"GRANT {rol} TO CURRENT_USER"))
            await s.execute(text(f"GRANT USAGE ON SCHEMA vacaciones_v3 TO {rol}"))
            assert not await s.scalar(text("SELECT has_function_privilege(:rol,:f,'EXECUTE')"), {"rol":rol,"f":funcion})
            await s.execute(text(f"GRANT EXECUTE ON FUNCTION {funcion} TO {rol}"))
            await s.execute(text(f"SET LOCAL ROLE {rol}"))
            for tabla in ["resoluciones","efectos_documento","reservas_por_periodo"]:
                assert not await s.scalar(text("SELECT has_table_privilege(current_user,:t,'INSERT')"),
                                          {"t":"vacaciones_v3."+tabla})
            assert await s.scalar(text("""SELECT vacaciones_v3.retirar_pendiente(:id,'VACACIONES',4,1,'Petición','TH-001',
                jsonb_build_array(jsonb_build_object('id_documento',CAST(:doc AS bigint),'id_autoridad',2)))"""),
                {"id":original["id_solicitud"], "doc":original["documentos"][0]["id_documento"]}) == 1
    escenario_v3(caso)
