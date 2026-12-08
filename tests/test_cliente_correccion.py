import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import presentar_borrador as cliente


class CorreccionTest(unittest.TestCase):
    def probar(self, caso):
        orden = []
        with TemporaryDirectory() as directorio:
            pdf = Path(directorio) / "corregido.pdf"
            pdf.write_bytes(b"%PDF- prueba")
            def servidor(req):
                orden.append((req.method, req.url.path.removeprefix("/api/v2/vacaciones")))
                if req.method == "GET":
                    decisiones = [] if caso == "sin observacion" else [
                        {"decision": "OBSERVADA", "observacion": "Corregir reemplazo"}]
                    return httpx.Response(200, json={"tipo": "ANTICIPADAS", "id_empleado": 9004,
                        "efecto": "PENDIENTE", "decision_documental": None,
                        "versiones": [{"id": 19, "numero": 2, "intervenciones": decisiones}]})
                if req.url.path.endswith("/pdf"):
                    self.assertIn(pdf.read_bytes(), req.read())
                    return httpx.Response(403 if caso == "sin permiso" else 200, json={
                        "id_documento": 3, "id_version": 19, "sha256": "a"*64})
                self.assertEqual(json.loads(req.read()), {"id_version_observada": 19, "sha256": "a"*64})
                return httpx.Response(409 if caso == "desactualizada" else 201,
                                      json={"versiones": [{"id": 27, "numero": 3}]})
            sesion = httpx.Client(transport=httpx.MockTransport(servidor))
            with patch.object(cliente.httpx, "Client", return_value=sesion), \
                 patch.object(cliente.filedialog, "askopenfilename", return_value=str(pdf)), \
                 patch.object(cliente.messagebox, "askyesno", return_value=caso != "cancelar"), \
                 patch.object(cliente.messagebox, "showinfo") as aviso:
                if caso in ("sin observacion", "sin permiso", "desactualizada"):
                    with self.assertRaises(ValueError):
                        cliente.corregir_documento(3)
                else:
                    cliente.corregir_documento(3)
                self.assertEqual(aviso.called, caso == "correcta")
        esperadas = [("GET", "/documentos/3")]
        if caso not in ("cancelar", "sin observacion"):
            esperadas.append(("POST", "/documentos/3/versiones/19/pdf"))
        if caso in ("correcta", "desactualizada"):
            esperadas.append(("POST", "/documentos/3/versiones"))
        self.assertEqual(orden, esperadas)

    def test_correccion(self):
        self.probar("correcta")

    def test_cancelada(self):
        self.probar("cancelar")

    def test_sin_observacion(self):
        self.probar("sin observacion")

    def test_sin_permiso(self):
        self.probar("sin permiso")

    def test_version_desactualizada(self):
        self.probar("desactualizada")
