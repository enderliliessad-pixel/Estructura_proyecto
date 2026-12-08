"""Evidencia del PDF presentado por el responsable del paso."""
from pathlib import Path

from asn1crypto import crl, pem
from pydantic_settings import BaseSettings, SettingsConfigDict
from pyhanko.keys import load_certs_from_pemder
from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.diff_analysis import DEFAULT_DIFF_POLICY, DiffResult, ModificationLevel
from pyhanko.sign.validation import validate_pdf_signature
from pyhanko.sign.validation.status import SignatureCoverageLevel
from pyhanko_certvalidator import ValidationContext
from starlette.concurrency import run_in_threadpool

from app.core.config import ruta_env
from .firmas import EvidenciaFirma, FirmaInvalida


class ConfigFirma(BaseSettings):
    model_config = SettingsConfigDict(env_file=ruta_env, extra="ignore")
    firmas_ca_pem: Path | None = None
    firmas_crl_pem: Path | None = None

    def contexto(self):
        if self.firmas_ca_pem is None:
            raise OSError("Configure FIRMAS_CA_PEM con las raíces de confianza.")
        try:
            raices = list(load_certs_from_pemder([self.firmas_ca_pem]))
            listas = []
            if self.firmas_crl_pem:
                for _, _, der in pem.unarmor(self.firmas_crl_pem.read_bytes(), multiple=True):
                    listas.append(crl.CertificateList.load(der))
                if not listas:
                    raise ValueError("Archivo de revocaciones vacío.")
            if not raices:
                raise ValueError("Archivo de autoridades vacío.")
            return ValidationContext(trust_roots=raices, crls=listas, allow_fetching=False,
                                     revocation_mode="hard-fail")
        except (ValueError, TypeError, OSError) as error:
            raise OSError("Revise los certificados públicos y las listas de revocación.") from error


def comprobar_firma(original, firmado, contexto):
    # Una firma incremental conserva todos los bytes que recibió el responsable.
    for bloque in iter(lambda: original.read(65536), b""):
        if firmado.read(len(bloque)) != bloque:
            raise FirmaInvalida("El PDF no continúa el archivo vigente.")
    original.seek(0)
    firmado.seek(0)
    previo = PdfFileReader(original)
    nuevo = PdfFileReader(firmado)
    base = previo.xrefs.total_revisions - 1
    if (nuevo.xrefs.total_revisions != base + 2 or
            previo.xrefs.get_startxref_for_revision(base) != nuevo.xrefs.get_startxref_for_revision(base)):
        raise FirmaInvalida("Se esperaba una revisión incremental de firma.")
    anteriores = previo.embedded_signatures
    firmas = nuevo.embedded_signatures
    if len(firmas) != len(anteriores) + 1:
        raise FirmaInvalida("Se requiere una firma nueva.")
    for antes, despues in zip(anteriores, firmas):
        if antes.pkcs7_content != despues.pkcs7_content or antes.byte_range != despues.byte_range:
            raise FirmaInvalida("Se alteró una firma previa.")
        despues.compute_integrity_info()
        if not despues.summarise_integrity_info()["docmdp_ok"]:
            raise FirmaInvalida("La modificación infringe una firma anterior.")
    firma = firmas[-1]
    if firma.sig_object_type != "/Sig" or firma.signed_revision != base + 1:
        raise FirmaInvalida("La revisión final requiere una firma de aprobación.")
    historico = nuevo.get_historical_resolver(base)
    if "/AcroForm" not in historico.root:
        # Un PDF exportado desde Word puede recibir su primer campo de firma.
        # Normalizar solo la vista histórica en memoria para el análisis de diferencias.
        inicial = generic.DictionaryObject({generic.pdf_name("/Fields"): generic.ArrayObject()})
        flags = nuevo.root["/AcroForm"].get("/SigFlags")
        if flags is not None:
            if type(flags) is not generic.NumberObject or flags not in (1, 3):
                raise FirmaInvalida("Indicadores de firma inválidos.")
            inicial[generic.pdf_name("/SigFlags")] = flags
        historico.root[generic.pdf_name("/AcroForm")] = inicial
    cambios = DEFAULT_DIFF_POLICY.review_file(nuevo, historico)
    if (not isinstance(cambios, DiffResult) or cambios.modification_level != ModificationLevel.FORM_FILLING
            or cambios.changed_form_fields != {firma.field_name}):
        raise FirmaInvalida("La revisión contiene cambios adicionales a la firma.")
    estado = validate_pdf_signature(firma, signer_validation_context=contexto, ts_validation_context=contexto)
    if not estado.bottom_line or estado.coverage != SignatureCoverageLevel.ENTIRE_FILE:
        raise FirmaInvalida("Firma, integridad o confianza insuficiente.")
    return "Firma electrónica comprobada; certificado SHA-256 " + firma.signer_cert.sha256.hex() + "; identidad sin cotejo con Core."


class VerificadorPDF:
    async def verificar(self, evidencia: EvidenciaFirma, lector) -> str:
        return await run_in_threadpool(self._verificar, evidencia, lector)

    def _verificar(self, evidencia, lector):
        with lector.abrir(evidencia.salida.clave) as firmado:
            if evidencia.medio == "AUTOGRAFA_ESCANEADA":
                try:
                    if PdfFileReader(firmado).root["/Pages"]["/Count"] < 1:
                        raise ValueError("El escaneo carece de páginas.")
                except Exception as error:
                    raise FirmaInvalida("PDF escaneado ilegible.") from error
                return "PDF recibido como firma física escaneada; revisión documental del responsable."
            contexto = ConfigFirma().contexto()
            with lector.abrir(evidencia.entrada.clave) as original:
                try:
                    return comprobar_firma(original, firmado, contexto)
                except (FirmaInvalida, OSError):
                    raise
                except Exception as error:
                    # El parser, CMS y el validador pueden rechazar evidencia malformada.
                    raise FirmaInvalida("PDF firmado ilegible o evidencia inválida.") from error
