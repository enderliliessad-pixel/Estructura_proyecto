from datetime import date
from decimal import Decimal

import pytest

from test_calculos_periodos import db
from test_historicos import abrir
from test_reservas_aprobacion import crear, aprobar
from app.modules.vacaciones.saldos import service as saldos


# el acuerdo modifica solo el límite de acumulados, manteniendo el resto de la versión
def acuerdo(c, **cambios):
    valores = c.get('/parametros').json()['vigente']['valores']
    valores.update(cambios)
    return {'vigente_desde': '2026-10-28', 'valores': valores,
            'id_responsable': 2, 'id_financiero': 3,
            'motivo': 'Acuerdo revisado en reunión', 'referencia': 'ACTA-PRUEBA-01'}


# comprobamos la espera y que se aplique la nueva regla al decidir, no la anterior
def test_cola_vigencia_revalida_y_conserva_reserva_si_falla(db, monkeypatch):
    c, q, _ = db
    assert crear(c, '2026-11-01', '2026-11-03').status_code == 201
    reservas = q('SELECT * FROM vacaciones.reservas_por_periodo')
    assert c.post('/parametros', json=acuerdo(c, maximo_acumulados=2)).status_code == 201
    assert c.get('/parametros').json()['decisiones_en_espera']
    assert aprobar(c).status_code == 409
    assert c.post('/solicitudes/1/rechazo', json={'id_aprobador': 2, 'observacion': 'Revisión'}).status_code == 409
    monkeypatch.setattr(saldos, 'fecha_actual', lambda: date(2026, 10, 28))
    assert not c.get('/parametros').json()['decisiones_en_espera']
    assert aprobar(c).status_code == 422
    assert q('SELECT * FROM vacaciones.reservas_por_periodo') == reservas
    assert q('SELECT estado FROM vacaciones.solicitudes') == [('PENDIENTE',)]
    assert q('SELECT count(*) FROM vacaciones.descuentos_por_periodo') == [(0,)]


# una decisión válida conserva la versión utilizada, sin aprobar automáticamente por la fecha
def test_cola_termina_y_aprobacion_registra_version(db, monkeypatch):
    c, q, _ = db
    assert crear(c).status_code == 201
    r = c.post('/parametros', json=acuerdo(c, maximo_acumulados=25))
    assert r.status_code == 201, r.text
    monkeypatch.setattr(saldos, 'fecha_actual', lambda: date(2026, 10, 28))
    assert q('SELECT estado FROM vacaciones.solicitudes') == [('PENDIENTE',)]
    assert aprobar(c).status_code == 201
    import json
    assert json.loads(q('SELECT despues FROM vacaciones.aprobaciones')[0][0])['id_parametro'] == r.json()['id_parametro']
    assert len(c.get('/parametros/historial').json()) == 2


# las cantidades consumidas antes de reducir el anticipo permanecen como historia
def test_reducir_anticipo_no_borra_consumos_y_limita_nuevos(db, monkeypatch):
    c, _, e = db
    e('UPDATE vacaciones.saldos SET dias_utilizados=10,dias_disponibles=5 WHERE id_saldo=30')
    assert c.post('/parametros', json=acuerdo(c, maximo_anticipo=5)).status_code == 201
    monkeypatch.setattr(saldos, 'fecha_actual', lambda: date(2026, 10, 28))
    r = c.get('/saldos/1/resumen')
    assert r.status_code == 200, r.text
    assert Decimal(r.json()['total_anticipable']) == 0


@pytest.mark.parametrize('cambio,estado', [
    ({'id_responsable': 1}, 403), ({'id_financiero': 2}, 403),
    ({'vigente_desde': '2026-10-27'}, 422), ({'motivo': ' '}, 422),
])
def test_acuerdo_exige_respaldo_y_responsables(db, cambio, estado):
    c, q, _ = db
    d = acuerdo(c); d.update(cambio)
    assert c.post('/parametros', json=d).status_code == estado
    assert q('SELECT count(*) FROM vacaciones.parametros') == [(1,)]


# la condición de TH viene de la asignación local; no del ID que quiera indicar el solicitante
def test_financiero_resuelve_vacaciones_y_permisos_de_th(db, monkeypatch):
    c, _, _ = db
    r = c.post('/saldos/2/periodos', json={'id_responsable': 2,
        'motivo_inicio': 'Inicio desde ingreso', 'referencia_inicio': 'ALTA-2'})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(saldos, 'fecha_actual', lambda: date(2027, 2, 1))
    assert crear(c, '2027-03-01', '2027-03-02', empleado=2).status_code == 201
    assert aprobar(c, aprobador=2).status_code == 403
    assert aprobar(c, aprobador=3).status_code == 201
    r = c.post('/permisos', json={'id_empleado': 2, 'fecha': '2027-04-01',
        'hora_inicio': '08:00', 'hora_fin': '09:00', 'motivo': 'Trámite'})
    assert r.status_code == 201, r.text
    ruta = f"/permisos/detalle/{r.json()['id_permiso']}/aprobacion"
    assert c.post(ruta, json={'id_aprobador': 2, 'observacion': 'Propio'}).status_code == 403
    assert c.post(ruta, json={'id_aprobador': 3, 'observacion': 'Financiero'}).status_code == 200


