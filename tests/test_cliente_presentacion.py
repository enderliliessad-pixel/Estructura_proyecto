import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import httpx
from presentar_borrador import leer_borrador, presentar


class PresentacionTest(unittest.TestCase):
    def probar(self, tipos, fallo=None):
        permiso = tipos == ["PERMISO"]
        base = {"id_empleado": 9004, "motivo": "Prueba"}
        if permiso:
            base.update(modalidad="MEDICO", sha256_formulario="0" * 64)
        else:
            base["documentos"] = {t: {"sha256": "0" * 64, "dias": "2",
                                      "fuentes_previstas": [{"id_saldo": 12}]} for t in tipos}
        llamadas = []
        esperado = json.loads(json.dumps(base))
        with TemporaryDirectory() as d:
            carpeta = Path(d)
            paquete = carpeta / "borrador.zip"
            with ZipFile(paquete, "w") as z:
                z.writestr("presentacion.json", json.dumps(base))
            archivos = {}
            for tipo in tipos:
                ruta = carpeta / (tipo + ".pdf")
                ruta.write_bytes(b"%PDF-" + tipo.encode())
                archivos[tipo] = ruta

            def servidor(req):
                llamadas.append(req.url.path)
                if req.url.path.endswith("/pdf"):
                    self.assertTrue(req.url.path.endswith("/empleados/9004/pdf"))
                    tipo = tipos[len(llamadas) - 1]
                    pdf = archivos[tipo].read_bytes()
                    self.assertIn(pdf, req.read())
                    if fallo and len(llamadas) == 2:
                        return httpx.Response(422, json={"detail": "PDF inválido"})
                    huella = hashlib.sha256(pdf).hexdigest()
                    if permiso:
                        esperado["sha256_formulario"] = huella
                    else:
                        esperado["documentos"][tipo]["sha256"] = huella
                    return httpx.Response(200, json={"sha256": huella})
                self.assertEqual(json.loads(req.read()), esperado)
                self.assertTrue(req.url.path.endswith("/permisos" if permiso else "/solicitudes"))
                return httpx.Response(201, json={"id": 2})

            with httpx.Client(transport=httpx.MockTransport(servidor)) as sesion:
                if fallo:
                    with self.assertRaisesRegex(ValueError, "422"):
                        presentar(sesion, leer_borrador(paquete), archivos)
                    self.assertEqual(len(llamadas), 2)
                else:
                    self.assertEqual(presentar(sesion, leer_borrador(paquete), archivos), {"id": 2})
                    self.assertEqual(len(llamadas), len(tipos) + 1)
            self.assertEqual(leer_borrador(paquete), base)

    def test_normal(self):
        self.probar(["VACACIONES"])

    def test_anticipada(self):
        self.probar(["ANTICIPADAS"])

    def test_mixta(self):
        self.probar(["VACACIONES", "ANTICIPADAS"])

    def test_permiso(self):
        self.probar(["PERMISO"])

    def test_segundo_pdf_rechazado_impide_presentacion(self):
        self.probar(["VACACIONES", "ANTICIPADAS"], fallo=True)
