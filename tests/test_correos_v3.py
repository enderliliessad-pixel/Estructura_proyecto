from hashlib import sha256
from email.parser import BytesParser
from email.policy import default

from sqlalchemy import text
from app.modules.vacaciones.correos.gmail import CorreoConfig
from app.modules.vacaciones.correos.tareas import procesar_uno
from test_pendientes_v3 import BASE, alta, cliente, vacaciones
from test_postgresql_vacaciones_v3 import _proximo_lunes_habil, _preparar_pdf, base_de_pruebas, escenario_v3


def test_avisos_con_pdf_reintento_observacion_correccion_y_rechazo(escenario_v3, tmp_path):
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory() as sesion:
            engine = sesion.bind
            dia = await _proximo_lunes_habil(sesion)
        config = CorreoConfig(correo_remitente="emisor@example.org", correo_responsable_prueba="revisor@example.org",
                              correo_titular_prueba="titular@example.org")
        recibidos = []
        def receptor(m, config):
            recibidos.append(BytesParser(policy=default).parsebytes(m.as_bytes()))
            return str(len(recibidos))
        async def recibir(para, h):
            assert await procesar_uno(engine, config, app.state.lector_pdf, receptor)
            correo = recibidos[-1]
            assert correo["To"] == para and correo["From"] == config.correo_remitente
            pdf, = correo.iter_attachments()
            assert sha256(pdf.get_payload(decode=True)).hexdigest() == h
            assert not await procesar_uno(engine, config, app.state.lector_pdf, receptor)
        def fallo(*args):
            raise TimeoutError()
        async with http as c:
            huella = _preparar_pdf(tmp_path,"original")
            doc = (await alta(c,"solicitudes",vacaciones(dia,dia,huella)))["documentos"][0]
            base = BASE + f'/documentos/{doc["id_documento"]}/versiones'
            version = doc["id_version"]
            assert await procesar_uno(engine, config, app.state.lector_pdf, fallo)
            async with engine.begin() as conn:
                intentos = await conn.scalar(text("SELECT intentos FROM vacaciones_v3.correos_documentales"))
                assert intentos == 1
                await conn.execute(text("UPDATE vacaciones_v3.correos_documentales SET disponible_en=now()"))
            await recibir(config.correo_responsable_prueba,huella)
            app.state.actor_vacaciones_local = 2
            accion = {"orden":1,"decision":"OBSERVADA","medio":"CHECK","observacion":"Corregir","sha256_entrada":huella}
            assert (await c.post(f"{base}/{version}/intervenciones",json=accion)).status_code == 201
            await recibir(config.correo_titular_prueba,huella)
            nueva = _preparar_pdf(tmp_path,"corregido")
            app.state.actor_vacaciones_local = 1
            r = await c.post(base,json={"id_version_observada":version,"sha256":nueva})
            assert r.status_code == 201
            await recibir(config.correo_responsable_prueba,nueva)
            version = r.json()["versiones"][-1]["id"]
            app.state.actor_vacaciones_local = 2
            assert (await c.post(f"{base}/{version}/intervenciones",json={
                **accion,"decision":"RECHAZADA","sha256_entrada":nueva})).status_code == 201
            await recibir(config.correo_titular_prueba,nueva)
    escenario_v3(caso)


def test_worker_redis_entrega_adjunto_a_receptor_local(escenario_v3, tmp_path, monkeypatch):
    import asyncio
    import base64
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import json
    import os
    from threading import Thread
    import pytest
    from celery.contrib.testing.worker import start_worker
    from google.oauth2.credentials import Credentials
    from app.modules.vacaciones.correos import gmail, tareas

    broker = os.getenv("VACACIONES_TEST_REDIS_URL")
    if not broker:
        pytest.skip("Requiere Redis de ensayo en VACACIONES_TEST_REDIS_URL.")
    recibidos = []
    class Receptor(BaseHTTPRequestHandler):
        def do_POST(self):
            datos = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            recibidos.append(BytesParser(policy=default).parsebytes(base64.urlsafe_b64decode(datos["raw"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"id":"gmail-simulado"}')

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Receptor)
    hilo = Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    original = gmail.AuthorizedSession.post
    def post_local(cliente, url, **kwargs):
        assert url == "https://gmail.googleapis.com/gmail/v1/users/remitente%40example.org/messages/send"
        return original(cliente, f"http://127.0.0.1:{servidor.server_port}/send", **kwargs)
    monkeypatch.setattr(gmail.AuthorizedSession, "post", post_local)
    monkeypatch.setattr(Credentials, "from_authorized_user_file", lambda *a: Credentials(token="prueba"))
    monkeypatch.setenv("CORREO_PRUEBAS_ACTIVO", "true")
    monkeypatch.setenv("CORREO_REMITENTE", "remitente@example.org")
    monkeypatch.setenv("CORREO_TITULAR_PRUEBA", "empleado@example.org")
    monkeypatch.setenv("CORREO_RESPONSABLE_PRUEBA", "responsable@example.org")
    monkeypatch.setenv("GMAIL_TOKEN", str(tmp_path/"token-simulado"))
    monkeypatch.setenv("DIRECTORIO_PDF_VACACIONES", str(tmp_path))
    monkeypatch.setattr(tareas.app.conf,"broker_url", broker)
    async def caso(factory):
        from app.core.config import Configuracion
        async with factory() as s:
            url = s.bind.url
            dia = await _proximo_lunes_habil(s)
        db = Configuracion(db_host=url.host, db_port=url.port, db_user=url.username,
                           db_password=url.password or "", db_name=url.database)
        monkeypatch.setattr(tareas, "obtener_configuracion", lambda: db)
        app, http = cliente(factory, tmp_path)
        huella = _preparar_pdf(tmp_path, "prueba-worker")
        async with http as c:
            await alta(c, "solicitudes", vacaciones(dia,dia,huella))
        with start_worker(tareas.app, pool="solo", perform_ping_check=False):
            tareas.procesar.delay()
            for _ in range(100):
                async with factory() as s:
                    if await s.scalar(text("SELECT id_gmail FROM vacaciones_v3.correos_documentales")):
                        break
                await asyncio.sleep(0.1)
            else:
                pytest.fail("El worker no registró la aceptación.")
        assert len(recibidos) == 1 and recibidos[0]["To"] == "responsable@example.org"
        adjunto, = recibidos[0].iter_attachments()
        assert sha256(adjunto.get_payload(decode=True)).hexdigest() == huella
    try:
        escenario_v3(caso)
    finally:
        servidor.shutdown()
        servidor.server_close()
        hilo.join()
