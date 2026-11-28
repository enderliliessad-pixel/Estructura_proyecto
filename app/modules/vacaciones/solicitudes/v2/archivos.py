from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO, Protocol

from fastapi import HTTPException, Request


class LectorPDF(Protocol):
    """Abre una versión inmutable ya preparada en el almacén privado."""
    def abrir(self, clave: str) -> BinaryIO: ...


class DirectorioPDF:
    def __init__(self, raiz: Path):
        self.raiz = raiz

    def abrir(self, clave: str) -> BinaryIO:
        raiz = self.raiz.resolve()
        ruta = (raiz / clave).resolve()
        if not ruta.is_relative_to(raiz):
            raise OSError("Clave fuera del directorio privado.")
        return ruta.open("rb")


def obtener_lector_pdf(request: Request) -> LectorPDF:
    lector = getattr(request.app.state, "lector_pdf", None)
    if lector is None:
        raise HTTPException(503, "Falta conectar el almacenamiento privado de formularios.")
    return lector


@dataclass(frozen=True)
class PDFVerificado:
    clave: str
    huella: bytes


def verificar_pdf(lector: LectorPDF, empleado: int, huella: str) -> PDFVerificado:
    # La clave se construye con el titular y una huella validada. El cliente no envía rutas.
    clave = f"vacaciones/{empleado}/{huella}.pdf"
    return verificar_pdf_por_clave(lector, clave, huella)


def verificar_pdf_por_clave(lector: LectorPDF, clave: str, huella: str) -> PDFVerificado:
    calculado = sha256()
    try:
        with lector.abrir(clave) as archivo:
            cabecera = archivo.read(5)
            if cabecera != b"%PDF-":
                raise HTTPException(422, "El formulario carece de cabecera PDF.")
            calculado.update(cabecera)
            while bloque := archivo.read(65536):
                calculado.update(bloque)
    except FileNotFoundError:
        raise HTTPException(422, "No se encontró el PDF indicado para ese empleado.") from None
    except OSError as error:
        raise HTTPException(503, "No se pudo leer el almacén de formularios.") from error
    if calculado.hexdigest() != huella:
        raise HTTPException(409, "Los bytes del formulario no coinciden con su SHA-256.")
    return PDFVerificado(clave, calculado.digest())
