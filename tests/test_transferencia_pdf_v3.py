from datetime import timedelta
from hashlib import sha256

from test_pendientes_v3 import BASE, alta, cliente, vacaciones
from test_postgresql_vacaciones_v3 import _preparar_pdf, _proximo_lunes_habil, base_de_pruebas, escenario_v3


def test_pdf_privado_observacion_correccion_e_historial(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory() as s:
            dia = await _proximo_lunes_habil(s)
        async with http as c:
            huella = _preparar_pdf(tmp_path, "original")
            original = await alta(c, "solicitudes", vacaciones(dia, dia, huella))
            d = original["documentos"][0]
            base = BASE + f'/documentos/{d["id_documento"]}'
            version = base + f'/versiones/{d["id_version"]}'
            pdf = version + "/pdf"
            salida = b"%PDF-1.7\nejemplar corregido"
            archivo = {"archivo": ("correccion.pdf", salida, "application/pdf")}
            for actor, codigo in [(None, 401), (999, 404), (1, 200), (4, 200), (2, 200)]:
                app.state.actor_vacaciones_local = actor
                r = await c.get(pdf)
                assert r.status_code == codigo
                if codigo == 200:
                    assert sha256(r.content).hexdigest() == huella
                    assert r.headers["content-type"] == "application/pdf"
                else:
                    assert (await c.post(pdf, files=archivo)).status_code == codigo
            assert (await c.get(pdf, params={"id_archivo": 99999})).status_code == 404
            assert (await c.get(base + "/versiones/99999/pdf")).status_code == 404
            app.state.actor_vacaciones_local = 1
            assert (await c.post(pdf, files=archivo)).status_code == 403
            app.state.actor_vacaciones_local = 2
            assert (await c.post(pdf, files={"archivo": ("x.pdf", b"invalido")})).status_code == 422
            assert (await c.post(pdf, files=archivo)).status_code == 200
            r = await c.post(version + "/intervenciones", json={"orden": 1, "decision": "OBSERVADA",
                             "medio": "CHECK", "sha256_entrada": huella, "observacion": "Corregir"})
            assert r.status_code == 201, r.text
            assert (await c.post(pdf, files=archivo)).status_code == 403
            app.state.actor_vacaciones_local = 1
            r = await c.post(pdf, files=archivo)
            assert r.status_code == 200
            h = r.json()["sha256"]
            assert h == sha256(salida).hexdigest()
            nueva = await c.post(base + "/versiones", json={"id_version_observada": d["id_version"], "sha256": h})
            assert nueva.status_code == 201, nueva.text
            nueva_version = nueva.json()["versiones"][-1]
            pdf_nuevo = base + f'/versiones/{nueva_version["id"]}/pdf'
            assert (await c.get(pdf_nuevo)).content == salida
            assert (await c.get(pdf, params={"id_archivo": nueva_version["archivo_base"]})).status_code == 404
            assert sha256((await c.get(pdf)).content).hexdigest() == huella
            assert (await c.post(pdf, files=archivo)).status_code == 409
            (tmp_path / "vacaciones" / "1" / f"{h}.pdf").write_bytes(b"%PDF-alterado")
            assert (await c.get(pdf_nuevo)).status_code == 409
    escenario_v3(caso)


def test_descarga_de_pdf_presentado_por_el_titular(escenario_v3, tmp_path):
    async def caso(factory):
        _, http = cliente(factory, tmp_path)
        async with factory() as s:
            dia = await _proximo_lunes_habil(s)
        async with http as c:
            h = _preparar_pdf(tmp_path, "pdf-exportado-manualmente")
            d = (await alta(c, "solicitudes", vacaciones(dia, dia, h)))["documentos"][0]
            r = await c.get(BASE + f'/documentos/{d["id_documento"]}/versiones/{d["id_version"]}/pdf')
            assert r.status_code == 200 and r.content.startswith(b"%PDF-")
            assert sha256(r.content).hexdigest() == d["sha256"]
    escenario_v3(caso)
