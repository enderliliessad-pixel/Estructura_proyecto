from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/reglas", tags=["Reglas para solicitar vacaciones"])


class ReglasVacacionesRespuesta(BaseModel):
    reglas_al_solicitar: list[str]
    condiciones: list[str]


@router.get("", response_model=ReglasVacacionesRespuesta, summary="Consultar las reglas de vacaciones")
async def consultar_reglas() -> ReglasVacacionesRespuesta:
    return ReglasVacacionesRespuesta(
        reglas_al_solicitar=[
            "Antes de tu primera acreditación puedes solicitar un anticipo proporcional "
            "al tiempo trabajado. Su aprobación depende del cupo disponible y de la revisión del trámite.",
            "Las horas de permiso a cargo de vacaciones se acumulan. Cada 480 minutos "
            "imputables equivalen a un día. Los minutos sobrantes se conservan.",
            "Indica como fecha de fin el último día de ausencia. Se cuentan ambos "
            "extremos y los fines de semana, y se excluyen los feriados obligatorios.",
        ],
        condiciones=[
            "Presenta la solicitud con tres días laborales de preaviso. Se cuentan el día "
            "de envío y el de inicio cuando son laborales. Se excluyen sábados, domingos y "
            "feriados obligatorios. Si el plazo es menor, debes justificarlo.",
            "El cálculo proporcional usa meses de 30 días y un año de 360 días.",
            "Al cumplir seis años de servicio se suma el primer día por antigüedad. "
            "Cada año adicional suma otro día, hasta alcanzar 30 días anuales, incluidos los 15 de base.",
            "Puedes solicitar hasta 15 días de vacaciones por solicitud.",
            "Si combinas días normales y anticipados, presenta dos documentos. "
            "Indica en cada uno únicamente las fechas y los días de su tramo.",
            "Para justificar un permiso médico, presenta el formulario del permiso y el "
            "certificado médico. Talento Humano evalúa el respaldo. Para un permiso "
            "recuperable se consideran los minutos recuperados al determinar el cargo.",
            "Los créditos por actividades institucionales se asignan a los docentes "
            "participantes por la cantidad de días reconocida para cada actividad.",
        ],
    )
