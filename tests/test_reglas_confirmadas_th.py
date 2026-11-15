from datetime import date
from decimal import Decimal

import pytest

from test_calculos_periodos import db
from test_generacion_periodos import generar
from test_historicos import abrir
from test_operaciones_th import acuerdo, regularizacion
from test_reservas_aprobacion import crear, aprobar
from app.modules.vacaciones.saldos import service as saldos


# generar el período futuro no habilita vacaciones antes de la primera acreditación
@pytest.mark.parametrize(
    "inicio,fin", [("2026-11-01", "2026-11-02"), ("2027-03-01", "2027-03-02")]
)
def test_primer_anio_deniega_normal_y_anticipada_sin_escrituras(db, inicio, fin):
    c, q, _ = db
    assert generar(c).status_code == 200
    antes = q("SELECT * FROM vacaciones.saldos")
    r = crear(c, inicio, fin, empleado=2)
    assert r.status_code == 409 and "primer aniversario" in r.json()["detail"]
    assert q("SELECT * FROM vacaciones.saldos") == antes
    assert q("SELECT count(*) FROM vacaciones.solicitudes") == [(0,)]
    assert q("SELECT count(*) FROM vacaciones.reservas_por_periodo") == [(0,)]
    resumen = c.get("/saldos/2/resumen").json()
    assert not resumen["vacaciones_habilitadas"]
    assert resumen["fecha_primera_acreditacion"] == "2027-02-01"
    assert Decimal(resumen["total_anticipable"]) == 0
    prevision = c.get(
        "/saldos/2/prevision", params={"fecha_inicio": inicio, "fecha_fin": fin}
    ).json()
    assert not prevision["saldo_suficiente"] and prevision["descuentos"] == []


# se incluye el propio día del aniversario; no esperamos a que termine el segundo año
@pytest.mark.parametrize(
    "hoy,codigo", [(date(2027, 1, 31), 409), (date(2027, 2, 1), 201)]
)
def test_limite_del_primer_aniversario(db, monkeypatch, hoy, codigo):
    c, _, _ = db
    assert generar(c).status_code == 200
    monkeypatch.setattr(saldos, "fecha_actual", lambda: hoy)
    assert crear(c, "2027-03-01", "2027-03-02", empleado=2).status_code == codigo


def test_aniversario_bisiesto_no_usa_365_dias(db, monkeypatch):
    c, _, e = db
    e("UPDATE core.empleados SET fecha_ingreso='2024-02-29' WHERE id_empleado=2")
    monkeypatch.setattr(saldos, "fecha_actual", lambda: date(2024, 3, 1))
    assert generar(c).status_code == 200
    monkeypatch.setattr(saldos, "fecha_actual", lambda: date(2025, 2, 27))
    assert crear(c, "2025-03-01", "2025-03-02", empleado=2).status_code == 409
    monkeypatch.setattr(saldos, "fecha_actual", lambda: date(2025, 2, 28))
    assert crear(c, "2025-03-01", "2025-03-02", empleado=2).status_code == 201


def test_permiso_corto_tambien_se_deniega_en_primer_anio(db):
    c, q, _ = db
    r = c.post(
        "/permisos",
        json={
            "id_empleado": 2,
            "fecha": "2026-11-03",
            "hora_inicio": "09:00",
            "hora_fin": "09:30",
            "motivo": "Permiso vacacional",
        },
    )
    assert r.status_code == 409
    assert q("SELECT count(*) FROM vacaciones.permisos") == [(0,)]


# cambiar la opción requiere una nueva versión; la confirmación de TH puede cambiar esta decisión
# no activamos la excepción automáticamente por haber llegado un lunes


def test_excepcion_primer_anio_solo_al_entrar_en_vigor(db, monkeypatch):
    c, _, _ = db
    assert generar(c).status_code == 200
    assert (
        c.post(
            "/parametros", json=acuerdo(c, permitir_anticipo_primer_anio=True)
        ).status_code
        == 201
    )
    assert crear(c, empleado=2).status_code == 409
    monkeypatch.setattr(saldos, "fecha_actual", lambda: date(2026, 10, 28))
    assert crear(c, empleado=2).status_code == 201
    assert aprobar(c, aprobador=3).status_code == 201


