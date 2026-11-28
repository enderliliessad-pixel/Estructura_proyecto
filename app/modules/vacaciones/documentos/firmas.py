from dataclasses import dataclass
from typing import Protocol

from fastapi import Request

from app.modules.vacaciones.solicitudes.v2.archivos import LectorPDF, PDFVerificado
from .schema import Decision, Medio


@dataclass(frozen=True)
class EvidenciaFirma:
    documento: int
    version: int
    orden: int
    actor: int
    decision: Decision
    medio: Medio
    entrada: PDFVerificado
    salida: PDFVerificado
    referencia: str | None
    entrega_verificada: bool
    observacion: str | None


class FirmaInvalida(Exception):
    """El proveedor no pudo acreditar la intervención sobre estos archivos."""


class VerificadorFirmas(Protocol):
    async def verificar(self, evidencia: EvidenciaFirma, lector: LectorPDF) -> str:
        """Confirma actor, cadena entrada/salida y evidencia del paso; devuelve constancia institucional.

        Para ELECTRONICA se comprueba la firma sobre los bytes y su vínculo con la entrada.
        Para AUTOGRAFA_ESCANEADA se contrasta el respaldo con la constancia institucional.
        Eleva FirmaInvalida por evidencia inválida u OSError por indisponibilidad.
        """
        ...


def obtener_verificador(request: Request) -> VerificadorFirmas | None:
    return request.app.state.verificador_firmas
