from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
from tempfile import NamedTemporaryFile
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

    def guardar(self, empleado: int, contenido: bytes) -> "PDFVerificado":
        return self.guardar_flujo(empleado, BytesIO(contenido))

    def guardar_flujo(self, empleado: int, origen: BinaryIO) -> "PDFVerificado":
        raiz = self.raiz.resolve()
        carpeta = (raiz / "vacaciones" / str(empleado)).resolve()
        if not carpeta.is_relative_to(raiz):
            raise HTTPException(503, "Directorio privado inválido.")
        temporal = None
        try:
            carpeta.mkdir(parents=True, exist_ok=True, mode=0o700)
            with NamedTemporaryFile(dir=carpeta, delete=False) as archivo:
                temporal = Path(archivo.name)
                huella = copiar_pdf(origen, archivo).hex()
                archivo.flush()
                os.fsync(archivo.fileno())
            # Publicación atómica sin sobrescribir un PDF previo con la misma clave.
            try:
                os.link(temporal, carpeta / f"{huella}.pdf")
            except FileExistsError:
                pass
            return verificar_pdf(self, empleado, huella)
        except OSError as error:
            raise HTTPException(503, "No se pudo guardar el formulario privado.") from error
        finally:
            if temporal is not None:
                temporal.unlink(missing_ok=True)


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


def copiar_pdf(origen: BinaryIO, destino: BinaryIO | None) -> bytes:
    bloque = origen.read(5)
    if bloque != b"%PDF-":
        raise HTTPException(422, "El formulario carece de cabecera PDF.")
    calculado = sha256()
    while bloque:
        calculado.update(bloque)
        if destino is not None:
            destino.write(bloque)
        bloque = origen.read(65536)
    return calculado.digest()


def verificar_pdf_por_clave(lector: LectorPDF, clave: str, huella: str,
                            destino: BinaryIO | None = None) -> PDFVerificado:
    try:
        with lector.abrir(clave) as archivo:
            calculado = copiar_pdf(archivo, destino)
    except FileNotFoundError:
        raise HTTPException(422, "No se encontró el PDF indicado para ese empleado.") from None
    except OSError as error:
        raise HTTPException(503, "No se pudo leer el almacén de formularios.") from error
    if calculado.hex() != huella:
        raise HTTPException(409, "Los bytes del formulario no coinciden con su SHA-256.")
    return PDFVerificado(clave, calculado)