# el respaldo distingue un registro ya contabilizado de uno que aún requiere descuento
def regularizacion(incluida=True, horas=False):
    datos = {'id_empleado': 1, 'motivo': 'Ausencia documentada'}
    if horas:
        datos.update(fecha='2026-10-20', hora_inicio='08:00', hora_fin='09:00')
    else:
        datos.update(fecha_inicio='2026-10-20', fecha_fin='2026-10-20', dias_solicitados=1)
    return {'id_responsable': 2, 'referencia': 'HOJA-1-REGISTRO-1',
            'motivo': 'Revisado contra la hoja de vacaciones y el Excel',
            'incluida_en_apertura': incluida, 'datos': datos}


@pytest.mark.parametrize('horas', [False, True])
def test_regularizacion_contabilizada_no_repite_descuento(db, horas):
    c, q, _ = db; abrir(c)
    antes = q('SELECT * FROM vacaciones.saldos')
    ruta = '/regularizaciones/permisos' if horas else '/regularizaciones/solicitudes'
    r = c.post(ruta, json=regularizacion(horas=horas))
    assert r.status_code == 201, r.text
    assert r.json()['estado'] == ('HISTORICO' if horas else 'HISTORICA')
    assert q('SELECT * FROM vacaciones.saldos') == antes
    assert q('SELECT count(*) FROM vacaciones.descuentos_por_periodo') == [(0,)]
    assert q('SELECT count(*) FROM vacaciones.reservas_por_periodo') == [(0,)]
    assert c.get('/permisos/1/resumen').json()['minutos_restantes'] == 300
    assert c.get('/historicos/1/conciliacion').json()['coincide']
    historial = c.get('/ajustes/empleados/1').json()
    assert historial[0]['tipo_intervencion'] == 'REGULARIZACION'
    assert c.post(ruta, json=regularizacion(horas=horas)).status_code == 409


@pytest.mark.parametrize('horas', [False, True])
def test_regularizacion_no_contabilizada_se_decide_sin_bloqueo_por_corte(db, horas):
    c, q, _ = db; abrir(c)
    ruta = '/regularizaciones/permisos' if horas else '/regularizaciones/solicitudes'
    r = c.post(ruta, json=regularizacion(incluida=False, horas=horas))
    assert r.status_code == 201, r.text
    assert r.json()['estado'] == 'PENDIENTE'
    assert q('SELECT count(*) FROM vacaciones.descuentos_por_periodo') == [(0,)]
    if horas:
        ruta_decision = f"/permisos/detalle/{r.json()['id_permiso']}/aprobacion"
        r = c.post(ruta_decision, json={'id_aprobador': 2, 'observacion': 'Decisión TH'})
        assert r.status_code == 200, r.text
        assert c.get('/permisos/1/resumen').json()['minutos_restantes'] == 360
    else:
        assert aprobar(c).status_code == 201
        assert q('SELECT sum(dias_descontados) FROM vacaciones.descuentos_por_periodo') == [(1,)]
    assert c.get('/historicos/1/conciliacion').json()['coincide']


def test_regularizacion_exige_apertura_y_rechaza_cruce_y_entrada_ordinaria(db):
    c, _, _ = db
    d = regularizacion()
    assert c.post('/regularizaciones/solicitudes', json=d).status_code == 409
    assert c.post('/solicitudes', json=d['datos']).status_code == 422
    abrir(c)
    assert c.post('/regularizaciones/solicitudes', json=d).status_code == 201
    d['referencia'] = 'OTRA-HOJA'
    assert c.post('/regularizaciones/solicitudes', json=d).status_code == 409


# cambiamos la base, no el consumo que ocurrió después de la apertura
def test_correccion_historica_con_movimientos_conserva_original_y_concilia(db):
    c, q, _ = db; abrir(c)
    original = c.get('/historicos/1/apertura').json()
    assert crear(c, '2026-11-01', '2026-11-01').status_code == 201
    assert aprobar(c).status_code == 201
    movimientos = q('SELECT * FROM vacaciones.descuentos_por_periodo')
    d = {'id_responsable': 2, 'id_saldo': 20, 'motivo': 'Rectificación de hoja', 'referencia': 'RECT-01',
         'dias_asignados': 15, 'dias_utilizados_historicos': 10,
         'dias_asignados_esperados': 15, 'dias_utilizados_esperados': 13}
    r = c.post('/historicos/1/correccion', json=d)
    assert r.status_code == 200, r.text
    assert q('SELECT dias_utilizados,dias_disponibles FROM vacaciones.saldos WHERE id_saldo=20') == [(11, 4)]
    assert q('SELECT * FROM vacaciones.descuentos_por_periodo') == movimientos
    assert c.get('/historicos/1/apertura').json() == original
    assert c.get('/historicos/1/conciliacion').json()['coincide']
    assert c.post('/historicos/1/correccion', json=d).status_code == 409
    assert c.get('/ajustes/empleados/1').json()[0]['tipo_intervencion'] == 'AJUSTE_HISTORICO'


