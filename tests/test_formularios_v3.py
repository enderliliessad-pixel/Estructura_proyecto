from datetime import timedelta
from decimal import Decimal
from io import BytesIO
import json
from zipfile import ZipFile

from docx import Document
import pytest
from sqlalchemy import text

from test_pendientes_v3 import BASE, cliente, vacaciones, retiro
from test_postgresql_vacaciones_v3 import (
    _preparar_pdf,
    _proximo_lunes_habil,
    _ruta_permiso,
    base_de_pruebas,
    escenario_v3,
)

TITULAR = {"nombres_completos": "Ana Prueba", "cedula": "0100000001"}


def leer_paquete(r):
    assert r.status_code == 200, r.text
    with ZipFile(BytesIO(r.content)) as z:
        datos = json.loads(z.read("presentacion.json"))
        textos = {}
        for n in z.namelist():
            if n.endswith(".docx"):
                doc = Document(BytesIO(z.read(n)))
                textos[n] = " ".join(
                    [p.text for p in doc.paragraphs]
                    + [c.text for t in doc.tables for row in t.rows for c in row.cells]
                )
    return datos, textos


@pytest.mark.parametrize("academica", [False, True])
def test_borrador_mixto_lectura_y_presentacion_pdf(escenario_v3, tmp_path, academica):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as s:
            lunes = await _proximo_lunes_habil(s)
            if academica:
                await s.execute(text("""
                    INSERT INTO vacaciones_v3.rutas(unidad,cargo,tipo,vigente_desde,perfil,formulario,referencia)
                    SELECT unidad,cargo,tipo,'2021-01-01','PERSONAL_ACADEMICO',
                    CASE tipo WHEN 'VACACIONES' THEN 'SOL-TH-004' ELSE 'SOL-TH-009' END,'Ensayo'
                    FROM vacaciones_v3.rutas
                """))
                await s.execute(
                    text(
                        "INSERT INTO core.empleados VALUES (5,1,'Vicerrector académico','2018-01-01')"
                    )
                )
                await s.execute(
                    text(
                        "INSERT INTO vacaciones_v3.responsables VALUES (1,'VICERRECTOR_ACADEMICO',5)"
                    )
                )
                await s.execute(text("""
                    INSERT INTO vacaciones_v3.pasos_ruta(ruta,orden,funcion,rol,firma_requerida)
                    SELECT r.id,p.orden,p.funcion::vacaciones_v3.funcion,p.rol,true FROM vacaciones_v3.rutas r
                    CROSS JOIN (VALUES (1,'ENTREGA','JEFE_INMEDIATO'),(2,'AUTORIZACION','VICERRECTOR_ACADEMICO'),
                    (3,'REVISION_TH','TH'),(4,'FIRMA','VICERRECTOR_ADMIN_FINANCIERO')) p(orden,funcion,rol)
                    WHERE r.perfil='PERSONAL_ACADEMICO'
                """))
            await s.execute(
                text("INSERT INTO vacaciones_v3.feriados VALUES (:d,'Prueba',true)"),
                {"d": lunes + timedelta(days=1)},
            )
        fin = lunes + timedelta(days=12)
        entrada = {
            "id_empleado": 1,
            "fecha_inicio": str(lunes),
            "fecha_fin": str(fin),
            "motivo": "Vacaciones",
            "permite_anticipo": True,
            "formulario": {
                **TITULAR,
                "fecha_reincorporacion": str(fin + timedelta(days=1)),
                "informe_entregado": True,
                "reemplazo": "Luis Prueba",
            },
        }
        async with http as c:
            antes = (await c.get(BASE + "/saldos/1/resumen")).json()
            app.state.actor_vacaciones_local = None
            assert (
                await c.post(BASE + "/solicitudes/borrador", json=entrada)
            ).status_code == 401
            app.state.actor_vacaciones_local = 2
            assert (
                await c.post(BASE + "/solicitudes/borrador", json=entrada)
            ).status_code == 403
            app.state.actor_vacaciones_local = 1
            body, textos = leer_paquete(
                await c.post(BASE + "/solicitudes/borrador", json=entrada)
            )
            esperado = (
                {"SOL-TH-004.docx", "SOL-TH-009.docx"}
                if academica
                else {"SOL-TH-005.docx", "SOL-TH-008.docx"}
            )
            assert set(textos) == esperado
            assert all(
                "Ana Prueba" in t and "Luis Prueba" in t and "0100000001" in t
                for t in textos.values()
            )
            assert Decimal(body["documentos"]["VACACIONES"]["dias"]) == 10
            assert Decimal(body["documentos"]["ANTICIPADAS"]["dias"]) == 2
            assert (await c.get(BASE + "/saldos/1/resumen")).json() == antes
            async with factory() as s:
                for tabla in (
                    "solicitudes",
                    "reservas_por_periodo",
                    "versiones",
                    "correos_documentales",
                    "archivos",
                ):
                    assert await s.scalar(
                        text(f"SELECT count(*) FROM vacaciones_v3.{tabla}")
                    ) == (1 if tabla == "archivos" else 0)
            for tipo, doc in body["documentos"].items():
                h = _preparar_pdf(tmp_path, tipo)
                archivo = (tmp_path / "vacaciones" / "1" / f"{h}.pdf").read_bytes()
                r = await c.post(
                    BASE + "/documentos/empleados/1/pdf",
                    files={"archivo": ("exportado.pdf", archivo, "application/pdf")},
                )
                assert r.status_code == 200, r.text
                doc["sha256"] = r.json()["sha256"]
            assert (
                await c.post(BASE + "/solicitudes", json=entrada)
            ).status_code == 422
            resultado = await c.post(BASE + "/solicitudes", json=body)
            assert resultado.status_code == 201, resultado.text
            assert len(resultado.json()["documentos"]) == 2
            async with factory() as s:
                assert (
                    await s.scalar(
                        text("SELECT count(*) FROM vacaciones_v3.correos_documentales")
                    )
                    == 2
                )

    escenario_v3(caso)


