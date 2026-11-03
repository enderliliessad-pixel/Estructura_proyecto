# Pruebas optativas en una base PostgreSQL VACIA dedicada, nunca desde .env.
# VACACIONES_TEST_DATABASE_URL=postgresql+asyncpg://.../itq_pruebas_vacaciones
# No usar con datos reales. El nombre debe terminar en _pruebas_vacaciones.
import asyncio
import os
from datetime import date
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.modules.vacaciones.solicitudes.service import crear_solicitud
from app.modules.vacaciones.solicitudes.schema import SolicitudCrear
from app.modules.vacaciones.aprobaciones.service import aprobar_solicitud
from app.modules.vacaciones.aprobaciones.schema import AprobacionCrear
from app.modules.vacaciones.saldos import service as saldos_service
from app.modules.vacaciones.saldos.schema import GeneracionPeriodosCrear

URL = os.environ.get('VACACIONES_TEST_DATABASE_URL')
PGLITE = os.environ.get('VACACIONES_TEST_PGLITE') == '1'
pytestmark = pytest.mark.skipif(not URL, reason='Requiere base PostgreSQL de pruebas explícita; no usa .env')


def conexion():
    return create_async_engine(URL, pool_size=1 if PGLITE else 5, max_overflow=0, connect_args={"timeout":5,"command_timeout":10,"ssl":False})

@pytest.fixture(scope='module', autouse=True)
def preparar_postgresql():
    if not URL:
        yield
        return
    url=make_url(URL)
    if url.drivername != 'postgresql+asyncpg' or not (url.database or '').endswith('_pruebas_vacaciones'):
        pytest.fail('La URL debe usar asyncpg y una base terminada en _pruebas_vacaciones')
    async def preparar():
        engine=conexion()
        try:
            async with engine.connect() as c:
                existente=await c.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname IN ('core','vacaciones'))"))
                if existente:
                    pytest.fail('La base de pruebas ya contiene core/vacaciones; crea una base vacía nueva')
                raw=await c.get_raw_connection()
                for nombre in ['01_core_dependencias.sql','02_vacaciones.sql','03_periodos_y_descuentos.sql','04_reservas_y_aprobacion.sql','04_reservas_y_aprobacion.sql','05_periodos_unicos.sql','05_periodos_unicos.sql','06_unificacion_desde_05.sql','06_unificacion_desde_05.sql','07_apertura_historica.sql','07_apertura_historica.sql']:
                    sql=(Path(__file__).resolve().parents[1]/'sql'/nombre).read_text()
                    if PGLITE:
                        sql=sql.replace('CREATE EXTENSION IF NOT EXISTS "uuid-ossp";','')
                    await raw.driver_connection.execute(sql)
                    if nombre == '05_periodos_unicos.sql':
                        # Datos de una base ya usada hasta 05: un consumo y una reserva pendiente.
                        await raw.driver_connection.execute("""
                        INSERT INTO core.empleados(id_empleado) VALUES (100),(101) ON CONFLICT DO NOTHING;
                        INSERT INTO vacaciones.saldos(id_saldo,id_empleado,periodo,dias_asignados,dias_utilizados,dias_disponibles,fecha_inicio_periodo,fecha_fin_periodo,fecha_acreditacion)
                        VALUES (900,100,'Previo05',15,1,14,'2025-01-01','2025-12-31','2026-01-01') ON CONFLICT DO NOTHING;
                        INSERT INTO vacaciones.solicitudes(id_solicitud,id_empleado,tipo,fecha_inicio,fecha_fin,dias_solicitados,horas_solicitadas,motivo,estado,reserva_gestionada)
                        VALUES (901,100,'VACACIONES','2026-01-01','2026-01-01',1,0,'Histórica','APROBADA',TRUE),
                               (905,100,'VACACIONES','2026-12-01','2026-12-02',2,0,'Pendiente','PENDIENTE',TRUE) ON CONFLICT DO NOTHING;
                        INSERT INTO vacaciones.descuentos_por_periodo(id_descuento,id_empleado,id_solicitud,id_saldo,dias_descontados)
                        VALUES (903,100,901,900,1) ON CONFLICT DO NOTHING;
                        INSERT INTO vacaciones.reservas_por_periodo(id_reserva,id_empleado,id_solicitud,id_saldo,dias_reservados,es_anticipo,estado,fecha_cierre)
                        VALUES (902,100,901,900,1,FALSE,'CONSUMIDA',CURRENT_TIMESTAMP),(906,100,905,900,2,FALSE,'ACTIVA',NULL) ON CONFLICT DO NOTHING;
                        INSERT INTO vacaciones.aprobaciones(id_aprobacion,id_solicitud,id_aprobador,decision,observacion)
                        VALUES (904,901,101,'APROBADA','Decisión previa') ON CONFLICT DO NOTHING;
                        """)
                # La actualización no añade tablas ni reinicia los datos de SQL 05.
                driver = raw.driver_connection
                assert set(await driver.fetchval("SELECT array_agg(tablename::text) FROM pg_tables WHERE schemaname='vacaciones'")) == {
                    'saldos','solicitudes','permisos','feriados','aprobaciones',
                    'descuentos_por_periodo','reservas_por_periodo','responsables_talento_humano'}
                assert tuple(await driver.fetchrow('SELECT id_saldo,dias_utilizados,dias_disponibles FROM vacaciones.saldos WHERE id_saldo=900')) == (900,1,14)
                assert tuple(await driver.fetchrow('SELECT id_descuento,dias_descontados,tipo_movimiento FROM vacaciones.descuentos_por_periodo WHERE id_descuento=903')) == (903,1,'DESCUENTO')
                assert tuple(await driver.fetchrow('SELECT id_reserva,dias_reservados,estado,ambito FROM vacaciones.reservas_por_periodo WHERE id_reserva=906')) == (906,2,'ACTIVA','VACACIONES')
                assert tuple(await driver.fetchrow('SELECT id_aprobacion,id_solicitud,id_aprobador,id_empleado,tipo_intervencion,observacion FROM vacaciones.aprobaciones WHERE id_aprobacion=904')) == (904,901,101,100,'DECISION','Decisión previa')
        finally:
            await engine.dispose()
    asyncio.run(preparar())
    yield
    # La base queda disponible para inspeccion; no se elimina automaticamente.

