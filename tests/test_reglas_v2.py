from fastapi.testclient import TestClient

from app.main import crear_app


def test_reglas_comunes_del_formulario():
    cliente = TestClient(crear_app())
    ruta = "/api/v2/vacaciones/reglas"

    respuesta = cliente.get(ruta)

    assert respuesta.status_code == 200
    contenido = respuesta.json()
    assert set(contenido) == {"reglas_al_solicitar", "condiciones"}
    anticipo, horas, fechas = contenido["reglas_al_solicitar"]
    assert "primera acreditación" in anticipo
    assert "480 minutos" in horas
    assert "último día de ausencia" in fechas
    assert "feriados obligatorios" in fechas
    assert contenido["condiciones"]
    assert cliente.get(ruta).json() == contenido
    operacion = cliente.get("/openapi.json").json()["paths"][ruta]["get"]
    assert not operacion.get("parameters")
    assert "requestBody" not in operacion
