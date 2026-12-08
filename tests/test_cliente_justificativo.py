import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import presentar_borrador as cliente


class JustificativoTest(unittest.TestCase):
    def ejecutar(self, estado=200, confirmar=True):
        llamadas = []
        huella = "b" * 64

        def servidor(req):
            llamadas.append((req.method, req.url.path.removeprefix("/api/v2/vacaciones")))
            if req.method == "GET":
                return httpx.Response(200, json={"id_empleado": 9004, "modalidad": "MEDICO",
                                                 "desde": "09:00", "hasta": "10:00"})
            if req.url.path.endswith("/pdf"):
                self.assertIn(b"%PDF-certificado", req.read())
                return httpx.Response(estado, json={"sha256": huella})
            self.assertEqual(json.loads(req.read()), {"sha256": huella})
            return httpx.Response(200, json={"respaldos": [{"sha256": huella, "id_archivo": 21}]})

        with TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "certificado.pdf"
            archivo.write_bytes(b"%PDF-certificado")
            sesion = httpx.Client(transport=httpx.MockTransport(servidor))
            with patch.object(cliente.httpx, "Client", return_value=sesion), \
                 patch.object(cliente.filedialog, "askopenfilename", return_value=str(archivo)), \
                 patch.object(cliente.messagebox, "askyesno", return_value=confirmar), \
                 patch.object(cliente.messagebox, "showinfo") as aviso:
                if estado == 200:
                    cliente.adjuntar_justificativo(8)
                else:
                    with self.assertRaisesRegex(ValueError, str(estado)):
                        cliente.adjuntar_justificativo(8)
                self.assertEqual(aviso.called, confirmar and estado == 200)
        return llamadas

    def test_adjunta_solo_al_permiso_elegido(self):
        self.assertEqual(self.ejecutar(), [
            ("GET", "/permisos/8"), ("POST", "/documentos/empleados/9004/pdf"),
            ("POST", "/permisos/8/respaldos")])

    def test_cancelar_no_carga_el_pdf(self):
        self.assertEqual(self.ejecutar(confirmar=False), [("GET", "/permisos/8")])

    def test_carga_rechazada_no_registra_respaldo(self):
        self.assertEqual(self.ejecutar(403), [
            ("GET", "/permisos/8"), ("POST", "/documentos/empleados/9004/pdf")])