@pytest.fixture
def escenario(monkeypatch):
    monkeypatch.setattr(saldos_service,'fecha_actual',lambda:date(2026,10,27))
    async def ejecutar(prueba):
        engine=conexion();factory=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with engine.begin() as c:
                # Solo en la base vacia dedicada que ha creado este modulo.
                await c.execute(text('TRUNCATE vacaciones.reservas_por_periodo, vacaciones.descuentos_por_periodo, vacaciones.aprobaciones, vacaciones.solicitudes, vacaciones.saldos, vacaciones.responsables_talento_humano, core.empleados RESTART IDENTITY CASCADE'))
                await c.execute(text('INSERT INTO core.empleados(id_empleado) VALUES (1),(2)'))
                await c.execute(text('INSERT INTO vacaciones.responsables_talento_humano VALUES (2,TRUE)'))
                await c.execute(text("INSERT INTO vacaciones.saldos(id_empleado,periodo,dias_asignados,dias_utilizados,dias_disponibles,fecha_inicio_periodo,fecha_fin_periodo,fecha_acreditacion) VALUES (1,'2026-2027',15,0,15,'2026-02-01','2027-01-31','2027-02-01')"))
            await prueba(factory)
        finally:
            await engine.dispose()
    return lambda prueba: asyncio.run(ejecutar(prueba))

async def alta(factory,inicio='2026-11-01',fin='2026-11-10'):
    async with factory() as sesion:
        try:
            r=await crear_solicitud(sesion,SolicitudCrear(id_empleado=1,fecha_inicio=inicio,fecha_fin=fin,motivo='Prueba PostgreSQL'))
            return r.id_solicitud
        except HTTPException as e:
            return e.status_code

async def aprobar(factory,solicitud):
    async with factory() as sesion:
        try:
            await aprobar_solicitud(sesion,solicitud,AprobacionCrear(id_aprobador=2,observacion='Prueba TH'))
            return 201
        except HTTPException as e:
            return e.status_code


def test_postgresql_reserva_descuento_y_repeticion(escenario):
    async def prueba(factory):
        solicitud=await alta(factory)
        assert solicitud==1
        assert await aprobar(factory,solicitud)==201
        assert await aprobar(factory,solicitud)==409
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_disponibles FROM vacaciones.saldos"))==5
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.descuentos_por_periodo"))==1
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.reservas_por_periodo WHERE estado='CONSUMIDA'"))==1
    escenario(prueba)