# una corrección fallida no deja saldo ni historial a medio cambiar
def test_correccion_no_deja_reservas_sin_respaldo(db):
    c, q, _ = db; abrir(c)
    assert crear(c, '2026-11-01', '2026-11-03').status_code == 201
    antes = q('SELECT * FROM vacaciones.saldos')
    d = {'id_responsable': 2, 'id_saldo': 20, 'motivo': 'Rectificación', 'referencia': 'RECT-02',
         'dias_asignados': 12, 'dias_utilizados_historicos': 12,
         'dias_asignados_esperados': 15, 'dias_utilizados_esperados': 12}
    assert c.post('/historicos/1/correccion', json=d).status_code == 409
    assert q('SELECT * FROM vacaciones.saldos') == antes
    assert q("SELECT count(*) FROM vacaciones.aprobaciones WHERE tipo_intervencion='AJUSTE_HISTORICO'") == [(0,)]


def test_nuevas_rutas_estan_registradas_en_main():
    from app.main import crear_app
    esquema = crear_app().openapi()
    for ruta in ('/parametros', '/parametros/historial', '/regularizaciones/solicitudes',
                 '/regularizaciones/permisos', '/historicos/{id_empleado}/correccion'):
        assert '/api/v1/vacaciones' + ruta in esquema['paths']


# corregir un documento regularizado conserva la justificación para atravesar el corte
@pytest.mark.parametrize('horas', [False, True])
def test_correccion_de_regularizacion_conserva_respaldo(db, horas):
    c, _, _ = db; abrir(c)
    d = regularizacion(incluida=False, horas=horas)
    ruta = '/regularizaciones/permisos' if horas else '/regularizaciones/solicitudes'
    r = c.post(ruta, json=d)
    assert r.status_code == 201, r.text
    identificador = r.json()['id_permiso' if horas else 'id_solicitud']
    decision = f'/permisos/detalle/{identificador}/aprobacion' if horas else f'/solicitudes/{identificador}/aprobacion'
    assert c.post(decision, json={'id_aprobador': 2, 'observacion': 'Revisado'}).status_code in (200, 201)
    datos = dict(d['datos']); datos.pop('id_empleado')
    if horas:
        datos['hora_fin'] = '10:00'
    else:
        datos['fecha_fin'] = '2026-10-21'; datos['dias_solicitados'] = 2
    ajuste = f'/ajustes/permisos/{identificador}/correccion' if horas else f'/ajustes/solicitudes/{identificador}/correccion'
    if not horas:
        # el endpoint antiguo ya no permite que TH cambie fechas históricas por el trabajador
        assert c.post(ajuste, json={'id_responsable': 2, 'motivo': 'Revisión', 'datos': datos}).status_code == 409
        return
    r = c.post(ajuste, json={'id_responsable': 2, 'motivo': 'Nueva revisión de la hoja', 'datos': datos})
    assert r.status_code == 201, r.text
    assert r.json()['despues']['reemplazo']['gestion_th']['referencia_original'] == d['referencia']
    assert c.get('/historicos/1/conciliacion').json()['coincide']


def test_cola_permiso_y_cancelacion_disponible(db):
    c, _, _ = db
    r = c.post('/permisos', json={'id_empleado': 1, 'fecha': '2026-11-02',
        'hora_inicio': '08:00', 'hora_fin': '16:00', 'motivo': 'Trámite'})
    assert r.status_code == 201
    assert c.post('/parametros', json=acuerdo(c)).status_code == 201
    assert c.post('/permisos/detalle/1/aprobacion', json={'id_aprobador': 2, 'observacion': 'Revisado'}).status_code == 409
    assert c.patch('/permisos/detalle/1/cancelar', json={"id_solicitante": 1, "id_responsable": 2, "motivo": "Petición revisada", "referencia": "CANCEL-PRUEBA"}).status_code == 200
    assert Decimal(c.get('/permisos/1/resumen').json()['dias_reservados']) == 0


def test_regla_anual_nueva_se_aplica_a_periodos_nuevos(db, monkeypatch):
    c, q, _ = db
    assert c.post('/parametros', json=acuerdo(c, dias_base=18, maximo_anual=32)).status_code == 201
    monkeypatch.setattr(saldos, 'fecha_actual', lambda: date(2026,10,28))
    assert c.post('/saldos/2/periodos', json={'id_responsable': 2}).status_code == 422
    assert c.post('/saldos/2/periodos', json={'id_responsable': 2,
        'motivo_inicio': 'Inicio revisado', 'referencia_inicio': 'ALTA-2'}).status_code == 200
    assert q('SELECT dias_asignados FROM vacaciones.saldos WHERE id_empleado=2') == [(18,)]
    assert q('SELECT dias_asignados FROM vacaciones.saldos WHERE id_empleado=1') == [(15,), (15,), (15,)]