def test_pendiente_anterior_no_elude_bloqueo_nuevo(db, monkeypatch):
    c, q, e = db
    e(
        "UPDATE vacaciones.parametros SET valores=json_set(valores,'$.permitir_anticipo_primer_anio',json('true'))"
    )
    assert generar(c).status_code == 200
    assert crear(c, empleado=2).status_code == 201
    assert (
        c.post(
            "/parametros", json=acuerdo(c, permitir_anticipo_primer_anio=False)
        ).status_code
        == 201
    )
    monkeypatch.setattr(saldos, "fecha_actual", lambda: date(2026, 10, 28))
    antes = q("SELECT * FROM vacaciones.reservas_por_periodo")
    assert aprobar(c, aprobador=3).status_code == 409
    assert q("SELECT * FROM vacaciones.reservas_por_periodo") == antes
    assert q("SELECT estado FROM vacaciones.solicitudes") == [("PENDIENTE",)]


def revision(c, solicitud, **cambios):
    datos = {
        "id_responsable": 2,
        "fecha_inicio": "2026-10-21",
        "fecha_fin": "2026-10-22",
        "motivo": "TH verificó el error de fecha contra el documento",
        "referencia": "HOJA-CORREGIDA-1",
    }
    datos.update(cambios)
    return c.post(f"/ajustes/solicitudes/{solicitud}/revision-fechas", json=datos)


def aplicar(c, solicitud, identificador, trabajador=1):
    return c.post(
        f"/ajustes/solicitudes/{solicitud}/correccion-fechas",
        json={"id_trabajador": trabajador, "id_revision": identificador},
    )


def test_th_verifica_trabajador_corrige_y_reemplazo_espera_aprobacion(db):
    c, q, _ = db
    abrir(c)
    assert (
        c.post(
            "/regularizaciones/solicitudes", json=regularizacion(incluida=False)
        ).status_code
        == 201
    )
    assert aprobar(c).status_code == 201
    antes = q("SELECT * FROM vacaciones.solicitudes")
    r = revision(c, 1)
    assert r.status_code == 201, r.text
    identificador = r.json()["id_aprobacion"]
    assert q("SELECT * FROM vacaciones.solicitudes") == antes
    assert aplicar(c, 1, identificador, trabajador=2).status_code == 403
    r = aplicar(c, 1, identificador)
    assert r.status_code == 201, r.text
    nuevo = r.json()["despues"]["documento"]
    assert nuevo["estado"] == "PENDIENTE" and Decimal(nuevo["dias_solicitados"]) == 2
    assert q("SELECT estado FROM vacaciones.solicitudes WHERE id_solicitud=1") == [
        ("ANULADA",)
    ]
    assert r.json()["despues"]["id_revisor"] == 2
    assert r.json()["despues"]["id_trabajador"] == 1
    assert q("SELECT sum(dias_utilizados) FROM vacaciones.saldos") == [(13,)]
    assert aplicar(c, 1, identificador).status_code == 409
    assert aprobar(c, solicitud=nuevo["id_solicitud"]).status_code == 201
    assert q("SELECT sum(dias_utilizados) FROM vacaciones.saldos") == [(15,)]
    assert c.get("/historicos/1/conciliacion").json()["coincide"]


def test_correccion_de_pendiente_historico_no_se_bloquea_por_evento_de_revision(db):
    c, _, _ = db
    abrir(c)
    assert (
        c.post(
            "/regularizaciones/solicitudes", json=regularizacion(incluida=False)
        ).status_code
        == 201
    )
    r = revision(c, 1)
    assert r.status_code == 201, r.text
    assert aplicar(c, 1, r.json()["id_aprobacion"]).status_code == 201
    assert aprobar(c).status_code == 201


def test_revision_utilizada_o_desactualizada_no_se_aplica(db):
    c, q, e = db
    abrir(c)
    assert (
        c.post("/regularizaciones/solicitudes", json=regularizacion()).status_code
        == 201
    )
    r = revision(c, 1, dias_certificados=1, fecha_fin="2026-10-21")
    assert r.status_code == 201, r.text
    identificador = r.json()["id_aprobacion"]
    e("UPDATE vacaciones.solicitudes SET motivo='Otro documento' WHERE id_solicitud=1")
    antes = q("SELECT * FROM vacaciones.solicitudes")
    assert aplicar(c, 1, identificador).status_code == 409
    assert q("SELECT * FROM vacaciones.solicitudes") == antes