def test_postgresql_restricciones_y_rollback(escenario):
    from sqlalchemy.exc import IntegrityError
    async def prueba(factory):
        await alta(factory)
        for sql in [
            "INSERT INTO vacaciones.reservas_por_periodo(id_empleado,id_solicitud,id_saldo,dias_reservados,es_anticipo,estado) VALUES (1,1,1,1,TRUE,'ACTIVA')",
            "INSERT INTO vacaciones.reservas_por_periodo(id_empleado,id_solicitud,id_saldo,dias_reservados,es_anticipo,estado) VALUES (2,1,1,1,TRUE,'ACTIVA')",
            "UPDATE vacaciones.saldos SET dias_disponibles=-1",
            "DELETE FROM vacaciones.solicitudes WHERE id_solicitud=1",
        ]:
            async with factory() as s:
                with pytest.raises(IntegrityError):
                    async with s.begin(): await s.execute(text(sql))
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_disponibles FROM vacaciones.saldos"))==15
    escenario(prueba)


@pytest.mark.skipif(PGLITE,reason='PGlite no reproduce la concurrencia real de PostgreSQL')
@pytest.mark.parametrize('mismo_intervalo',[False,True])
def test_postgresql_dos_altas_simultaneas(escenario,mismo_intervalo):
    async def prueba(factory):
        segunda=('2026-11-01','2026-11-10') if mismo_intervalo else ('2026-12-01','2026-12-10')
        resultados=await asyncio.wait_for(asyncio.gather(alta(factory),alta(factory,*segunda)),timeout=15)
        assert sum(r==409 for r in resultados)==1
        async with factory() as s:
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.solicitudes"))==1
            assert await s.scalar(text("SELECT sum(dias_reservados) FROM vacaciones.reservas_por_periodo WHERE estado='ACTIVA'"))==10
    escenario(prueba)


@pytest.mark.skipif(PGLITE,reason='PGlite no reproduce la concurrencia real de PostgreSQL')
def test_postgresql_dos_aprobaciones_simultaneas(escenario):
    async def prueba(factory):
        solicitud=await alta(factory)
        resultados=await asyncio.wait_for(asyncio.gather(aprobar(factory,solicitud),aprobar(factory,solicitud)),timeout=15)
        assert sorted(resultados)==[201,409]
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_disponibles FROM vacaciones.saldos"))==5
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.descuentos_por_periodo"))==1
    escenario(prueba)


async def generar(factory):
    async with factory() as sesion:
        return await saldos_service.generar_periodos(
            sesion, 1, GeneracionPeriodosCrear(id_responsable=2, fecha_desde='2024-02-01'),
        )


def test_postgresql_generacion_y_periodo_unico(escenario):
    from sqlalchemy.exc import IntegrityError
    async def prueba(factory):
        async with factory.begin() as s:
            await s.execute(text("UPDATE core.empleados SET fecha_ingreso='2024-02-01',estado=TRUE WHERE id_empleado=1"))
        solicitud = await alta(factory)
        assert await aprobar(factory, solicitud) == 201
        r = await generar(factory)
        assert len(r.periodos_creados) == 2
        assert (await generar(factory)).periodos_creados == []
        async with factory() as s:
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.saldos")) == 3
            assert await s.scalar(text("SELECT dias_utilizados FROM vacaciones.saldos WHERE id_saldo=1")) == 10
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.descuentos_por_periodo")) == 1
        async with factory() as s:
            with pytest.raises(IntegrityError):
                async with s.begin():
                    await s.execute(text("INSERT INTO vacaciones.saldos(id_empleado,periodo,dias_asignados,dias_utilizados,dias_disponibles,fecha_inicio_periodo,fecha_fin_periodo,fecha_acreditacion) VALUES (1,'Duplicado',15,0,15,'2026-02-01','2027-01-31','2027-02-01')"))
    escenario(prueba)


