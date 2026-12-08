from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import signers
from pypdf import PdfWriter

from app.modules.vacaciones.documentos.firmas import FirmaInvalida
from app.modules.vacaciones.documentos.verificacion_pdf import ConfigFirma, comprobar_firma
from test_pendientes_v3 import BASE, alta, cliente, vacaciones
from test_postgresql_vacaciones_v3 import _proximo_lunes_habil, base_de_pruebas, escenario_v3


def documento(ancho=100):
    pdf = PdfWriter()
    pdf.add_blank_page(width=ancho, height=100)
    archivo = BytesIO()
    pdf.write(archivo)
    return archivo.getvalue()


@pytest.fixture
def credencial(tmp_path, monkeypatch):
    def emitir(nombre, clave, autoridad=None):
        sujeto = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, nombre)])
        ca, publicador = autoridad or (None, clave)
        hoy = datetime.now(timezone.utc)
        return (x509.CertificateBuilder().subject_name(sujeto)
                .issuer_name(ca.subject if ca else sujeto).public_key(clave.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(hoy - timedelta(days=1))
                .not_valid_after(hoy + timedelta(days=30))
                .add_extension(x509.BasicConstraints(ca=ca is None, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(True, True, False, False, False, ca is None,
                                             ca is None, False, False), critical=True)
                .sign(publicador, hashes.SHA256()))
    raiz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca = emitir("CA de ensayo", raiz)
    archivo = tmp_path / "raiz.pem"
    archivo.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setenv("FIRMAS_CA_PEM", str(archivo))
    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    certificado = emitir("Firmante de ensayo sin identidad Core", clave, (ca, raiz))
    datos = pkcs12.serialize_key_and_certificates(b"prueba", clave, certificado, [ca],
                                                  serialization.NoEncryption())
    return signers.SimpleSigner.load_pkcs12_data(datos, [])


def firmar(pdf, credencial, campo):
    escritor = IncrementalPdfFileWriter(BytesIO(pdf))
    return signers.sign_pdf(escritor, signers.PdfSignatureMetadata(field_name=campo),
                            signer=credencial).getvalue()


def test_continuidad_y_confianza(credencial):
    base = documento()
    primera = firmar(base, credencial, "Primera")
    segunda = firmar(primera, credencial, "Segunda")
    def validar(antes, despues):
        return comprobar_firma(BytesIO(antes), BytesIO(despues), ConfigFirma().contexto())
    assert "sin cotejo" in validar(base, primera)
    assert "sin cotejo" in validar(primera, segunda)
    for anterior, salida in [(base, base), (base, segunda), (documento(150), primera),
                             (primera, segunda + b"texto posterior")]:
        with pytest.raises(FirmaInvalida):
            validar(anterior, salida)
    from pyhanko.pdf_utils.reader import PdfFileReader
    firma = PdfFileReader(BytesIO(primera)).embedded_signatures[-1]
    valor = firma.signer_info["signature"].native.hex().encode()
    inicio = primera.lower().index(valor, len(base))
    alterado = primera[:inicio] + (b"0" if primera[inicio:inicio+1] != b"0" else b"1") + primera[inicio+1:]
    with pytest.raises(FirmaInvalida):
        validar(base, alterado)
    from pyhanko_certvalidator import ValidationContext
    with pytest.raises(FirmaInvalida):
        comprobar_firma(BytesIO(base), BytesIO(primera), ValidationContext(trust_roots=[]))


def test_intervenciones_con_ambos_medios(credencial, escenario_v3, tmp_path):
    original = documento()
    firmado = firmar(original, credencial, "Jefe")
    async def caso(factory):
        app, http = cliente(factory, tmp_path)
        async with factory() as s:
            dia = await _proximo_lunes_habil(s)
        async with http as c:
            h = app.state.lector_pdf.guardar(1, original).huella.hex()
            d = (await alta(c, "solicitudes", vacaciones(dia, dia, h)))["documentos"][0]
            url = BASE + f'/documentos/{d["id_documento"]}/versiones/{d["id_version"]}'
            app.state.actor_vacaciones_local = 2
            cuerpo = dict(orden=1, decision="CONFORME", medio="ELECTRONICA", sha256_entrada=h,
                          sha256_salida=h, entrega_verificada=True)
            for contenido, codigo in [(original, 422), (firmado + b"alterado", 422), (firmado, 201)]:
                carga = await c.post(url + "/pdf", files={"archivo": ("salida.pdf", contenido)})
                assert carga.status_code == 200, carga.text
                cuerpo["sha256_salida"] = carga.json()["sha256"]
                respuesta = await c.post(url + "/intervenciones", json=cuerpo)
                assert respuesta.status_code == codigo, respuesta.text
            siguiente = respuesta.json()["siguiente_paso"]
            app.state.actor_vacaciones_local = siguiente["actor"]
            escaneo = await c.post(url + "/pdf", files={"archivo": ("escaneo.pdf", documento(110))})
            datos = dict(orden=siguiente["orden"], decision="CONFORME", medio="AUTOGRAFA_ESCANEADA",
                         sha256_entrada=cuerpo["sha256_salida"], sha256_salida=escaneo.json()["sha256"])
            resultado = await c.post(url + "/intervenciones", json=datos)
            assert resultado.status_code == 201, resultado.text
            pasos = resultado.json()["versiones"][-1]["intervenciones"]
            assert [p["medio"] for p in pasos] == ["ELECTRONICA", "AUTOGRAFA_ESCANEADA"]
    escenario_v3(caso)
