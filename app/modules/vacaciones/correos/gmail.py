import base64
from email.message import EmailMessage
from email.policy import SMTP
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import ruta_env
from app.modules.vacaciones.solicitudes.v2.archivos import verificar_pdf_por_clave


class CorreoConfig(BaseSettings):
    model_config = SettingsConfigDict(env_file=ruta_env, extra="ignore", hide_input_in_errors=True)
    correo_pruebas_activo: bool = False
    correo_remitente: str = ""
    correo_titular_prueba: str = ""
    correo_responsable_prueba: str = ""
    gmail_token: Path | None = None
    redis_url: str = "redis://127.0.0.1:6379/0"


ALCANCE = ["https://www.googleapis.com/auth/gmail.send"]
ASUNTOS = {"REVISION": "Documento pendiente de revisión", "OBSERVADA": "Documento por corregir",
           "APROBADA": "Trámite aprobado", "RECHAZADA": "Trámite rechazado",
           "REQUIERE_NUEVA_SOLICITUD": "Anticipo sin efecto por resolución del tramo normal"}


def mensaje(fila, config, lector):
    pdf = BytesIO()
    verificar_pdf_por_clave(lector, fila["clave_objeto"], fila["huella"], destino=pdf)
    m = EmailMessage(policy=SMTP)
    m["From"] = config.correo_remitente
    m["To"] = config.correo_responsable_prueba if fila["evento"] == "REVISION" else config.correo_titular_prueba
    titulo = ASUNTOS[fila["evento"]]
    m["Subject"] = f"ITQ · {titulo} · documento {fila['documento']}"
    m.set_content(f"{titulo}. Se adjunta el PDF del documento {fila['documento']}, versión {fila['numero']}.")
    m.add_attachment(pdf.getvalue(), maintype="application", subtype="pdf",
                     filename=f"documento-{fila['documento']}-v{fila['numero']}.pdf")
    return m


def enviar_gmail(m, config):
    credenciales = Credentials.from_authorized_user_file(str(config.gmail_token), ALCANCE)
    usuario = quote(config.correo_remitente, safe="")
    url = f"https://gmail.googleapis.com/gmail/v1/users/{usuario}/messages/send"
    with AuthorizedSession(credenciales) as cliente:
        r = cliente.post(url, json={"raw": base64.urlsafe_b64encode(m.as_bytes()).decode("ascii")}, timeout=30)
        r.raise_for_status()
        return r.json()["id"]


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Autorizar Gmail en el navegador del remitente de prueba.")
    p.add_argument("cliente_oauth", type=Path)
    args = p.parse_args()
    config = CorreoConfig()
    if not config.gmail_token or not config.correo_remitente:
        p.error("Configure GMAIL_TOKEN y CORREO_REMITENTE en .env.")
    flujo = InstalledAppFlow.from_client_secrets_file(str(args.cliente_oauth), ALCANCE, autogenerate_code_verifier=True)
    cred = flujo.run_local_server(host="127.0.0.1", port=0, login_hint=config.correo_remitente, prompt="consent")
    if not cred.refresh_token:
        raise RuntimeError("Google no devolvió autorización para envíos posteriores.")
    config.gmail_token.write_text(cred.to_json(), encoding="utf-8")