@pytest.mark.skipif(PGLITE,reason='PGlite no reproduce la concurrencia real de PostgreSQL')
def test_postgresql_dos_generaciones_simultaneas(escenario):
    async def prueba(factory):
        async with factory.begin() as s:
            await s.execute(text("UPDATE core.empleados SET fecha_ingreso='2024-02-01',estado=TRUE WHERE id_empleado=1"))
        resultados = await asyncio.wait_for(asyncio.gather(generar(factory), generar(factory)), timeout=15)
        assert sorted(len(r.periodos_creados) for r in resultados) == [0, 2]
        async with factory() as s:
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.saldos")) == 3
    escenario(prueba)


@pytest.mark.skipif(PGLITE,reason='PGlite no reproduce la concurrencia real de PostgreSQL')
def test_postgresql_generacion_y_aprobacion_simultaneas(escenario):
    async def prueba(factory):
        async with factory.begin() as s:
            await s.execute(text("UPDATE core.empleados SET fecha_ingreso='2024-02-01',estado=TRUE WHERE id_empleado=1"))
        solicitud = await alta(factory)
        generacion, decision = await asyncio.wait_for(
            asyncio.gather(generar(factory), aprobar(factory, solicitud)), timeout=15,
        )
        assert len(generacion.periodos_creados) == 2 and decision == 201
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_utilizados FROM vacaciones.saldos WHERE id_saldo=1")) == 10
            assert await s.scalar(text("SELECT dias_disponibles FROM vacaciones.saldos WHERE id_saldo=1")) == 5
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.descuentos_por_periodo")) == 1
    escenario(prueba)


async def alta_permiso(factory, fecha='2026-11-02', fin='16:00'):
    from app.modules.vacaciones.permisos.service import crear_permiso
    from app.modules.vacaciones.permisos.schema import PermisoCrear
    async with factory() as s:
        try:
            r = await crear_permiso(s, PermisoCrear(id_empleado=1, fecha=fecha,
                hora_inicio='08:00', hora_fin=fin, motivo='Prueba horas'))
            return r.id_permiso
        except HTTPException as e:
            return -e.status_code


async def aprobar_permiso(factory, identificador):
    from app.modules.vacaciones.permisos.service import decidir_permiso
    async with factory() as s:
        try:
            await decidir_permiso(s, identificador,
                AprobacionCrear(id_aprobador=2, observacion='Revisión TH'), aprobar=True)
            return 200
        except HTTPException as e:
            return e.status_code


def test_postgresql_horas_conversion_integridad_y_migracion_repetida(escenario):
    from sqlalchemy.exc import IntegrityError
    async def prueba(factory):
        a = await alta_permiso(factory, fin='11:00')
        b = await alta_permiso(factory, fecha='2026-11-03', fin='13:00')
        assert a == 1 and b == 2
        assert await aprobar_permiso(factory, b) == 200
        assert await aprobar_permiso(factory, a) == 200
        assert await aprobar_permiso(factory, a) == 409
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_utilizados FROM vacaciones.saldos")) == 1
            assert await s.scalar(text("SELECT sum(dias_descontados) FROM vacaciones.descuentos_por_periodo WHERE id_permiso IS NOT NULL AND tipo_movimiento='DESCUENTO'")) == 1
        for sql in [
            "UPDATE vacaciones.permisos SET total_minutos=1 WHERE id_permiso=1",
            "UPDATE vacaciones.permisos SET minutos_restantes_despues=NULL WHERE id_permiso=1",
            "INSERT INTO vacaciones.descuentos_por_periodo(id_empleado,id_permiso,id_saldo,dias_descontados,es_anticipo) VALUES (2,1,1,1,TRUE)",
            "DELETE FROM vacaciones.permisos WHERE id_permiso=1",
        ]:
            async with factory() as s:
                with pytest.raises(IntegrityError):
                    async with s.begin(): await s.execute(text(sql))
        async with factory() as s:
            c = await s.connection()
            raw = await c.get_raw_connection()
            await raw.driver_connection.execute((Path(__file__).resolve().parents[1]/'sql/06_unificacion_desde_05.sql').read_text())
        async with factory() as s:
            assert await s.scalar(text("SELECT sum(total_minutos) FROM vacaciones.permisos")) == 480
            assert await s.scalar(text("SELECT dias_utilizados FROM vacaciones.saldos")) == 1
    escenario(prueba)


