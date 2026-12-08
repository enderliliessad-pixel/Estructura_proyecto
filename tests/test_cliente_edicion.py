import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import httpx
import presentar_borrador as cliente


class EdicionTest(unittest.TestCase):
    def ejecutar(self, *, permiso=False, confirmar=True, codigo=200):
        clave = "id_permiso" if permiso else "id_solicitud"
        recurso = "/permisos/7" if permiso else "/solicitudes/7"
        detalle = recurso if permiso else recurso + "/resultado"
        tipos = ["PERMISO"] if permiso else ["VACACIONES", "ANTICIPADAS"]
        dias = {"inicio": "2027-03-01", "fin": "2027-03-01"}
        datos = {"motivo": "Reprogramación"}
        if permiso:
            datos.update(desde="2027-03-01T09:00", hasta="2027-03-01T10:00",
                         sha256_formulario="0" * 64)
        else:
            datos["documentos"] = {t: dict(dias, sha256="0" * 64) for t in tipos}
        llamadas = []
        esperado = json.loads(json.dumps(datos))
        with TemporaryDirectory() as directorio:
            carpeta = Path(directorio)
            paquete = carpeta / "edicion.zip"
            with ZipFile(paquete, "w") as z:
                z.writestr("presentacion.json", json.dumps(datos))
            rutas = []
            for tipo in tipos:
                pdf = carpeta / (tipo + ".pdf")
                pdf.write_bytes(b"%PDF-" + tipo.encode())
                rutas.append(pdf)
                huella = hashlib.sha256(pdf.read_bytes()).hexdigest()
                if permiso:
                    esperado["sha256_formulario"] = huella
                else:
                    esperado["documentos"][tipo]["sha256"] = huella

            def servidor(req):
                ruta = req.url.path.removeprefix("/api/v2/vacaciones")
                llamadas.append((req.method, ruta))
                if req.method == "GET":
                    return httpx.Response(200, json={clave: 7, "id_empleado": 9004,
                        "desde": "09:00", "hasta": "10:00",
                        "fecha_inicio": "2027-02-01", "fecha_fin": "2027-02-02"})
                if req.method == "POST":
                    pdf = rutas[len(llamadas) - 2].read_bytes()
                    self.assertIn(pdf, req.read())
                    return httpx.Response(200, json={"sha256": hashlib.sha256(pdf).hexdigest()})
                self.assertEqual(json.loads(req.read()), esperado)
                return httpx.Response(codigo, json={clave: 11, "sustituye": 7})

            with httpx.Client(transport=httpx.MockTransport(servidor)) as sesion, \
                 patch.object(cliente.filedialog, "askopenfilename", side_effect=[paquete, *rutas]), \
                 patch.object(cliente.messagebox, "askyesno", return_value=confirmar), \
                 patch.object(cliente.messagebox, "showinfo") as aviso:
                if codigo == 200:
                    cliente.presentar_desde_zip(sesion, 7)
                else:
                    with self.assertRaisesRegex(ValueError, "409"):
                        cliente.presentar_desde_zip(sesion, 7)
                self.assertEqual(aviso.called, confirmar and codigo == 200)
            self.assertEqual(cliente.leer_borrador(paquete, edicion=True), datos)
            with self.assertRaises(ValueError):
                cliente.leer_borrador(paquete)
        secuencia = [("GET", detalle)]
        if confirmar:
            secuencia += [("POST", "/documentos/empleados/9004/pdf")] * len(tipos)
            secuencia.append(("PUT", recurso))
        self.assertEqual(llamadas, secuencia)

    def test_solicitud_mixta(self):
        self.ejecutar()

    def test_edicion_de_permiso_con_solo_el_formulario(self):
        self.ejecutar(permiso=True)

    def test_conflicto_sin_crear_otro_tramite(self):
        self.ejecutar(codigo=409)

    def test_cancelacion_antes_de_subir(self):
        self.ejecutar(confirmar=False)

    def test_edicion_rechaza_zip_de_alta(self):
        with TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "alta.zip"
            with ZipFile(ruta, "w") as z:
                z.writestr("presentacion.json", '{"id_empleado":9004}')
            with self.assertRaisesRegex(ValueError, "ZIP de edición"):
                cliente.leer_borrador(ruta, edicion=True)
