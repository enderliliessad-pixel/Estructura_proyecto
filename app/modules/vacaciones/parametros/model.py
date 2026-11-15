from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


# cada fila guarda una versión completa de las reglas y el respaldo de su autorización
class Parametro(Base):
    __tablename__ = "parametros"
    __table_args__ = {"schema": "vacaciones"}
    id_parametro: Mapped[int] = mapped_column(Integer, primary_key=True)
    vigente_desde: Mapped[date] = mapped_column(Date, unique=True)
    valores: Mapped[dict] = mapped_column(JSON)
    id_responsable: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    id_financiero: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    motivo: Mapped[str] = mapped_column(Text)
    referencia: Mapped[str] = mapped_column(String(150), unique=True)
    fecha_registro: Mapped[datetime] = mapped_column(DateTime)