@pytest.mark.skipif(PGLITE, reason='Requiere concurrencia real de PostgreSQL')
def test_postgresql_horas_doble_aprobacion(escenario):
    async def prueba(factory):
        identificador = await alta_permiso(factory)
        resultados = await asyncio.wait_for(asyncio.gather(
            aprobar_permiso(factory, identificador), aprobar_permiso(factory, identificador)), timeout=15)
        assert sorted(resultados) == [200,409]
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_utilizados FROM vacaciones.saldos")) == 1
    escenario(prueba)


@pytest.mark.skipif(PGLITE, reason='Requiere concurrencia real de PostgreSQL')
def test_postgresql_horas_y_vacaciones_compiten_por_ultimo_dia(escenario):
    async def prueba(factory):
        async with factory.begin() as s:
            await s.execute(text('UPDATE vacaciones.saldos SET dias_utilizados=14,dias_disponibles=1'))
        resultados = await asyncio.wait_for(asyncio.gather(
            alta_permiso(factory), alta(factory,'2026-12-01','2026-12-01')), timeout=15)
        assert sum(r in (-409,409) for r in resultados) == 1
        async with factory() as s:
            reservadas = await s.scalar(text("SELECT coalesce(sum(dias_reservados),0) FROM vacaciones.reservas_por_periodo WHERE ambito='VACACIONES' AND estado='ACTIVA'"))
            horas = await s.scalar(text("SELECT coalesce(sum(dias_reservados),0) FROM vacaciones.reservas_por_periodo WHERE ambito='HORAS' AND estado='ACTIVA'"))
            assert reservadas + horas == 1
    escenario(prueba)


async def reversar(factory, identificador, horas=False):
    from app.modules.vacaciones.ajustes.service import ajustar_documento
    from app.modules.vacaciones.ajustes.schema import ReversoCrear
    async with factory() as s:
        try:
            await ajustar_documento(s, identificador, ReversoCrear(id_responsable=2,motivo='Reverso de prueba'), horas=horas)
            return 201
        except HTTPException as e:
            return e.status_code


def test_postgresql_ajuste_vacaciones_con_reemplazo_y_restricciones(escenario):
    from app.modules.vacaciones.ajustes.service import ajustar_documento
    from app.modules.vacaciones.ajustes.schema import CorreccionSolicitudCrear
    from sqlalchemy.exc import IntegrityError
    async def prueba(factory):
        identificador = await alta(factory)
        assert await aprobar(factory, identificador) == 201
        async with factory() as s:
            r = await ajustar_documento(s, identificador, CorreccionSolicitudCrear(
                id_responsable=2,motivo='Fechas revisadas',datos={'fecha_inicio':'2026-11-01','fecha_fin':'2026-11-02','motivo':'Corrección'}), corregir=True)
        assert r.id_solicitud_nueva == 2
        assert await reversar(factory, 1) == 409
        assert await reversar(factory, 2) == 201
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_disponibles FROM vacaciones.saldos")) == 15
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.aprobaciones WHERE tipo_intervencion IN ('REVERSO','CORRECCION')")) == 2
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.aprobaciones WHERE tipo_intervencion='DECISION'")) == 2
        for sql in [
            "UPDATE vacaciones.aprobaciones SET id_empleado=2 WHERE tipo_intervencion='CORRECCION'",
            "UPDATE vacaciones.descuentos_por_periodo SET id_empleado=2 WHERE tipo_movimiento='REINTEGRO'",
            "UPDATE vacaciones.descuentos_por_periodo SET dias_descontados=-1 WHERE tipo_movimiento='REINTEGRO'",
            "DELETE FROM vacaciones.descuentos_por_periodo WHERE id_descuento=1",
            "UPDATE vacaciones.aprobaciones SET id_solicitud_nueva=id_solicitud WHERE tipo_intervencion='CORRECCION'",
        ]:
            async with factory() as s:
                with pytest.raises(IntegrityError):
                    async with s.begin(): await s.execute(text(sql))
    escenario(prueba)


