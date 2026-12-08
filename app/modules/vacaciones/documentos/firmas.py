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
        """Evalúa la evidencia según el medio y devuelve la constancia del paso."""
        ...


def obtener_verificador(request: Request) -> VerificadorFirmas | None:
    return request.app.state.verificador_firmas
