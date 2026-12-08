import asyncio

from sqlalchemy import text

from test_pendientes_v3 import BASE, alta, cliente, vacaciones
from test_postgresql_vacaciones_v3 import (
    _preparar_pdf, _proximo_lunes_habil, base_de_pruebas, escenario_v3,
)


def test_feriado_obligatorio_impide_alta_sin_reserva_documento_ni_aviso(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory() as sesion:
            dia = await _proximo_lunes_habil(sesion)
        async with http as c:
            app.state.actor_vacaciones_local = 4
            feriado = {"fecha": dia.isoformat(), "descripcion": "Feriado de ensayo", "obligatorio": True}
            respuesta = await c.post(BASE + "/feriados", json=feriado)
            assert respuesta.status_code == 201, respuesta.text
            app.state.actor_vacaciones_local = 1
            saldo = BASE + "/saldos/1/resumen"
            antes = await c.get(saldo)
            assert antes.status_code == 200
            pdf = _preparar_pdf(tmp_path, "feriado")
            datos = vacaciones(dia, dia, pdf)
            respuesta = await c.post(BASE + "/solicitudes", json={**datos, "id_empleado": 1})
            assert respuesta.status_code == 409, respuesta.text
            assert (await c.get(saldo)).json() == antes.json()
            async with factory() as sesion:
                for tabla in ("solicitudes", "documentos_solicitud", "versiones",
                              "reservas_por_periodo", "correos_documentales"):
                    assert await sesion.scalar(text(f"SELECT count(*) FROM vacaciones_v3.{tabla}")) == 0, tabla

            # La misma solicitud debe poder presentarse si TH cambia el feriado a opcional.
            app.state.actor_vacaciones_local = 4
            cambio = await c.put(f"{BASE}/feriados/{dia}", json={**feriado, "obligatorio": False})
            assert cambio.status_code == 200, cambio.text
            app.state.actor_vacaciones_local = 1
            creada = await alta(c, "solicitudes", datos)
            assert creada["dias_computados"] == 1

    escenario_v3(caso)


def test_correcciones_simultaneas_conservan_una_version_y_un_aviso(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory() as sesion:
            dia = await _proximo_lunes_habil(sesion)
        original = _preparar_pdf(tmp_path, "original")
        async with http as c:
            solicitud = await alta(c, "solicitudes", vacaciones(dia, dia, original))
            documento, = solicitud["documentos"]
            url = f"{BASE}/documentos/{documento['id_documento']}"
            version = documento["id_version"]
            app.state.actor_vacaciones_local = 2
            observada = await c.post(f"{url}/versiones/{version}/intervenciones", json={
                "orden": 1, "decision": "OBSERVADA", "medio": "CHECK",
                "observacion": "Corregir PDF", "sha256_entrada": original,
            })
            assert observada.status_code == 201, observada.text
            app.state.actor_vacaciones_local = 1
            saldo = BASE + "/saldos/1/resumen"
            antes = await c.get(saldo)
            assert antes.status_code == 200
            huellas = [_preparar_pdf(tmp_path, nombre) for nombre in ("correccion A", "correccion B")]
            respuestas = await asyncio.gather(*(c.post(url + "/versiones", json={
                "id_version_observada": version, "sha256": huella,
            }) for huella in huellas))
            assert sorted(r.status_code for r in respuestas) == [201, 409]
            ganadora = next(h for h, r in zip(huellas, respuestas) if r.status_code == 201)
            detalle = await c.get(url)
            assert detalle.status_code == 200
            primera, vigente = detalle.json()["versiones"]
            assert primera["intervenciones"][0]["decision"] == "OBSERVADA"
            assert vigente["numero"] == 2 and vigente["sha256_base"] == ganadora
            assert vigente["intervenciones"] == []
            assert detalle.json()["siguiente_paso"]["actor"] == 2
            assert (await c.get(saldo)).json() == antes.json()
            async with factory() as sesion:
                avisos = (await sesion.execute(text("""
                    SELECT version, evento, destinatario, archivo FROM vacaciones_v3.correos_documentales
                    WHERE documento = :id ORDER BY id
                """), {"id": documento["id_documento"]})).all()
                assert avisos == [
                    (version, "REVISION", 2, primera["archivo_base"]),
                    (version, "OBSERVADA", 1, primera["archivo_base"]),
                    (vigente["id"], "REVISION", 2, vigente["archivo_base"]),
                ]

    escenario_v3(caso)


def test_479_minutos_mas_un_minuto_y_reintegro_a_la_fuente(escenario_v3, tmp_path):
    from datetime import timedelta
    from decimal import Decimal
    from test_postgresql_vacaciones_v3 import _ruta_permiso

    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as sesion:
            await _ruta_permiso(sesion)
            hoy = await sesion.scalar(text("SELECT (now() AT TIME ZONE 'America/Guayaquil')::date"))
        lunes = hoy - timedelta(days=hoy.weekday() + 14)
        async with http as c:
            saldo = BASE + "/saldos/1/resumen"
            resumen = BASE + "/permisos/empleados/1/resumen"
            antes = await c.get(saldo)
            assert antes.status_code == 200
            for dia, inicio, minutos in ((lunes, "08:01", 479), (lunes + timedelta(days=1), "15:59", 1)):
                app.state.actor_vacaciones_local = 1
                pdf = _preparar_pdf(tmp_path, f"permiso-{minutos}")
                permiso = await alta(c, "permisos", {
                    "desde": f"{dia}T{inicio}", "hasta": f"{dia}T16:00",
                    "motivo": "Ensayo de acumulación", "sha256_formulario": pdf,
                })
                assert permiso["minutos"] == minutos
                doc = BASE + f"/documentos/{permiso['id_documento']}"
                detalle = await c.get(doc)
                version = detalle.json()["versiones"][0]["id"]
                app.state.actor_vacaciones_local = 2
                decision = await c.post(f"{doc}/versiones/{version}/intervenciones", json={
                    "orden": 1, "decision": "CONFORME", "medio": "CHECK", "sha256_entrada": pdf,
                })
                assert decision.status_code == 201, decision.text
                app.state.actor_vacaciones_local = 4
                url = BASE + f"/permisos/{permiso['id_permiso']}"
                cierre = await c.post(url + "/cierres", json={
                    "estado_respaldo": "SIN_RESPALDO", "motivo": "Cumplido el plazo",
                })
                assert cierre.status_code == 201, cierre.text
                horas = (await c.get(resumen)).json()
                if minutos == 479:
                    assert (horas["minutos_pendientes"], horas["minutos_convertidos"]) == (479, 0)
                    assert (await c.get(saldo)).json() == antes.json()
                else:
                    assert (horas["minutos_pendientes"], horas["minutos_convertidos"]) == (0, 480)
                    cargo, = cierre.json()["cargos"]
                    assert Decimal(cargo["dias_del_cargo"]) == 1
                    despues = (await c.get(saldo)).json()
                    assert Decimal(despues["total_disponible"]) == Decimal(antes.json()["total_disponible"]) - 1
                    reverso = await c.post(f"{url}/conversiones/{cargo['id_conversion']}/reversion",
                                           json={"motivo": "Revisión de TH"})
                    assert reverso.status_code == 200, reverso.text
                    assert (await c.get(saldo)).json() == antes.json()
                    historial = (await c.get(BASE + "/ajustes/empleados/1")).json()
                    devuelto, = [fila for fila in historial if fila["tipo"] == "REINTEGRO"]
                    assert devuelto["id_saldo"] == cargo["id_saldo"]
                    assert devuelto["id_conversion"] == cargo["id_conversion"]

    escenario_v3(caso)