def test_postgresql_reverso_horas_y_migracion_repetida(escenario):
    from app.modules.vacaciones.permisos.contabilidad import consultar_acumulacion
    async def prueba(factory):
        a = await alta_permiso(factory, fin='11:00')
        b = await alta_permiso(factory, fecha='2026-11-03', fin='13:00')
        assert await aprobar_permiso(factory, a) == 200
        assert await aprobar_permiso(factory, b) == 200
        assert await reversar(factory, a, horas=True) == 201
        async with factory() as s:
            aprobados, _, dias, resto, _ = await consultar_acumulacion(s, 1)
            assert (aprobados,dias,resto) == (300,0,300)
            assert await s.scalar(text("SELECT dias_utilizados FROM vacaciones.saldos")) == 0
            c = await s.connection()
            raw = await c.get_raw_connection()
            await raw.driver_connection.execute((Path(__file__).resolve().parents[1]/'sql/06_unificacion_desde_05.sql').read_text())
        assert await reversar(factory, b, horas=True) == 201
        async with factory() as s:
            assert (await consultar_acumulacion(s,1))[:4] == (0,0,0,0)
            assert await s.scalar(text("SELECT sum(dias_descontados) FROM vacaciones.descuentos_por_periodo WHERE tipo_movimiento='REINTEGRO'")) == 1
    escenario(prueba)


@pytest.mark.skipif(PGLITE, reason='Requiere concurrencia real de PostgreSQL')
@pytest.mark.parametrize('horas',[False,True])
def test_postgresql_reverso_simultaneo_no_duplica_devolucion(escenario,horas):
    async def prueba(factory):
        identificador = await alta_permiso(factory) if horas else await alta(factory)
        assert (await aprobar_permiso(factory, identificador) if horas else await aprobar(factory, identificador)) in (200,201)
        resultados = await asyncio.wait_for(asyncio.gather(
            reversar(factory,identificador,horas),reversar(factory,identificador,horas)),timeout=15)
        assert sorted(resultados) == [201,409]
        async with factory() as s:
            assert await s.scalar(text("SELECT dias_disponibles FROM vacaciones.saldos")) == 15
            assert await s.scalar(text("SELECT count(*) FROM vacaciones.aprobaciones WHERE tipo_intervencion IN ('REVERSO','CORRECCION')")) == 1
    escenario(prueba)


@pytest.mark.skipif(PGLITE, reason='Requiere concurrencia real de PostgreSQL')
def test_postgresql_reverso_horas_con_aprobacion_simultanea(escenario):
    from app.modules.vacaciones.permisos.contabilidad import consultar_acumulacion
    async def prueba(factory):
        a = await alta_permiso(factory,fin='11:00')
        assert await aprobar_permiso(factory,a) == 200
        b = await alta_permiso(factory,fecha='2026-11-03',fin='13:00')
        resultados = await asyncio.wait_for(asyncio.gather(
            reversar(factory,a,True),aprobar_permiso(factory,b)),timeout=15)
        assert resultados == [201,200]
        async with factory() as s:
            assert (await consultar_acumulacion(s,1))[:4] == (300,0,0,300)
            assert await s.scalar(text("SELECT dias_utilizados FROM vacaciones.saldos")) == 0
    escenario(prueba)


def test_postgresql_apertura_y_conciliacion(escenario):
    from test_historicos import datos
    from app.modules.vacaciones.historicos.schema import AperturaCrear, AperturaConfirmar
    from app.modules.vacaciones.historicos.service import previsualizar, confirmar, conciliar
    from app.modules.vacaciones.permisos.service import obtener_resumen_horas
    async def prueba(factory):
        async with factory.begin() as s:
            await s.execute(text("DELETE FROM vacaciones.saldos"))
            await s.execute(text("UPDATE core.empleados SET fecha_ingreso='2023-11-15',estado=TRUE WHERE id_empleado=1"))
        d=datos()
        async with factory() as s:
            revision=await previsualizar(s,1,AperturaCrear(**d))
        d['huella_revision']=revision['huella_revision']
        async with factory() as s:
            r=await confirmar(s,1,AperturaConfirmar(**d))
            assert not r['repetida']
        async with factory() as s:
            assert (await confirmar(s,1,AperturaConfirmar(**d)))['repetida']
        async with factory() as s:
            assert (await conciliar(s,1))['coincide']
        async with factory() as s:
            assert (await obtener_resumen_horas(s,1)).minutos_restantes==300
        from sqlalchemy.exc import IntegrityError
        with pytest.raises(IntegrityError):
            async with factory.begin() as s:
                await s.execute(text("UPDATE vacaciones.saldos SET apertura_historica=(SELECT apertura_historica FROM vacaciones.saldos WHERE apertura_historica IS NOT NULL)"))
    escenario(prueba)