def test_borrador_permiso_y_pdf_definitivo(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as s:
            lunes = await _proximo_lunes_habil(s)
            await _ruta_permiso(s)
        datos = {
            "id_empleado": 1,
            "modalidad": "RECUPERABLE",
            "variante_documental": "HORAS_NORMAL",
            "desde": f"{lunes}T14:30",
            "hasta": f"{lunes}T16:00",
            "motivo": "Trámite personal",
            "formulario": TITULAR,
        }
        async with http as c:
            body, textos = leer_paquete(
                await c.post(BASE + "/permisos/borrador", json=datos)
            )
            assert (
                "1 h 30 min" in textos["TTHH.002.docx"]
                and "Trámite personal" in textos["TTHH.002.docx"]
            )
            assert (
                await c.post(
                    BASE + "/permisos/borrador",
                    json={**datos, "hasta": f"{lunes}T16:01"},
                )
            ).status_code == 422
            async with factory() as s:
                assert (
                    await s.scalar(text("SELECT count(*) FROM vacaciones_v3.permisos"))
                    == 0
                )
            assert (
                await c.post(
                    BASE + "/documentos/empleados/1/pdf",
                    files={"archivo": ("x.docx", b"no-pdf")},
                )
            ).status_code == 422
            h = _preparar_pdf(tmp_path, "permiso")
            body["sha256_formulario"] = h
            r = await c.post(BASE + "/permisos", json=body)
            assert r.status_code == 201, r.text
            assert r.json()["minutos"] == 90

    escenario_v3(caso)


def test_edicion_borrador_restaura_solo_su_reserva_y_detecta_desglose_cambiado(
    escenario_v3, tmp_path
):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory() as s:
            lunes = await _proximo_lunes_habil(s)
        h = _preparar_pdf(tmp_path, "normal")
        async with http as c:
            original = (
                await c.post(
                    BASE + "/solicitudes",
                    json={
                        "id_empleado": 1,
                        **vacaciones(lunes, lunes + timedelta(days=7), h),
                    },
                )
            ).json()
            datos = {
                "id_empleado": 1,
                "sustituye": original["id_solicitud"],
                "fecha_inicio": str(lunes),
                "fecha_fin": str(lunes + timedelta(days=8)),
                "motivo": "Cambio",
                "formulario": {
                    **TITULAR,
                    "fecha_reincorporacion": str(lunes + timedelta(days=9)),
                    "informe_entregado": False,
                    "reemplazo": "Luis Prueba",
                },
            }
            body, _ = leer_paquete(
                await c.post(BASE + "/solicitudes/borrador", json=datos)
            )
            assert Decimal(body["documentos"]["VACACIONES"]["dias"]) == 9
            body["documentos"]["VACACIONES"]["sha256"] = h
            r = await c.put(
                BASE + f'/solicitudes/{original["id_solicitud"]}', json=body
            )
            assert r.status_code == 200, r.text
            # Un borrador anterior ya no es editable tras la sustitución.
            assert (
                await c.post(BASE + "/solicitudes/borrador", json=datos)
            ).status_code == 409
            nueva = r.json()
            # Una previsión normal de un día cambia a mixta tras otra reserva.
            pre = {
                "id_empleado": 1,
                "fecha_inicio": str(lunes + timedelta(days=15)),
                "fecha_fin": str(lunes + timedelta(days=15)),
                "motivo": "Posterior",
                "permite_anticipo": True,
                "formulario": {
                    **TITULAR,
                    "fecha_reincorporacion": str(lunes + timedelta(days=16)),
                    "informe_entregado": True,
                    "reemplazo": "Luis Prueba",
                },
            }
            previsto, _ = leer_paquete(
                await c.post(BASE + "/solicitudes/borrador", json=pre)
            )
            consumir = {
                "id_empleado": 1,
                **vacaciones(lunes + timedelta(days=13), lunes + timedelta(days=13), h, libres=1),
            }
            assert (
                await c.post(BASE + "/solicitudes", json=consumir)
            ).status_code == 201
            previsto["documentos"]["VACACIONES"]["sha256"] = h
            r = await c.post(BASE + "/solicitudes", json=previsto)
            assert r.status_code == 409, r.text
            assert "tramos" in r.json()["detail"]

    escenario_v3(caso)


def test_edicion_permiso_coincide_con_modalidad_y_variante_del_original(escenario_v3, tmp_path):
    from test_pendientes_v3 import alta, permiso

    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory.begin() as s:
            lunes = await _proximo_lunes_habil(s)
            await _ruta_permiso(s)
        async with http as c:
            original = await alta(c, "permisos", permiso(lunes, _preparar_pdf(tmp_path, "original")))
            entrada = dict(id_empleado=1, sustituye=original["id_permiso"],
                           modalidad="RECUPERABLE", desde=f"{lunes}T11:00", hasta=f"{lunes}T12:00",
                           motivo="Cambio de horario", formulario=TITULAR)
            ruta = BASE + "/permisos/borrador"
            for cambio in ({"modalidad": "MEDICO"}, {"variante_documental": "HORAS_ANTICIPADA"}):
                assert (await c.post(ruta, json={**entrada, **cambio})).status_code == 409
            r = await c.post(ruta, json=entrada)
            assert r.status_code == 200, r.text
            with ZipFile(BytesIO(r.content)) as z:
                doc = Document(BytesIO(z.read("TTHH.002.docx")))
                assert "X" not in doc.tables[3].cell(0, 0).text
                assert "X" in doc.tables[4].cell(0, 1).text
                final = json.loads(z.read("presentacion.json"))
            final["sha256_formulario"] = _preparar_pdf(tmp_path, "nuevo")
            r = await c.put(BASE + f'/permisos/{original["id_permiso"]}', json=final)
            assert r.status_code == 200, r.text
            assert r.json()["modalidad"] == original["modalidad"] == "RECUPERABLE"
            assert r.json()["variante_documental"] == original["variante_documental"]

    escenario_v3(caso)


@pytest.mark.parametrize("editar", [False, True], ids=["alta", "sustitucion"])
def test_cambio_de_credito_a_periodo_revierte_presentacion(escenario_v3, tmp_path, editar):
    async def caso(factory):
        _, http = cliente(factory, tmp_path)
        async with factory() as s:
            dia = await _proximo_lunes_habil(s)
        async with http as c:
            origen = None
            if editar:
                peticion = {"id_empleado": 1, **vacaciones(dia, dia, _preparar_pdf(tmp_path, "anterior"))}
                r = await c.post(BASE + "/solicitudes", json=peticion)
                assert r.status_code == 201, r.text
                origen = r.json()["id_solicitud"]
            async with factory.begin() as s:
                credito = await s.scalar(text("""
                    INSERT INTO vacaciones_v3.creditos_compensatorios
                        (id_empleado, evento, fecha_evento, dias, otorgado_por)
                    VALUES (1, 'Jornada ITQ', CURRENT_DATE - 2, 1, 4) RETURNING id
                """))

            def datos(fecha):
                return dict(id_empleado=1, fecha_inicio=str(fecha), fecha_fin=str(fecha),
                            motivo="Vacaciones", formulario={**TITULAR, "informe_entregado": True,
                            "fecha_reincorporacion": str(fecha + timedelta(days=1)), "reemplazo": "Luis"})

            previa = datos(dia)
            if editar:
                previa["sustituye"] = origen
            borrador = BASE + "/solicitudes/borrador"
            final, words = leer_paquete(await c.post(borrador, json=previa))
            assert "Compensatorio del" in words["SOL-TH-005.docx"]
            fuente, = final["documentos"]["VACACIONES"]["fuentes_previstas"]
            assert fuente["id_credito"] == credito
            segunda, _ = leer_paquete(await c.post(borrador, json=datos(dia + timedelta(days=7))))
            segunda["documentos"]["VACACIONES"]["sha256"] = _preparar_pdf(tmp_path, "otra")
            assert (await c.post(BASE + "/solicitudes", json=segunda)).status_code == 201

            async def estado():
                async with factory() as s:
                    return (await s.execute(text("""
                        SELECT (SELECT count(*) FROM vacaciones_v3.solicitudes),
                               (SELECT count(*) FROM vacaciones_v3.reservas_por_periodo),
                               (SELECT count(*) FROM vacaciones_v3.versiones),
                               (SELECT count(*) FROM vacaciones_v3.correos_documentales),
                               (SELECT count(*) FROM vacaciones_v3.efectos_documento)
                    """))).one()

            antes = await estado()
            enviar = c.put if editar else c.post
            ruta = BASE + (f"/solicitudes/{origen}" if editar else "/solicitudes")
            final["documentos"]["VACACIONES"]["sha256"] = _preparar_pdf(tmp_path, "primera")
            r = await enviar(ruta, json=final)
            assert r.status_code == 409 and r.json()["detail"]["tipo"] == "VACACIONES"
            assert await estado() == antes
            if editar:
                resultado = (await c.get(ruta + "/resultado")).json()
                assert resultado["tramos"][0]["efecto"] == "PENDIENTE"
            del final["documentos"]["VACACIONES"]["fuentes_previstas"]
            assert (await enviar(ruta, json=final)).status_code == 422
            actual, words = leer_paquete(await c.post(borrador, json=previa))
            assert "Compensatorio del" not in words["SOL-TH-005.docx"]
            actual["documentos"]["VACACIONES"]["sha256"] = _preparar_pdf(tmp_path, "actualizada")
            r = await enviar(ruta, json=actual)
            assert r.status_code == (200 if editar else 201), r.text
            assert r.json()["documentos"][0]["reservas"][0]["id_saldo"] is not None

    escenario_v3(caso)


def solicitud_borrador(inicio, cantidad, **cambios):
    fin = inicio + timedelta(days=cantidad - 1)
    return {
        "id_empleado": 1, "fecha_inicio": str(inicio), "fecha_fin": str(fin),
        "motivo": "Descanso", "permite_anticipo": True,
        "formulario": {**TITULAR, "fecha_reincorporacion": str(fin + timedelta(days=1)),
                       "informe_entregado": True, "reemplazo": "Luis"}, **cambios,
    }


@pytest.mark.parametrize("otra_reserva", [0, 1])
def test_editar_con_menor_cupo_respeta_otras_reservas(escenario_v3, tmp_path, otra_reserva):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        app.state.actor_vacaciones_local = 4
        async with factory() as s:
            lunes = await _proximo_lunes_habil(s)
        async with http as c:
            ruta = BASE + "/solicitudes"
            normal = vacaciones(lunes, lunes + timedelta(days=9), _preparar_pdf(tmp_path,"normal"))
            assert (await c.post(ruta, json={"id_empleado": 1, **normal})).status_code == 201

            async def alta(inicio, cantidad, etiqueta):
                cuerpo, _ = leer_paquete(await c.post(ruta + "/borrador", json=solicitud_borrador(
                    inicio, cantidad, cupo_redondeado_th=8)))
                cuerpo["documentos"]["ANTICIPADAS"]["sha256"] = _preparar_pdf(tmp_path, etiqueta)
                r = await c.post(ruta, json=cuerpo)
                assert r.status_code == 201, r.text
                return r.json()["id_solicitud"]

            if otra_reserva:
                await alta(lunes + timedelta(days=12), 1, "otra")
            inicio = lunes + timedelta(days=21)
            id_solicitud = await alta(inicio, 8-otra_reserva, "original")
            antes = (await c.get(BASE + "/saldos/1/resumen")).json()
            cambios = {"cupo_redondeado_th": 7, "sustituye": id_solicitud}
            r = await c.post(ruta + "/borrador", json=solicitud_borrador(inicio, 8-otra_reserva, **cambios))
            assert r.status_code == 409
            cuerpo, _ = leer_paquete(await c.post(ruta + "/borrador", json=solicitud_borrador(
                inicio, 7-otra_reserva, **cambios)))
            assert (await c.get(BASE + "/saldos/1/resumen")).json() == antes
            cuerpo["documentos"]["ANTICIPADAS"]["sha256"] = _preparar_pdf(tmp_path, "editada")
            r = await c.put(f"{ruta}/{id_solicitud}", json=cuerpo)
            assert r.status_code == 200, r.text
            assert Decimal(r.json()["documentos"][0]["reservas"][0]["dias"]) == 7-otra_reserva
            assert Decimal((await c.get(BASE + "/saldos/1/resumen")).json()["total_reservado_anticipo"]) == 7

    escenario_v3(caso)


def test_fraccion_exacta_en_word_json_y_reserva(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        app.state.actor_vacaciones_local = 4
        fraccion = "0.333333333333333333333333333333333333"
        async with factory.begin() as s:
            dia = await _proximo_lunes_habil(s)
            await s.execute(text("""
                INSERT INTO vacaciones_v3.creditos_compensatorios
                    (id_empleado,evento,fecha_evento,dias,otorgado_por)
                VALUES (1,'Evento de prueba',CURRENT_DATE-2,:dias,4)
            """), {"dias": Decimal(fraccion)})
        async with http as c:
            cupo = "7.51234567890123456789"
            ruta = BASE + "/solicitudes"
            cuerpo, words = leer_paquete(await c.post(ruta + "/borrador", json=solicitud_borrador(
                dia, 11, cupo_redondeado_th=cupo)))
            assert cuerpo["cupo_redondeado_th"] == cupo
            normal = cuerpo["documentos"]["VACACIONES"]
            assert normal["fraccion_fin"] == fraccion
            assert "10" + fraccion[1:].replace(".", ",") in words["SOL-TH-005.docx"]
            for tipo, tramo in cuerpo["documentos"].items():
                tramo["sha256"] = _preparar_pdf(tmp_path, tipo)
            r = await c.post(ruta, json=cuerpo)
            assert r.status_code == 201, r.text
            assert Decimal(r.json()["cupo_redondeado_th"]) == Decimal(cupo)
            for tramo in r.json()["documentos"]:
                assert Decimal(tramo["dias"]) == Decimal(cuerpo["documentos"][tramo["tipo"]]["dias"])
    escenario_v3(caso)