def test_historica_incluida_corrige_fecha_sin_descontar_dos_veces(db):
    c, q, _ = db
    abrir(c)
    assert (
        c.post("/regularizaciones/solicitudes", json=regularizacion()).status_code
        == 201
    )
    antes = q("SELECT * FROM vacaciones.saldos")
    assert revision(c, 1, dias_certificados=2).status_code == 409
    r = revision(c, 1, dias_certificados=1, fecha_fin="2026-10-21")
    assert r.status_code == 201, r.text
    identificador = r.json()["id_aprobacion"]
    r = aplicar(c, 1, identificador)
    assert r.status_code == 201, r.text
    assert r.json()["despues"]["documento"]["estado"] == "HISTORICA"
    assert q("SELECT * FROM vacaciones.saldos") == antes
    assert q("SELECT count(*) FROM vacaciones.descuentos_por_periodo") == [(0,)]
    assert aplicar(c, 1, identificador).status_code == 409
    assert c.get("/historicos/1/conciliacion").json()["coincide"]


def test_cruce_en_correccion_revierte_reintegro_y_conserva_revision(db):
    c, q, _ = db
    abrir(c)
    assert (
        c.post(
            "/regularizaciones/solicitudes", json=regularizacion(incluida=False)
        ).status_code
        == 201
    )
    assert aprobar(c).status_code == 201
    otra = regularizacion(incluida=False)
    otra["referencia"] = "HOJA-OTRA"
    otra["datos"].update(fecha_inicio="2026-10-21", fecha_fin="2026-10-21")
    assert c.post("/regularizaciones/solicitudes", json=otra).status_code == 201
    r = revision(c, 1)
    assert r.status_code == 201
    tablas = [
        "solicitudes",
        "saldos",
        "reservas_por_periodo",
        "descuentos_por_periodo",
        "aprobaciones",
    ]
    antes = {t: q(f"SELECT * FROM vacaciones.{t}") for t in tablas}
    assert aplicar(c, 1, r.json()["id_aprobacion"]).status_code == 409
    assert {t: q(f"SELECT * FROM vacaciones.{t}") for t in tablas} == antes


def test_financiero_verifica_personal_th_y_no_hay_autoaprobacion(db):
    c, _, e = db
    abrir(c)
    assert (
        c.post("/regularizaciones/solicitudes", json=regularizacion()).status_code
        == 201
    )
    e("INSERT INTO vacaciones.responsables_talento_humano VALUES (1,TRUE,'TH')")
    assert revision(c, 1, dias_certificados=1, id_responsable=1).status_code == 403
    assert revision(c, 1, dias_certificados=1, id_responsable=2).status_code == 403
    assert revision(c, 1, dias_certificados=1, id_responsable=3).status_code == 201


def test_cancelacion_exige_peticion_y_deja_historial(db):
    c, q, _ = db
    assert crear(c).status_code == 201
    ruta = "/solicitudes/detalle/1/cancelar"
    assert c.patch(ruta).status_code == 422
    datos = {
        "id_solicitante": 1,
        "id_responsable": 2,
        "motivo": "Petición verificada",
        "referencia": "CANCEL-1",
    }
    assert c.patch(ruta, json={**datos, "id_responsable": 1}).status_code == 403
    assert c.patch(ruta, json={**datos, "id_solicitante": 3}).status_code == 403
    assert c.patch(ruta, json=datos).status_code == 200
    evento = c.get("/ajustes/empleados/1").json()[0]
    assert evento["tipo_intervencion"] == "CANCELACION"
    assert evento["despues"]["peticion"]["referencia"] == "CANCEL-1"
    assert q("SELECT count(*) FROM vacaciones.descuentos_por_periodo") == [(0,)]


def test_empleados_estado_y_paginacion_sin_actualizar_core(db):
    c, q, e = db
    e("UPDATE core.empleados SET estado=FALSE WHERE id_empleado=2")
    e("UPDATE core.empleados SET estado=NULL WHERE id_empleado=3")
    antes = q("SELECT * FROM core.empleados")
    r = c.get("/empleados")
    assert r.status_code == 200
    assert [x["estado_laboral"] for x in r.json()] == [
        "ACTIVO",
        "INACTIVO",
        "SIN_DEFINIR",
    ]
    assert [x["id_empleado"] for x in c.get("/empleados?estado=false").json()] == [2]
    assert [
        x["id_empleado"] for x in c.get("/empleados?limite=1&desplazamiento=1").json()
    ] == [2]
    assert q("SELECT * FROM core.empleados") == antes


def test_swagger_incluye_nuevos_contratos_y_rutas():
    from app.main import crear_app

    esquema = crear_app().openapi()
    assert "/api/v1/vacaciones/empleados" in esquema["paths"]
    ruta = "/api/v1/vacaciones/ajustes/solicitudes/{id_solicitud}/correccion-fechas"
    assert ruta in esquema["paths"]
    ruta = "/api/v1/vacaciones/solicitudes/detalle/{id_solicitud}/cancelar"
    assert esquema["paths"][ruta]["patch"]["requestBody"]["required"]
