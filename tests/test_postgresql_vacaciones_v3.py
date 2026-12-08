"""Pruebas de vacaciones_v3 en una base temporal de PostgreSQL.

Ejecutar con python -m pytest test_postgresql_vacaciones_v3.py -v.
VACACIONES_TEST_DATABASE_URL: URL postgresql+asyncpg del servidor de ensayo.
VACACIONES_SQL_V3: ruta opcional al DDL consolidado.
El usuario que ejecuta pytest crea bases y, para la prueba de permisos, roles.
"""

import asyncio
import hashlib
import os
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from math import ceil
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def _ddl_consolidado():
    carpeta = Path(__file__).resolve().parent
    nombre = "ITQ_vacaciones_consolidado.sql"
    ruta = os.getenv("VACACIONES_SQL_V3")
    candidatos = [Path(ruta)] if ruta else [
        carpeta / nombre, carpeta / "sql" / nombre, carpeta.parent / "sql" / nombre,
    ]
    for archivo in candidatos:
        if archivo.is_file():
            ddl = archivo.read_text(encoding="utf-8-sig")
            if not re.search(r"(?im)^\s*CREATE\s+SCHEMA\s+vacaciones_v3\s*;", ddl):
                pytest.fail(f"{archivo.resolve()} no crea el esquema vacaciones_v3.")
            return ddl
    pytest.fail("No se encontró el consolidado. Asigna su ruta a VACACIONES_SQL_V3.")


def _sha(etiqueta: str) -> bytes:
    return hashlib.sha256(etiqueta.encode("utf-8")).digest()


@pytest.fixture(scope="module")
def base_de_pruebas():
    url = os.getenv("VACACIONES_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Falta VACACIONES_TEST_DATABASE_URL para la prueba de PostgreSQL.")
    servidor = make_url(url)
    if servidor.drivername != "postgresql+asyncpg":
        pytest.fail("La URL debe usar postgresql+asyncpg.")
    ddl = _ddl_consolidado()
    nombre = "itq_test_" + uuid4().hex
    destino = servidor.set(database=nombre)

    async def administrar(operacion):
        engine = create_async_engine(servidor, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as conn:
                # nombre es un identificador generado exclusivamente por esta ejecución.
                await conn.exec_driver_sql(f'{operacion} DATABASE "{nombre}"')
        finally:
            await engine.dispose()

    async def instalar():
        engine = create_async_engine(destino)
        try:
            async with engine.connect() as conn:
                raw = await conn.get_raw_connection()
                driver = raw.driver_connection
                await driver.execute("""
                    CREATE SCHEMA core;
                    CREATE TABLE core.unidades (id_unidad bigint PRIMARY KEY, nombre text NOT NULL);
                    CREATE TABLE core.empleados (
                        id_empleado bigint PRIMARY KEY, id_unidad bigint NOT NULL REFERENCES core.unidades,
                        cargo text NOT NULL, fecha_ingreso date NOT NULL
                    );
                """)
                # El consolidado contiene BEGIN/COMMIT. Enviarlo íntegro permite crear sus funciones.
                await driver.execute(ddl)
                migracion = Path(__file__).resolve().parents[1] / "sql/15_v3_tramites_pendientes.sql"
                await driver.execute(migracion.read_text(encoding="utf-8"))
                await driver.execute(migracion.with_name("16_v3_correos_documentales.sql").read_text(encoding="utf-8"))
        finally:
            await engine.dispose()
        # Otra conexión debe poder ver el resultado ya confirmado.
        engine = create_async_engine(destino)
        try:
            async with engine.connect() as conn:
                instalado = await conn.scalar(text(
                    "SELECT current_database() = :nombre AND "
                    "to_regclass('vacaciones_v3.solicitudes') IS NOT NULL AND "
                    "to_regclass('vacaciones_v3.documentos_solicitud') IS NOT NULL AND "
                    "to_regprocedure('vacaciones_v3.resumen_saldo(bigint,timestamptz)') IS NOT NULL"
                ), {"nombre": nombre})
                assert instalado, "El DDL no dejó instalada la versión esperada en la base temporal."
        finally:
            await engine.dispose()

    asyncio.run(administrar("CREATE"))
    try:
        asyncio.run(instalar())
        yield destino
    finally:
        asyncio.run(administrar("DROP"))


@pytest.fixture
def escenario_v3(base_de_pruebas):
    async def run(fn):
        engine = create_async_engine(base_de_pruebas, connect_args={"command_timeout": 20})
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("""
                    TRUNCATE
                        vacaciones_v3.correos_documentales,
                        vacaciones_v3.reintegros,
                        vacaciones_v3.cancelaciones_parciales,
                        vacaciones_v3.minutos_convertidos,
                        vacaciones_v3.reversiones_horas,
                        vacaciones_v3.conversiones,
                        vacaciones_v3.respaldos_permiso,
                        vacaciones_v3.cierres_permiso,
                        vacaciones_v3.permisos,
                        vacaciones_v3.archivo_expediente,
                        vacaciones_v3.efectos_documento,
                        vacaciones_v3.resoluciones,
                        vacaciones_v3.intervenciones,
                        vacaciones_v3.versiones,
                        vacaciones_v3.pasos_documento,
                        vacaciones_v3.reservas_por_periodo,
                        vacaciones_v3.documentos_solicitud,
                        vacaciones_v3.feriados_solicitud,
                        vacaciones_v3.solicitudes,
                        vacaciones_v3.creditos_compensatorios,
                        vacaciones_v3.saldos,
                        vacaciones_v3.responsables,
                        vacaciones_v3.pasos_ruta,
                        vacaciones_v3.rutas,
                        vacaciones_v3.archivos,
                        vacaciones_v3.feriados,
                        vacaciones_v3.parametros,
                        core.empleados,
                        core.unidades
                    RESTART IDENTITY RESTRICT
                """))

                hoy = await conn.scalar(text(
                    "SELECT (clock_timestamp() AT TIME ZONE 'America/Guayaquil')::date"
                ))
                mes_inicio = ((hoy.month - 7) % 12) + 1
                anio_inicio = hoy.year if hoy.month > 6 else hoy.year - 1
                dia_inicio = min(hoy.day, 28)
                inicio_actual = date(anio_inicio, mes_inicio, dia_inicio)
                inicio_anterior = date(anio_inicio - 1, mes_inicio, dia_inicio)
                acreditacion_actual = date(anio_inicio + 1, mes_inicio, dia_inicio)

                await conn.execute(text(
                    "INSERT INTO core.unidades(id_unidad, nombre) VALUES (1, 'Administrativa')"
                ))
                await conn.execute(text("""
                    INSERT INTO core.empleados(id_empleado, id_unidad, cargo, fecha_ingreso) VALUES
                        (1, 1, 'Analista', :ingreso),
                        (2, 1, 'Jefe de Área', '2020-01-10'),
                        (3, 1, 'Vicerrector Admin Financiero', '2018-01-10'),
                        (4, 1, 'Analista TH', '2019-01-10')
                """), {"ingreso": inicio_anterior})
                await conn.execute(text("""
                    INSERT INTO vacaciones_v3.parametros(vigente_desde, dias_base, max_anticipo, max_por_solicitud, referencia)
                    VALUES ('2020-01-01', 15, 15, 15, 'Normativa ITQ Vigente')
                """))
                await conn.execute(text("""
                    INSERT INTO vacaciones_v3.responsables(solicitante, rol, empleado) VALUES
                        (1, 'JEFE_INMEDIATO', 2),
                        (1, 'TH', 4),
                        (1, 'VICERRECTOR_ADMIN_FINANCIERO', 3)
                """))
                await conn.execute(text("""
                    INSERT INTO vacaciones_v3.rutas(unidad, cargo, tipo, vigente_desde, perfil, formulario, referencia) VALUES
                        (1, 'Analista', 'VACACIONES', '2020-01-01', 'PERSONAL_ADMINISTRATIVO', 'SOL-TH-005', 'Ruta Normal Admin'),
                        (1, 'Analista', 'ANTICIPADAS', '2020-01-01', 'PERSONAL_ADMINISTRATIVO', 'SOL-TH-008', 'Ruta Anticipo Admin')
                """))
                await conn.execute(text("""
                    INSERT INTO vacaciones_v3.pasos_ruta(ruta, orden, funcion, rol, firma_requerida) VALUES
                        (1, 1, 'AUTORIZACION', 'JEFE_INMEDIATO', true),
                        (1, 2, 'REVISION_TH', 'TH', true),
                        (1, 3, 'FIRMA', 'VICERRECTOR_ADMIN_FINANCIERO', true),
                        (2, 1, 'AUTORIZACION', 'JEFE_INMEDIATO', true),
                        (2, 2, 'REVISION_TH', 'TH', true),
                        (2, 3, 'FIRMA', 'VICERRECTOR_ADMIN_FINANCIERO', true)
                """))
                await conn.execute(text("""
                    INSERT INTO vacaciones_v3.archivos(clave_objeto, sha256)
                    VALUES ('apertura/emp1.pdf', :sha_apertura)
                """), {"sha_apertura": _sha("apertura-emp1")})
                await conn.execute(text("""
                    INSERT INTO vacaciones_v3.saldos(id_empleado, inicio, acreditacion, parametro, dias_asignados, utilizados_apertura, corte_apertura, respaldo_apertura)
                    VALUES
                        (1, :ini_ant, :ini_act, 1, 15, 5, :ini_act, 1),
                        (1, :ini_act, :acr_act, 1, 15, 0, NULL, NULL)
                """), {
                    "ini_ant": inicio_anterior,
                    "ini_act": inicio_actual,
                    "acr_act": acreditacion_actual,
                })

            await fn(factory)
        finally:
            await engine.dispose()

    return lambda fn: asyncio.run(run(fn))


async def _proximo_lunes_habil(session, dias_adelante: int = 14) -> date:
    hoy = await session.scalar(text(
        "SELECT (clock_timestamp() AT TIME ZONE 'America/Guayaquil')::date"
    ))
    objetivo = hoy + timedelta(days=dias_adelante)
    while objetivo.isoweekday() != 1:
        objetivo += timedelta(days=1)
    return objetivo


def test_v3_concurrencia_dos_solicitudes_simultaneas_por_mismo_saldo(escenario_v3):
    async def prueba(factory):
        async def solicitar(sesion, inicio, etiqueta):
            solicitud = await sesion.scalar(text("""
                INSERT INTO vacaciones_v3.solicitudes(id_empleado,tipo,inicio,fin,motivo)
                VALUES (1,'VACACIONES',:ini,:fin,:motivo) RETURNING id
            """), {"ini": inicio, "fin": inicio + timedelta(days=7), "motivo": etiqueta})
            documento = await sesion.scalar(text("""
                SELECT id FROM vacaciones_v3.documentos_solicitud WHERE solicitud=:s
            """), {"s": solicitud})
            archivo = await sesion.scalar(text("""
                INSERT INTO vacaciones_v3.archivos(clave_objeto,sha256) VALUES (:k,:h) RETURNING id
            """), {"k": f"docs/{etiqueta}.pdf", "h": _sha(etiqueta)})
            await sesion.execute(text("""
                INSERT INTO vacaciones_v3.versiones(documento,archivo_base,creado_por) VALUES (:d,:a,1)
            """), {"d": documento, "a": archivo})

        async with factory() as a, factory() as b, factory() as observador:
            async with b.begin():
                pid_b = await b.scalar(text("SELECT pg_backend_pid()"))
                async with a.begin():
                    pid_a = await a.scalar(text("SELECT pg_backend_pid()"))
                    assert pid_a != pid_b
                    inicio = await _proximo_lunes_habil(a)
                    await solicitar(a, inicio, "A")
                    tarea_b = asyncio.create_task(solicitar(b, inicio + timedelta(days=21), "B"))
                    try:
                        async with asyncio.timeout(8):
                            while not await observador.scalar(text(
                                "SELECT CAST(:a AS integer) = ANY(pg_blocking_pids(CAST(:b AS integer)))"
                            ), {"a": pid_a, "b": pid_b}):
                                if tarea_b.done():
                                    await tarea_b
                                    pytest.fail("B terminó sin esperar el bloqueo de A.")
                                await asyncio.sleep(0.02)
                    except BaseException:
                        tarea_b.cancel()
                        await asyncio.gather(tarea_b, return_exceptions=True)
                        raise
                # El COMMIT de A libera exactamente la espera observada en el servidor.
                with pytest.raises(DBAPIError, match="Saldo normal insuficiente") as error:
                    await asyncio.wait_for(tarea_b, timeout=8)
                assert error.value.orig.sqlstate == "P0001"
                await b.rollback()

        async with factory() as s:
            reservado = await s.scalar(text(
                "SELECT total_reservado_acreditado FROM vacaciones_v3.resumen_saldo(1, clock_timestamp())"
            ))
            assert Decimal(reservado) == Decimal("8")

    escenario_v3(prueba)


def test_v3_redondeo_th_en_anticipo_y_rechazo_fuera_de_rango(escenario_v3):
    async def prueba(factory):
        async with factory() as s:
            lunes = await _proximo_lunes_habil(s, 14)
            prop = await s.scalar(text(
                "SELECT proporcional_base_periodo_actual FROM vacaciones_v3.resumen_saldo(1, clock_timestamp())"
            ))
            # La siembra crea aniversarios reales alrededor de seis meses comerciales.
            # En fin de mes el proporcional de hoy puede diferir de 7.5.
            assert Decimal("7") < prop < Decimal("8")
            exacto = await s.scalar(text("""
                SELECT vacaciones_v3.dias_proporcionales(
                    DATE '2025-01-15', DATE '2026-01-15', DATE '2025-07-15', 15)
            """))
            assert exacto == Decimal("7.5")

        with pytest.raises(DBAPIError) as exc_rango:
            async with factory.begin() as s:
                await s.execute(text("""
                    INSERT INTO vacaciones_v3.solicitudes(
                        id_empleado, tipo, inicio, fin, motivo, permite_anticipo, cupo_redondeado_th, redondeado_por
                    ) VALUES (1, 'VACACIONES', :ini, :fin, 'Prueba rango inválido', true, 9, 4)
                """), {"ini": lunes, "fin": lunes + timedelta(days=14)})
        assert "proporcional del anticipo" in str(exc_rango.value)

        with pytest.raises(DBAPIError) as exc_actor:
            async with factory.begin() as s:
                await s.execute(text("""
                    INSERT INTO vacaciones_v3.solicitudes(
                        id_empleado, tipo, inicio, fin, motivo, permite_anticipo, cupo_redondeado_th, redondeado_por
                    ) VALUES (1, 'VACACIONES', :ini, :fin, 'Prueba actor no TH', true, 8, 2)
                """), {"ini": lunes, "fin": lunes + timedelta(days=14)})
        assert "designado por TH" in str(exc_actor.value)

        async with factory.begin() as s:
            row = (await s.execute(text("""
                INSERT INTO vacaciones_v3.solicitudes(
                    id_empleado, tipo, inicio, fin, motivo, permite_anticipo, cupo_redondeado_th, redondeado_por
                ) VALUES (1, 'VACACIONES', :ini, :fin, 'Redondeo TH válido', true, 8, 4)
                RETURNING id, proporcional_calculado, cupo_redondeado_th
            """), {"ini": lunes, "fin": lunes + timedelta(days=14)})).one()

            assert row.proporcional_calculado == prop
            assert Decimal(row.cupo_redondeado_th) == Decimal("8")

            docs = (await s.execute(text(
                "SELECT id, tipo FROM vacaciones_v3.documentos_solicitud WHERE solicitud = :s ORDER BY id"
            ), {"s": row.id})).all()
            for idx, d in enumerate(docs, start=1):
                aid = await s.scalar(text("""
                    INSERT INTO vacaciones_v3.archivos(clave_objeto, sha256)
                    VALUES (:k, :h) RETURNING id
                """), {"k": f"docs/redondeo_{idx}.pdf", "h": _sha(f"redondeo-{idx}")})
                await s.execute(text("""
                    INSERT INTO vacaciones_v3.versiones(documento, archivo_base, creado_por)
                    VALUES (:d, :a, 1)
                """), {"d": d.id, "a": aid})

    escenario_v3(prueba)


def test_v3_privilegios_rol_institucional_sin_superpoderes(escenario_v3):
    async def prueba(factory):
        rol = "itq_app_" + uuid4().hex
        async with factory() as s:
            # Sin commit: se revierten la creación del rol, sus permisos y los datos del caso.
            await s.execute(text(f"CREATE ROLE {rol} NOLOGIN"))
            await s.execute(text(f"GRANT {rol} TO CURRENT_USER"))
            await s.execute(text(f"GRANT USAGE ON SCHEMA core, vacaciones_v3 TO {rol}"))
            await s.execute(text(f"GRANT SELECT ON core.empleados, core.unidades TO {rol}"))
            await s.execute(text(f"""
                GRANT SELECT ON
                    vacaciones_v3.estado_documentos,
                    vacaciones_v3.documentos_solicitud,
                    vacaciones_v3.solicitudes,
                    vacaciones_v3.versiones,
                    vacaciones_v3.pasos_documento,
                    vacaciones_v3.intervenciones,
                    vacaciones_v3.resoluciones,
                    vacaciones_v3.efectos_documento,
                    vacaciones_v3.reservas_por_periodo,
                    vacaciones_v3.saldos,
                    vacaciones_v3.feriados,
                    vacaciones_v3.parametros,
                    vacaciones_v3.rutas,
                    vacaciones_v3.pasos_ruta,
                    vacaciones_v3.responsables,
                    vacaciones_v3.reintegros,
                    vacaciones_v3.creditos_compensatorios,
                    vacaciones_v3.archivos
                TO {rol}
            """))
            await s.execute(text(f"""
                GRANT INSERT (id_empleado, tipo, inicio, fin, motivo, justificacion_plazo, permite_anticipo, cupo_redondeado_th, redondeado_por, sustituye)
                    ON vacaciones_v3.solicitudes TO {rol}
            """))
            await s.execute(text(f"GRANT INSERT (clave_objeto, sha256) ON vacaciones_v3.archivos TO {rol}"))
            await s.execute(text(f"GRANT INSERT (documento, archivo_base, creado_por) ON vacaciones_v3.versiones TO {rol}"))
            await s.execute(text(f"""
                GRANT INSERT (version, documento, orden, actor, registrado_por, decision, medio, entrada, salida, constancia, observacion, entrega_verificada)
                    ON vacaciones_v3.intervenciones TO {rol}
            """))
            await s.execute(text(f"""
                GRANT EXECUTE ON FUNCTION
                    vacaciones_v3.resumen_saldo(bigint, timestamptz),
                    vacaciones_v3.fuentes(bigint, timestamptz, numeric),
                    vacaciones_v3.balance(timestamptz),
                    vacaciones_v3.movimiento_al_corte(timestamptz),
                    vacaciones_v3.verificar_serie(bigint, date),
                    vacaciones_v3.dias_proporcionales(date, date, date, numeric),
                    vacaciones_v3.indice_360(date),
                    vacaciones_v3.dias_laborales(date, date)
                TO {rol}
            """))

            await s.execute(text(f"""
                GRANT EXECUTE ON FUNCTION vacaciones_v3.validar_cruce_ausencias(bigint,vacaciones_v3.clase,date,date) TO {rol}
            """))
            await s.execute(text(f"GRANT SELECT (solicitud,id_empleado,desde) ON vacaciones_v3.permisos TO {rol}"))
            await s.execute(text(f"GRANT SELECT (documento,fecha_goce) ON vacaciones_v3.cancelaciones_parciales TO {rol}"))
            await s.execute(text(f"SET LOCAL ROLE {rol}"))
            for tipo in ("VACACIONES", "PERMISO"):
                await s.execute(text("""
                    SELECT vacaciones_v3.validar_cruce_ausencias(1,:tipo,current_date,current_date)
                """), {"tipo": tipo})
            lunes = await _proximo_lunes_habil(s, 14)

            res = (await s.execute(text(
                "SELECT * FROM vacaciones_v3.resumen_saldo(1, clock_timestamp())"
            ))).one()
            assert Decimal(res.total_disponible) == Decimal("10")

            sol_id = await s.scalar(text("""
                INSERT INTO vacaciones_v3.solicitudes(id_empleado, tipo, inicio, fin, motivo, permite_anticipo)
                VALUES (1, 'VACACIONES', :ini, :fin, 'Flujo rol app', false)
                RETURNING id
            """), {"ini": lunes, "fin": lunes + timedelta(days=2)})
            doc_id = await s.scalar(text(
                "SELECT id FROM vacaciones_v3.documentos_solicitud WHERE solicitud = :s"
            ), {"s": sol_id})
            arch_id = await s.scalar(text("""
                INSERT INTO vacaciones_v3.archivos(clave_objeto, sha256)
                VALUES ('app/rol_v1.pdf', :h) RETURNING id
            """), {"h": _sha("rol-app-v1")})
            await s.execute(text("""
                INSERT INTO vacaciones_v3.versiones(documento, archivo_base, creado_por)
                VALUES (:d, :a, 1)
            """), {"d": doc_id, "a": arch_id})

            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            with pytest.raises(DBAPIError) as denegado:
                async with s.begin_nested():
                    await s.execute(text("UPDATE vacaciones_v3.solicitudes SET motivo = 'Alterado'"))
            assert denegado.value.orig.sqlstate == "42501"

    escenario_v3(prueba)


def test_v3_flujo_mixto_10_normales_aprobados_y_5_anticipados_rechazados(escenario_v3):
    async def prueba(factory):
        async with factory.begin() as s:
            lunes = await _proximo_lunes_habil(s, 14)
            sol_id = await s.scalar(text("""
                INSERT INTO vacaciones_v3.solicitudes(id_empleado, tipo, inicio, fin, motivo, permite_anticipo)
                VALUES (1, 'VACACIONES', :ini, :fin, 'Vacaciones mixtas 10+5', true)
                RETURNING id
            """), {"ini": lunes, "fin": lunes + timedelta(days=14)})

            docs = (await s.execute(text("""
                SELECT id, tipo, inicio, fin, dias
                FROM vacaciones_v3.documentos_solicitud
                WHERE solicitud = :s
                ORDER BY id
            """), {"s": sol_id})).all()

            assert len(docs) == 2
            doc_norm, doc_ant = docs
            assert doc_norm.tipo == "VACACIONES" and Decimal(doc_norm.dias) == Decimal("10")
            assert doc_ant.tipo == "ANTICIPADAS" and Decimal(doc_ant.dias) == Decimal("5")
            assert doc_norm.fin < doc_ant.inicio

            a_norm = await s.scalar(text("""
                INSERT INTO vacaciones_v3.archivos(clave_objeto, sha256)
                VALUES ('mixto/norm_v1.pdf', :h) RETURNING id
            """), {"h": _sha("mixto-norm-v1")})
            v_norm = await s.scalar(text("""
                INSERT INTO vacaciones_v3.versiones(documento, archivo_base, creado_por)
                VALUES (:d, :a, 1) RETURNING id
            """), {"d": doc_norm.id, "a": a_norm})

            a_ant = await s.scalar(text("""
                INSERT INTO vacaciones_v3.archivos(clave_objeto, sha256)
                VALUES ('mixto/ant_v1.pdf', :h) RETURNING id
            """), {"h": _sha("mixto-ant-v1")})
            v_ant = await s.scalar(text("""
                INSERT INTO vacaciones_v3.versiones(documento, archivo_base, creado_por)
                VALUES (:d, :a, 1) RETURNING id
            """), {"d": doc_ant.id, "a": a_ant})

        async with factory.begin() as s:
            entrada = a_norm
            for orden, actor in [(1, 2), (2, 4), (3, 3)]:
                salida = await s.scalar(text("""
                    INSERT INTO vacaciones_v3.archivos(clave_objeto, sha256)
                    VALUES (:k, :h) RETURNING id
                """), {"k": f"mixto/norm_paso_{orden}.pdf", "h": _sha(f"mixto-norm-paso-{orden}")})
                await s.execute(text("""
                    INSERT INTO vacaciones_v3.intervenciones(
                        version, documento, orden, actor, registrado_por, decision, medio,
                        entrada, salida, constancia, entrega_verificada
                    ) VALUES (
                        :v, :d, :o, :act, :act, 'CONFORME', 'ELECTRONICA',
                        :ent, :sal, :const, :entrega
                    )
                """), {
                    "v": v_norm,
                    "d": doc_norm.id,
                    "o": orden,
                    "act": actor,
                    "ent": entrada,
                    "sal": salida,
                    "const": f"FIRMA-NORM-{orden}",
                    "entrega": (orden == 1),
                })
                entrada = salida

        async with factory.begin() as s:
            salida_1 = await s.scalar(text("""
                INSERT INTO vacaciones_v3.archivos(clave_objeto, sha256)
                VALUES ('mixto/ant_paso_1.pdf', :h) RETURNING id
            """), {"h": _sha("mixto-ant-paso-1")})
            await s.execute(text("""
                INSERT INTO vacaciones_v3.intervenciones(
                    version, documento, orden, actor, registrado_por, decision, medio,
                    entrada, salida, constancia, entrega_verificada
                ) VALUES (:v, :d, 1, 2, 2, 'CONFORME', 'ELECTRONICA', :ent, :sal, 'FIRMA-ANT-1', true)
            """), {"v": v_ant, "d": doc_ant.id, "ent": a_ant, "sal": salida_1})

            await s.execute(text("""
                INSERT INTO vacaciones_v3.intervenciones(
                    version, documento, orden, actor, registrado_por, decision, medio,
                    entrada, salida, constancia, observacion, entrega_verificada
                ) VALUES (:v, :d, 2, 4, 4, 'RECHAZADA', 'ELECTRONICA', :ent, :ent, 'RECHAZO-TH', 'No procede anticipo', false)
            """), {"v": v_ant, "d": doc_ant.id, "ent": salida_1})

        async with factory() as s:
            estados = (await s.execute(text("""
                SELECT tipo, decision_documental, efecto, causa
                FROM vacaciones_v3.estado_documentos
                WHERE solicitud = :s
                ORDER BY id
            """), {"s": sol_id})).all()

            assert estados[0].tipo == "VACACIONES"
            assert estados[0].decision_documental == "APROBADA"
            assert estados[0].efecto == "APLICADO"
            assert estados[0].causa == "APROBADA"

            assert estados[1].tipo == "ANTICIPADAS"
            assert estados[1].decision_documental == "RECHAZADA"
            assert estados[1].efecto == "LIBERADO"
            assert estados[1].causa == "RECHAZADA"

            resumen = (await s.execute(text(
                "SELECT * FROM vacaciones_v3.resumen_saldo(1, clock_timestamp())"
            ))).one()
            assert Decimal(resumen.total_disponible) == Decimal("0")
            assert Decimal(resumen.total_reservado_acreditado) == Decimal("0")
            assert Decimal(resumen.total_reservado_anticipo) == Decimal("0")

    escenario_v3(prueba)

def test_api_resumen_consolidado_al_corte(escenario_v3):
    from httpx import ASGITransport, AsyncClient

    from app.main import crear_app

    async def comprobar(factory):
        app = crear_app()
        app.state.sesiones = factory
        ruta = "/api/v2/vacaciones/saldos"
        async with factory.begin() as sesion:
            await sesion.execute(text("""
                INSERT INTO vacaciones_v3.creditos_compensatorios
                    (id_empleado, evento, fecha_evento, dias, otorgado_por)
                VALUES (1, 'Jornada institucional', CURRENT_DATE - 1, 2, 4)
            """))
            apertura = await sesion.scalar(text(
                "SELECT min(acreditacion) FROM vacaciones_v3.saldos WHERE id_empleado=1"
            ))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as cliente:
            assert (await cliente.get(f"{ruta}/1/resumen")).status_code == 401
            app.state.actor_vacaciones_local = 1
            respuesta = await cliente.get(f"{ruta}/1/resumen")
            assert respuesta.status_code == 200, respuesta.text
            saldo = respuesta.json()
            assert Decimal(saldo["total_disponible"]) == 12
            assert Decimal(saldo["compensatorios_libres"]) == 2
            assert 0 < Decimal(saldo["total_anticipable"]) < 15
            anterior, = saldo["periodos_acreditados"]
            en_curso, = saldo["periodos_no_acreditados"]
            assert Decimal(anterior["dias_libres_acreditados"]) == 10
            assert Decimal(en_curso["dias_libres_acreditados"]) == 0

            historico = await cliente.get(f"{ruta}/1/resumen", params={"fecha_consulta": apertura})
            assert historico.status_code == 200
            assert Decimal(historico.json()["total_disponible"]) == 10
            assert Decimal(historico.json()["total_anticipable"]) == 0
            app.state.actor_vacaciones_local = 4
            consulta_th = await cliente.get(f"{ruta}/1/resumen", params={"fecha_consulta": apertura})
            assert consulta_th.status_code == 200 and consulta_th.json() == historico.json()
            assert (await cliente.get(f"{ruta}/2/resumen")).status_code == 403
            app.state.actor_vacaciones_local = 2
            assert (await cliente.get(f"{ruta}/1/resumen")).status_code == 403
            assert (await cliente.get(f"{ruta}/2/resumen")).status_code == 409
            app.state.actor_vacaciones_local = 999
            assert (await cliente.get(f"{ruta}/999/resumen")).status_code == 404
            assert (await cliente.get(f"{ruta}/0/resumen")).status_code == 422

    escenario_v3(comprobar)


def _preparar_pdf(tmp_path, etiqueta):
    # Documento PDF mínimo de una página con xref válida.
    contenido = [b"<< /Type /Catalog /Pages 2 0 R >>",
                 b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                 b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>"]
    pdf = bytearray(b"%PDF-1.4\n%" + etiqueta.encode() + b"\n")
    offsets = []
    for i, objeto in enumerate(contenido, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{i} 0 obj\n".encode() + objeto + b"\nendobj\n")
    posicion = len(pdf)
    pdf.extend(b"xref\n0 4\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(f"{offset:010} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n{posicion}\n%%EOF\n".encode())
    huella = hashlib.sha256(pdf).hexdigest()
    archivo = tmp_path / "vacaciones" / "1" / f"{huella}.pdf"
    archivo.parent.mkdir(parents=True, exist_ok=True)
    archivo.write_bytes(pdf)
    return huella


def fuente_saldo(saldo, dias, utilizados, disponibles):
    return {"id_saldo": saldo, "dias": str(dias), "utilizados": str(utilizados),
            "disponibles": str(disponibles)}


def test_api_crear_solicitud_y_reservar_tramos(escenario_v3, tmp_path):
    """El mismo cliente observa las reservas tras el commit y el saldo inicial tras un error."""
    from httpx import ASGITransport, AsyncClient

    from app.main import crear_app
    from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF

    async def comprobar(factory):
        app = crear_app()
        app.state.sesiones = factory
        app.state.lector_pdf = DirectorioPDF(tmp_path)

        async with factory() as sesion:
            lunes = await _proximo_lunes_habil(sesion)
        inicio = lunes.isoformat()
        fin = (lunes + timedelta(days=14)).isoformat()
        normal = dict(sha256=_preparar_pdf(tmp_path, "normal"), inicio=inicio,
                      fin=(lunes + timedelta(days=9)).isoformat(), dias=10)
        anticipo = dict(sha256=_preparar_pdf(tmp_path, "anticipo"), inicio=(lunes + timedelta(days=10)).isoformat(),
                        fin=fin, dias=5)
        async with factory() as sesion:
            cupo = await sesion.scalar(text("SELECT total_anticipable FROM vacaciones_v3.resumen_saldo(1,now())"))
        normal["fuentes_previstas"] = [fuente_saldo(1, 10, 5, 0)]
        anticipo["fuentes_previstas"] = [fuente_saldo(2, 5, 0, cupo-5)]
        formularios = {"VACACIONES": normal, "ANTICIPADAS": anticipo}
        datos = dict(id_empleado=1, fecha_inicio=inicio, fecha_fin=fin, motivo="Vacaciones",
                     permite_anticipo=True, documentos=formularios)
        ruta = "/api/v2/vacaciones/solicitudes"
        resumen = "/api/v2/vacaciones/saldos/1/resumen"

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as cliente:
            async def enviar(**cambios):
                return await cliente.post(ruta, json={**datos, **cambios})

            assert (await enviar()).status_code == 401
            app.state.actor_vacaciones_local = 1
            assert (await enviar(cupo_redondeado_th=8)).status_code == 403
            inexistente = {**normal, "sha256": "0" * 64}
            assert (await enviar(documentos={"VACACIONES": inexistente})).status_code == 422
            corrupto = tmp_path / "vacaciones" / "1" / ("0" * 64 + ".pdf")
            corrupto.write_bytes(b"%PDF-1.4 distinto")
            assert (await enviar(documentos={"VACACIONES": inexistente})).status_code == 409
            antes = (await cliente.get(resumen)).json()
            falta = await enviar(documentos={"VACACIONES": normal})
            assert falta.status_code == 409, falta.text
            assert Decimal(falta.json()["detail"]["tramos"]["ANTICIPADAS"]["dias"]) == 5
            assert (await enviar(documentos={**formularios, "ANTICIPADAS": {**anticipo, "dias": 4}})).status_code == 409
            # DDL rechaza el hash repetido al registrar la segunda versión: ya se insertó la primera.
            assert (await enviar(documentos={**formularios, "ANTICIPADAS": {**anticipo, "sha256": normal["sha256"]}})).status_code == 409
            assert (await cliente.get(resumen)).json() == antes
            async with factory() as sesion:
                for tabla in ("solicitudes", "documentos_solicitud", "versiones", "reservas_por_periodo"):
                    assert await sesion.scalar(text(f"SELECT count(*) FROM vacaciones_v3.{tabla}")) == 0
                assert await sesion.scalar(text("SELECT count(*) FROM vacaciones_v3.archivos")) == 1  # apertura

            alta = await enviar()
            assert alta.status_code == 201, alta.text
            peticion = alta.json()
            detalle = ruta + f'/{peticion["id_solicitud"]}/resultado'
            lista = ruta + "/empleados/1"
            # Mismo ID en un esquema antiguo dentro de la base desechable.
            async with factory.begin() as sesion:
                await sesion.execute(text("CREATE SCHEMA vacaciones"))
                await sesion.execute(text("CREATE TABLE vacaciones.solicitudes (id_solicitud bigint, motivo text)"))
                await sesion.execute(text("INSERT INTO vacaciones.solicitudes VALUES (:id, 'LEGADO')"),
                                     {"id": peticion["id_solicitud"]})
            for actor_lector in (1, 4):
                app.state.actor_vacaciones_local = actor_lector
                fila, = (await cliente.get(lista)).json()
                assert fila["id_solicitud"] == peticion["id_solicitud"] and fila["motivo"] == datos["motivo"]
                cabecera = (await cliente.get(detalle)).json()
                assert cabecera["presentada_en"] == peticion["presentada_en"] and cabecera["motivo"] == datos["motivo"]
                assert [t["id_documento"] for t in cabecera["tramos"]] == [t["id_documento"] for t in fila["documentos"]]
                assert (await cliente.get(lista, params={"desplazamiento":1})).json() == []
            app.state.actor_vacaciones_local = 2
            assert (await cliente.get(detalle)).status_code == 404
            assert (await cliente.get(lista)).status_code == 403
            app.state.actor_vacaciones_local = 1
            assert peticion["dias_computados"] == 15
            for tramo in peticion["documentos"]:
                declarado = formularios[tramo["tipo"]]
                assert tramo["sha256"] == declarado["sha256"]
                assert tramo["inicio"] == declarado["inicio"] and tramo["fin"] == declarado["fin"]
                assert tramo["numero_version"] == 1
                assert sum(Decimal(r["dias"]) for r in tramo["reservas"]) == declarado["dias"]
            assert {t["tipo"] for t in peticion["documentos"]} == set(formularios)
            assert (await enviar()).status_code == 409  # reintento sobre las mismas fechas
            despues = (await cliente.get(resumen)).json()
            assert Decimal(despues["total_disponible"]) == 0
            assert Decimal(despues["total_reservado_acreditado"]) == 10
            assert Decimal(despues["total_reservado_anticipo"]) == 5
            assert Decimal(antes["total_anticipable"]) - Decimal(despues["total_anticipable"]) == 5
            assert despues["periodos_acreditados"][0]["dias_utilizados"] == antes["periodos_acreditados"][0]["dias_utilizados"]
            async with factory() as sesion:
                filas = (await sesion.execute(text("""
                    SELECT d.tipo::text AS tipo, encode(a.sha256, 'hex') AS huella
                    FROM vacaciones_v3.documentos_solicitud d
                    JOIN vacaciones_v3.versiones v ON v.documento=d.id
                    JOIN vacaciones_v3.archivos a ON a.id=v.archivo_base
                    WHERE d.solicitud=:id
                """), {"id": peticion["id_solicitud"]})).all()
                assert dict(filas) == {t: f["sha256"] for t, f in formularios.items()}

    escenario_v3(comprobar)


def test_api_normal_multiperiodo_y_anticipo_solo(escenario_v3, tmp_path):
    from httpx import ASGITransport, AsyncClient

    from app.main import crear_app
    from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF

    async def comprobar(factory):
        app = crear_app()
        app.state.sesiones = factory
        app.state.lector_pdf = DirectorioPDF(tmp_path)
        app.state.actor_vacaciones_local = 1
        async with factory.begin() as sesion:
            lunes = await _proximo_lunes_habil(sesion)
            await sesion.execute(text("""
                UPDATE core.empleados SET fecha_ingreso=fecha_ingreso - interval '1 year'
                WHERE id_empleado=1
            """))
            viejo = await sesion.scalar(text("""
                INSERT INTO vacaciones_v3.saldos (id_empleado,inicio,acreditacion,parametro,dias_asignados,
                    utilizados_apertura,corte_apertura,respaldo_apertura)
                SELECT 1, fecha_ingreso, fecha_ingreso + interval '1 year', 1, 15,
                       12, fecha_ingreso + interval '1 year', 1 FROM core.empleados WHERE id_empleado=1
                RETURNING id_saldo
            """))
            credito = await sesion.scalar(text("""
                INSERT INTO vacaciones_v3.creditos_compensatorios(id_empleado, evento, fecha_evento, dias, otorgado_por)
                VALUES (1, 'Jornada especial', CURRENT_DATE - 1, 2, 4) RETURNING id
            """))
        ruta = "/api/v2/vacaciones/solicitudes"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as cliente:
            inicio = lunes.isoformat()
            fin = (lunes + timedelta(days=14)).isoformat()
            datos = dict(id_empleado=1, fecha_inicio=inicio, fecha_fin=fin, motivo="Descanso",
                         documentos={"VACACIONES": dict(sha256=_preparar_pdf(tmp_path, "ordinario"),
                                                        inicio=inicio, fin=fin, dias=15, fuentes_previstas=[
                                                            fuente_saldo(viejo,3,12,0),
                                                            {"id_credito":credito,"dias":2,"utilizados":0,"disponibles":0},
                                                            fuente_saldo(1,10,5,0)])})
            respuesta = await cliente.post(ruta, json=datos)
            assert respuesta.status_code == 201, respuesta.text
            normal, = respuesta.json()["documentos"]
            antiguo, compensatorio, actual = normal["reservas"]
            assert antiguo["id_saldo"] == viejo and Decimal(antiguo["dias"]) == 3
            assert compensatorio["id_credito"] == credito and Decimal(compensatorio["dias"]) == 2
            assert actual["id_saldo"] != viejo and Decimal(actual["dias"]) == 10

            # Las conformidades se cargan en el escenario aislado; se consulta por la API del titular.
            entrada = normal["id_archivo"]
            async with factory.begin() as sesion:
                for orden, actor in enumerate((2, 4, 3), 1):
                    salida = await sesion.scalar(text("""
                        INSERT INTO vacaciones_v3.archivos(clave_objeto,sha256)
                        VALUES (:clave,:huella) RETURNING id
                    """), {"clave": f"test/multiperiodo/{orden}", "huella": _sha(f"multi-{orden}")})
                    await sesion.execute(text("""
                        INSERT INTO vacaciones_v3.intervenciones
                            (version, documento, orden, actor, registrado_por, decision, medio,
                             entrada, salida, constancia, entrega_verificada)
                        VALUES (:version,:doc,:orden,:actor,:actor,'CONFORME','ELECTRONICA',
                                :entrada,:salida,'Ensayo',:entrega)
                    """), {"version": normal["id_version"], "doc": normal["id_documento"], "orden": orden,
                           "actor": actor, "entrada": entrada, "salida": salida, "entrega": orden == 1})
                    entrada = salida
            url_resultado = f'{ruta}/{respuesta.json()["id_solicitud"]}/resultado'
            resuelto, = (await cliente.get(url_resultado)).json()["tramos"]
            assert resuelto["efecto"] == "APLICADO"
            assert [(f["id_saldo"], f["id_credito"], Decimal(f["dias_consumidos"])) for f in resuelto["fuentes"]] == [
                (viejo, None, 3), (None, credito, 2), (actual["id_saldo"], None, 10)
            ]
            saldo_final = (await cliente.get("/api/v2/vacaciones/saldos/1/resumen")).json()
            assert Decimal(saldo_final["total_reservado_acreditado"]) == Decimal(saldo_final["compensatorios_libres"]) == 0

            app.state.actor_vacaciones_local = 4  # TH designado en el escenario.
            resumen = (await cliente.get("/api/v2/vacaciones/saldos/1/resumen")).json()
            cupo = ceil(Decimal(resumen["proporcional_base_periodo_actual"]))
            dia = (lunes + timedelta(days=21)).isoformat()
            datos.update(fecha_inicio=dia, fecha_fin=dia, permite_anticipo=True, cupo_redondeado_th=cupo,
                         documentos={"ANTICIPADAS": dict(sha256=_preparar_pdf(tmp_path, "superior"),
                                                        inicio=dia, fin=dia, dias=1, fuentes_previstas=[fuente_saldo(2,1,0,cupo-1)])})
            respuesta = await cliente.post(ruta, json=datos)
            assert respuesta.status_code == 201, respuesta.text
            solicitud = respuesta.json()
            ant, = solicitud["documentos"]
            assert ant["tipo"] == "ANTICIPADAS" and Decimal(ant["dias"]) == 1
            assert Decimal(solicitud["cupo_redondeado_th"]) == cupo
            async with factory() as sesion:
                assert await sesion.scalar(text("""
                    SELECT redondeado_por FROM vacaciones_v3.solicitudes WHERE id=:id
                """), {"id": solicitud["id_solicitud"]}) == 4

            cancelaciones = f'/api/v2/vacaciones/documentos/{normal["id_documento"]}/cancelaciones-parciales'
            fecha_comp = (lunes + timedelta(days=3)).isoformat()
            cancelacion = {"fecha_goce": fecha_comp, "autoriza": 2, "motivo": "Retorno al trabajo registrado por TH"}
            assert (await cliente.post(cancelaciones,json={**cancelacion,"autoriza":3})).status_code == 409
            registrada = await cliente.post(cancelaciones,json=cancelacion)
            assert registrada.status_code == 200, registrada.text
            assert registrada.json() == (await cliente.post(cancelaciones,json=cancelacion)).json()
            devolucion, = registrada.json()["devoluciones"]
            assert devolucion["id_credito"] == credito and Decimal(devolucion["dias"]) == 1
            eventos = (await cliente.get("/api/v2/vacaciones/ajustes/empleados/1")).json()
            devolucion_hist, = [m for m in eventos if m["tipo"] == "REINTEGRO"]
            cancelacion_hist, = [m for m in eventos if m["tipo"] == "CANCELACION_FECHA"]
            assert devolucion_hist["documentos"] == [normal["id_documento"]]
            assert devolucion_hist["id_credito"] == credito
            assert devolucion_hist["id_cancelacion"] == cancelacion_hist["id_movimiento"]
            assert len((await cliente.get(cancelaciones)).json()) == 1
            async with factory() as sesion:
                # El reintegro libera solo ese día del tramo aplicado.
                await _comprobar_fecha_para_permiso(sesion, lunes + timedelta(days=3), activa=False)
                await _comprobar_fecha_para_permiso(sesion, lunes + timedelta(days=4), activa=True)
            saldo = (await cliente.get("/api/v2/vacaciones/saldos/1/resumen")).json()
            assert Decimal(saldo["compensatorios_libres"]) == Decimal(saldo["total_disponible"]) == 1
            app.state.actor_vacaciones_local = 1
            resuelto, = (await cliente.get(url_resultado)).json()["tramos"]
            assert Decimal(resuelto["fuentes"][1]["dias_reintegrados"]) == 1
            assert (await cliente.post(cancelaciones,json=cancelacion)).status_code == 403

    escenario_v3(comprobar)


@pytest.mark.parametrize("desenlace", ["rechazar_anticipo", "rechazar_normal", "rechazar_normal_primero", "aprobar_ambos"])
def test_api_intervenciones_versiones_y_efectos(escenario_v3, tmp_path, desenlace):
    from httpx import ASGITransport, AsyncClient

    from app.main import crear_app
    from app.modules.vacaciones.documentos.firmas import FirmaInvalida
    from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF

    class VerificadorDeEnsayo:
        """En el ensayo cada constancia se emite para una única tupla precargada."""
        def __init__(self):
            self.constancias = {}

        async def verificar(self, evidencia, lector):
            with lector.abrir(evidencia.entrada.clave) as entrada, lector.abrir(evidencia.salida.clave) as salida:
                clave = (evidencia.documento, evidencia.version, evidencia.orden, evidencia.actor,
                         evidencia.decision, evidencia.medio, hashlib.sha256(entrada.read()).hexdigest(),
                         hashlib.sha256(salida.read()).hexdigest())
            if clave not in self.constancias:
                raise FirmaInvalida()
            return self.constancias[clave]

    async def comprobar(factory):
        verificador = VerificadorDeEnsayo()
        app = crear_app(verificador_firmas=verificador)
        app.state.sesiones = factory
        app.state.lector_pdf = DirectorioPDF(tmp_path)
        identidad = None

        @app.middleware("http")
        async def identidad_de_ensayo(request, siguiente):
            request.state.id_empleado_autenticado = identidad
            return await siguiente(request)

        async with factory() as s:
            lunes = await _proximo_lunes_habil(s)
        normal = _preparar_pdf(tmp_path, "normal-inicial")
        anticipo = _preparar_pdf(tmp_path, "anticipo-inicial")
        base = "/api/v2/vacaciones"
        ruta_saldo = base + "/saldos/1/resumen"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as c:
            identidad = 1
            inicio = lunes.isoformat()
            fin = (lunes + timedelta(days=14)).isoformat()
            cupo = Decimal((await c.get(ruta_saldo)).json()["total_anticipable"])
            alta = await c.post(base + "/solicitudes", json={
                "id_empleado": 1, "fecha_inicio": inicio, "fecha_fin": fin, "motivo": "Prueba",
                "permite_anticipo": True, "documentos": {
                    "VACACIONES": {"inicio": inicio, "fin": (lunes + timedelta(days=9)).isoformat(),
                                    "dias": 10, "sha256": normal, "fuentes_previstas": [fuente_saldo(1,10,5,0)]},
                    "ANTICIPADAS": {"inicio": (lunes + timedelta(days=10)).isoformat(), "fin": fin,
                                     "dias": 5, "sha256": anticipo, "fuentes_previstas": [fuente_saldo(2,5,0,cupo-5)]},
                }})
            assert alta.status_code == 201, alta.text
            n, a = alta.json()["documentos"]
            doc = base + f'/documentos/{n["id_documento"]}'
            doc_ant = base + f'/documentos/{a["id_documento"]}'
            resultado_url = base + f'/solicitudes/{alta.json()["id_solicitud"]}/resultado'
            avisos_url = base + "/solicitudes/mis-avisos"
            resultado = await c.get(resultado_url)
            assert resultado.status_code == 200, resultado.text
            normal_pendiente, anticipo_pendiente = resultado.json()["tramos"]
            assert Decimal(normal_pendiente["fuentes"][0]["dias_reservados"]) == 10
            assert Decimal(anticipo_pendiente["fuentes"][0]["dias_reservados"]) == 5
            assert (await c.get(avisos_url)).json() == []
            inicial = n["id_version"]
            saldo_reservado = (await c.get(ruta_saldo)).json()

            async def paso(url, version, **body):
                return await c.post(f"{url}/versiones/{version}/intervenciones", json=body)

            async def firmar(url, tramo, version, orden, actor, entrada, medio="ELECTRONICA"):
                nonlocal identidad
                identidad = actor
                salida = _preparar_pdf(tmp_path, f"{version}-firma-{orden}")
                verificador.constancias[(tramo, version, orden, actor, "CONFORME", medio, entrada, salida)] = f"ITQ/{version}/{orden}"
                datos = dict(orden=orden, decision="CONFORME", medio=medio, sha256_entrada=entrada,
                             sha256_salida=salida, entrega_verificada=orden == 1)
                if desenlace == "aprobar_ambos" and url == doc and orden == 3:
                    respuestas = await asyncio.gather(paso(url, version, **datos), paso(url, version, **datos))
                    assert sorted(r.status_code for r in respuestas) == [201, 409]
                    resultado = next(r for r in respuestas if r.status_code == 201)
                else:
                    resultado = await paso(url, version, **datos)
                assert resultado.status_code == 201, resultado.text
                ultima = resultado.json()["versiones"][-1]["intervenciones"][-1]
                assert ultima["actor"] == ultima["registrado_por"] == actor
                assert ultima["sha256_entrada"] == entrada and ultima["sha256_salida"] == salida
                assert ultima["constancia"] == f"ITQ/{version}/{orden}"
                return salida

            identidad = None
            assert (await c.get(doc)).status_code == 401
            assert (await c.get(avisos_url)).status_code == 401
            identidad = 999
            assert (await c.get(doc)).status_code == 404
            assert (await c.get(resultado_url)).status_code == 404
            assert (await c.get(avisos_url)).json() == []
            identidad = 1
            estado = (await c.get(doc)).json()
            assert estado["siguiente_paso"]["actor"] == 2
            observar = dict(orden=1, decision="OBSERVADA", medio="CHECK", sha256_entrada=normal,
                            observacion="Corregir el contenido del formulario.")
            assert (await paso(doc, inicial, **observar)).status_code == 403
            identidad = 2
            assert (await paso(doc, inicial, **{**observar, "orden": 2})).status_code == 409
            assert (await paso(doc, inicial, **{**observar, "actor": 4})).status_code == 422
            assert (await paso(doc, inicial, **{**observar, "sha256_entrada": anticipo})).status_code == 409
            if desenlace == "rechazar_normal_primero":
                rechazo = {**observar, "decision": "RECHAZADA"}
                assert (await paso(doc, inicial, **rechazo)).status_code == 201
                assert (await paso(doc, inicial, **rechazo)).status_code == 409
                identidad = 1
                normal_fin, anticipo_fin = (await c.get(resultado_url)).json()["tramos"]
                assert normal_fin["motivo_decision"] == rechazo["observacion"]
                assert anticipo_fin["decision_documental"] is None
                await _comprobar_circuito_liberado(factory, a)
                assert anticipo_fin["id_documento_origen"] == n["id_documento"]
                assert anticipo_fin["causa"] == "REQUIERE_NUEVA_SOLICITUD"
                assert Decimal(anticipo_fin["fuentes"][0]["dias_liberados"]) == 5
                assert len((await c.get(avisos_url)).json()) == 2
                saldo = (await c.get(ruta_saldo)).json()
                assert Decimal(saldo["total_disponible"]) == 10
                assert Decimal(saldo["total_reservado_anticipo"]) == 0
                return
            if desenlace in ("rechazar_normal", "aprobar_ambos"):
                # Incluso aprobado documentalmente, el anticipo espera la decisión del normal.
                entrada = anticipo
                for orden, actor in enumerate((2, 4, 3), 1):
                    entrada = await firmar(doc_ant, a["id_documento"], a["id_version"], orden, actor, entrada)
                pendiente = (await c.get(doc_ant)).json()
                assert (pendiente["decision_documental"], pendiente["efecto"]) == ("APROBADA", "PENDIENTE")
                identidad = 4
                acuse = {"referencia_fisica": "Caja 5 / anticipo", "sha256": entrada}
                assert (await c.post(doc_ant + "/archivo", json=acuse)).status_code == 409
                identidad = 1
                assert (await c.get(avisos_url)).json() == []
                normal_fin, anticipo_fin = (await c.get(resultado_url)).json()["tramos"]
                assert anticipo_fin["decision_documental"] == "APROBADA" and anticipo_fin["efecto"] == "PENDIENTE"
                assert Decimal(anticipo_fin["fuentes"][0]["dias_reservados"]) == 5
                if desenlace == "aprobar_ambos":
                    entrada = normal
                    for orden, actor in enumerate((2, 4, 3), 1):
                        entrada = await firmar(doc, n["id_documento"], inicial, orden, actor, entrada)
                    identidad = 1
                    tramos = (await c.get(resultado_url)).json()["tramos"]
                    assert [Decimal(t["fuentes"][0]["dias_consumidos"]) for t in tramos] == [10, 5]
                    assert all(t["efecto"] == "APLICADO" for t in tramos)
                    identidad = 4
                    archivo = await c.post(doc_ant + "/archivo", json=acuse)
                    assert archivo.status_code == 200, archivo.text
                    assert (await c.post(doc_ant + "/archivo", json=acuse)).json() == archivo.json()
                    identidad = 1
                    assert len((await c.get(avisos_url)).json()) == 2
                    saldo = (await c.get(ruta_saldo)).json()
                    assert Decimal(saldo["total_reservado_anticipo"]) == 0
                    assert Decimal(saldo["periodos_no_acreditados"][0]["dias_utilizados"]) == 5
                    return
                identidad = 2
                assert (await paso(doc, inicial, **{**observar, "decision": "RECHAZADA"})).status_code == 201
                liberado = (await c.get(doc_ant)).json()
                assert (liberado["efecto"], liberado["causa"]) == ("LIBERADO", "REQUIERE_NUEVA_SOLICITUD")
                identidad = 4
                assert (await c.post(doc_ant + "/archivo", json=acuse)).status_code == 409
                assert (await c.get(doc_ant + "/archivo")).status_code == 404
                async with factory() as s:
                    with pytest.raises(DBAPIError, match="efecto aplicado"):
                        await s.execute(text("""
                            INSERT INTO vacaciones_v3.archivo_expediente
                                (documento,pdf_final,referencia_fisica,archivado_por)
                            SELECT documento,archivo_final,'Caja 5',4 FROM vacaciones_v3.resoluciones
                            WHERE documento=:doc
                        """), {"doc": a["id_documento"]})
                saldo = (await c.get(ruta_saldo)).json()
                assert Decimal(saldo["total_disponible"]) == 10
                assert Decimal(saldo["total_reservado_anticipo"]) == 0
                assert saldo["periodos_acreditados"][0]["dias_utilizados"] == saldo_reservado["periodos_acreditados"][0]["dias_utilizados"]
                identidad = 1
                aviso = next(t for t in (await c.get(avisos_url)).json() if t["tipo"] == "ANTICIPADAS")
                assert aviso["causa"] == "REQUIERE_NUEVA_SOLICITUD"
                assert "nueva solicitud" in aviso["mensaje"]
                assert aviso["decision_documental"] == "APROBADA" and aviso["efecto"] == "LIBERADO"
                return

            visto = dict(orden=1, decision="CONFORME", medio="ELECTRONICA", sha256_entrada=normal,
                         sha256_salida=_preparar_pdf(tmp_path, "salida-sin-constancia"))
            assert (await paso(doc, inicial, **visto)).status_code == 422  # falta el visto bueno
            visto["entrega_verificada"] = True
            app.state.verificador_firmas = None
            assert (await paso(doc, inicial, **visto)).status_code == 503
            app.state.verificador_firmas = verificador
            assert (await paso(doc, inicial, **visto)).status_code == 422  # evidencia no acreditada
            assert (await paso(doc, inicial, **{**visto, "medio": "CHECK", "sha256_salida": normal})).status_code == 422

            observada = await paso(doc, inicial, **observar)
            assert observada.status_code == 201 and observada.json()["siguiente_paso"] is None
            assert (await paso(doc, inicial, **observar)).status_code == 409
            corregido = _preparar_pdf(tmp_path, "normal-corregido")
            cuerpo = {"id_version_observada": inicial, "sha256": corregido}
            assert (await c.post(doc + "/versiones", json=cuerpo)).status_code == 403
            identidad = 1
            nueva = await c.post(doc + "/versiones", json=cuerpo)
            assert nueva.status_code == 201, nueva.text
            anterior, vigente = nueva.json()["versiones"]
            identidad = 4
            historial_th = (await c.get(base + "/ajustes/empleados/1")).json()
            revision, = [m for m in historial_th if m["tipo"] == "VERSION_CORREGIDA"]
            assert revision["id_movimiento"] == vigente["id"] and revision["documentos"] == [n["id_documento"]]
            identidad = 1
            assert anterior["id"] == inicial and anterior["intervenciones"][0]["decision"] == "OBSERVADA"
            assert anterior["intervenciones"][0]["sha256_salida"] == anterior["sha256_base"]
            assert vigente["numero"] == 2 and vigente["intervenciones"] == []
            assert nueva.json()["siguiente_paso"]["orden"] == 1
            assert (await c.post(doc + "/versiones", json=cuerpo)).status_code == 409
            assert (await c.get(ruta_saldo)).json() == saldo_reservado

            identidad = 2
            assert (await paso(doc, inicial, **observar)).status_code == 409
            entrada = corregido
            for orden, actor in enumerate((2, 4, 3), 1):
                medio = "AUTOGRAFA_ESCANEADA" if orden == 3 else "ELECTRONICA"
                entrada = await firmar(doc, n["id_documento"], vigente["id"], orden, actor, entrada, medio)
            aprobado = (await c.get(doc)).json()
            assert (aprobado["decision_documental"], aprobado["efecto"]) == ("APROBADA", "APLICADO")
            assert aprobado["siguiente_paso"] is None
            identidad = 2
            assert (await paso(doc, vigente["id"], **observar)).status_code == 409
            async with factory() as sesion:
                await _comprobar_fecha_para_permiso(sesion, lunes + timedelta(days=10), activa=True)
            rechazo = await paso(doc_ant, a["id_version"], **{**observar, "decision": "RECHAZADA", "sha256_entrada": anticipo})
            assert rechazo.status_code == 201 and rechazo.json()["efecto"] == "LIBERADO"
            async with factory() as sesion:
                await _comprobar_fecha_para_permiso(sesion, lunes + timedelta(days=10), activa=False)
                await _comprobar_fecha_para_permiso(sesion, lunes, activa=True)
            identidad = 1
            saldo = (await c.get(ruta_saldo)).json()
            assert Decimal(saldo["total_disponible"]) == Decimal(saldo["total_reservado_acreditado"]) == 0
            assert Decimal(saldo["total_reservado_anticipo"]) == 0
            assert Decimal(saldo["periodos_acreditados"][0]["dias_utilizados"]) == Decimal(saldo_reservado["periodos_acreditados"][0]["dias_utilizados"]) + 10
            assert Decimal(saldo["total_anticipable"]) == Decimal(saldo_reservado["total_anticipable"]) + 5

            identidad = 1
            avisos = (await c.get(avisos_url)).json()
            assert len(avisos) == 2 and avisos == (await c.get(avisos_url)).json()
            assert (await c.get(avisos_url, params={"limite": 1, "desplazamiento": 1})).json() == avisos[1:]
            normal_fin, anticipo_fin = (await c.get(resultado_url)).json()["tramos"]
            assert Decimal(normal_fin["fuentes"][0]["dias_consumidos"]) == 10
            assert Decimal(anticipo_fin["fuentes"][0]["dias_liberados"]) == 5
            assert anticipo_fin["motivo_decision"] == observar["observacion"]
            assert anticipo_fin["fecha_decision"].endswith("-05:00")
            assert anticipo_fin["fecha_efecto"].endswith("-05:00")
            identidad = 999
            assert (await c.get(avisos_url)).json() == []

    escenario_v3(comprobar)


async def _comprobar_fecha_para_permiso(sesion, dia, activa):
    from app.modules.vacaciones.solicitudes.v2.repository import validar_cruce_ausencias

    if activa:
        with pytest.raises(DBAPIError) as error:
            async with sesion.begin_nested():
                await validar_cruce_ausencias(sesion, 1, "PERMISO", dia, dia)
        assert error.value.orig.sqlstate == "V3001"
    else:
        await validar_cruce_ausencias(sesion, 1, "PERMISO", dia, dia)


async def _ruta_permiso(s):
    ruta = await s.scalar(text("""
        INSERT INTO vacaciones_v3.rutas(unidad,cargo,tipo,vigente_desde,perfil,formulario,referencia)
        VALUES (1,'Analista','PERMISO','2020-01-01','PERSONAL_ADMINISTRATIVO','ENSAYO','Prueba')
        RETURNING id
    """))
    await s.execute(text("""
        INSERT INTO vacaciones_v3.pasos_ruta(ruta,orden,funcion,rol,firma_requerida)
        VALUES (:ruta,1,'AUTORIZACION','JEFE_INMEDIATO',false)
    """), {"ruta": ruta})


@pytest.mark.parametrize("anular", [False, True])
def test_api_permiso_archivo_cierres_y_reintegros(escenario_v3, tmp_path, anular):
    from datetime import datetime, time
    from httpx import ASGITransport, AsyncClient
    from app.main import crear_app
    from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF

    async def comprobar(factory):
        app = crear_app()
        app.state.sesiones = factory
        app.state.lector_pdf = DirectorioPDF(tmp_path)
        app.state.actor_vacaciones_local = 1
        async with factory.begin() as s:
            hoy = await s.scalar(text("SELECT (now() AT TIME ZONE 'America/Guayaquil')::date"))
            await _ruta_permiso(s)
        base = "/api/v2/vacaciones"
        saldo = base + "/saldos/1/resumen"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as c:
            async def abrir(dia, variante, etiqueta, modalidad="RECUPERABLE"):
                app.state.actor_vacaciones_local = 1
                h = _preparar_pdf(tmp_path, etiqueta)
                inicio = datetime.combine(dia, time(12))  # El permiso de cuatro horas termina a las 16:00.
                respuesta = await c.post(base + "/permisos", json={
                    "id_empleado": 1, "variante_documental": variante, "modalidad": modalidad,
                    "desde": inicio.isoformat(), "hasta": (inicio + timedelta(hours=4)).isoformat(),
                    "motivo": "Ensayo", "sha256_formulario": h})
                assert respuesta.status_code == 201, respuesta.text
                detalle = respuesta.json()
                assert datetime.fromisoformat(detalle["hasta"]).time() == time(16)
                assert detalle["minutos"] == 240 and detalle["variante_documental"] == variante
                permiso = base + f'/permisos/{detalle["id_permiso"]}'
                doc = base + f'/documentos/{detalle["id_documento"]}'
                info = (await c.get(doc)).json()
                assert info["variante_documental"] == variante
                version = info["versiones"][0]["id"]
                app.state.actor_vacaciones_local = 4
                archivo = {"referencia_fisica": "Caja 1", "sha256": h}
                assert (await c.post(doc + "/archivo", json=archivo)).status_code == 409
                app.state.actor_vacaciones_local = 2
                res = await c.post(f"{doc}/versiones/{version}/intervenciones", json={
                    "orden": 1,"decision":"CONFORME","medio":"CHECK","sha256_entrada":h})
                assert res.status_code == 201, res.text
                return permiso, doc, archivo

            lunes_anterior = hoy - timedelta(days=hoy.weekday() + 14)
            p1, doc, archivo = await abrir(lunes_anterior, "HORAS_NORMAL", "horas1", modalidad="MEDICO")
            assert (await c.post(doc+"/archivo", json=archivo)).status_code == 403
            app.state.actor_vacaciones_local = 4
            assert (await c.post(doc+"/archivo", json={**archivo,"sha256":"0"*64})).status_code == 409
            acuse = await c.post(doc+"/archivo", json=archivo)
            assert acuse.status_code == 200, acuse.text
            assert acuse.json() == (await c.post(doc+"/archivo", json=archivo)).json() == (await c.get(doc+"/archivo")).json()
            assert (await c.post(doc+"/archivo", json={**archivo,"referencia_fisica":"otra"})).status_code == 409

            p2, _, _ = await abrir(lunes_anterior + timedelta(days=1), "HORAS_ANTICIPADA", "horas2")
            reciente, _, _ = await abrir(hoy - timedelta(days=max(hoy.weekday() - 4, 0)), "HORAS_NORMAL", "reciente")
            sin = {"estado_respaldo":"SIN_RESPALDO","motivo":"Ausencia sin justificar"}
            app.state.actor_vacaciones_local = 4
            assert (await c.post(reciente+"/cierres", json=sin)).status_code == 409
            # En el límite, un feriado entre el permiso y hoy reduce tres jornadas completas a dos.
            dias = [hoy - timedelta(days=n) for n in range(1, 10) if (hoy-timedelta(days=n)).weekday() < 5]
            limite, _, _ = await abrir(dias[3], "HORAS_NORMAL", "limite")
            async with factory.begin() as s:
                await s.execute(text("INSERT INTO vacaciones_v3.feriados VALUES (:dia,'Ensayo',true)"), {"dia":dias[1]})
            app.state.actor_vacaciones_local = 4
            respuesta = await c.post(limite+"/cierres", json=sin)
            assert respuesta.status_code == 409 and "Margen" in respuesta.json()["detail"]
            async with factory.begin() as s:
                await s.execute(text("UPDATE vacaciones_v3.feriados SET obligatorio=false WHERE fecha=:dia"), {"dia":dias[1]})
            recuperacion = await c.post(limite+"/cierres", json={**sin,"minutos_recuperados":240})
            assert recuperacion.status_code == 201 and recuperacion.json()["cierres"][0]["imputables"] == 0
            app.state.actor_vacaciones_local = 1
            h = _preparar_pdf(tmp_path, "justificativo")
            adjunto = await c.post(p1+"/respaldos", json={"sha256":h})
            assert adjunto.status_code == 200, adjunto.text
            assert not adjunto.json()["cierres"] and not adjunto.json()["cargos"]
            id_archivo = adjunto.json()["respaldos"][0]["id_archivo"]
            assert (await c.post(p1+"/cierres", json=sin)).status_code == 403
            app.state.actor_vacaciones_local = 4
            aceptado = {"estado_respaldo":"ACEPTADO","id_archivo":id_archivo,"motivo":"Certificado válido"}
            assert (await c.post(p2+"/cierres", json=aceptado)).status_code == 409
            assert (await c.post(p1+"/cierres", json={**aceptado, "minutos_recuperados":15})).status_code == 422
            rechazado = {**aceptado, "estado_respaldo":"RECHAZADO","motivo":"Falta validación"}
            cierre = await c.post(p1+"/cierres", json=rechazado)
            assert cierre.status_code == 201, cierre.text
            assert cierre.json()["minutos_pendientes"] == 240
            inicial = cierre.json()["cierres"][0]["id"]
            original = (await c.get(saldo)).json()
            segundo = await c.post(p2+"/cierres", json=sin)
            assert segundo.status_code == 201, segundo.text
            cargo, = segundo.json()["cargos"]
            assert cargo["minutos_del_permiso"] == 240 and Decimal(cargo["dias_del_cargo"]) == 1
            assert Decimal((await c.get(saldo)).json()["total_disponible"]) == Decimal(original["total_disponible"]) - 1
            if anular:
                url = p1 + "/anulaciones-minutos"
                datos = {"id_cierre_anterior":inicial,"minutos":240,"motivo":"TH anula la imputación duplicada"}
                app.state.actor_vacaciones_local = 1
                assert (await c.post(url,json=datos)).status_code == 403
                app.state.actor_vacaciones_local = 4
                assert (await c.post(url,json={**datos,"minutos":241})).status_code == 409
                respuesta = await c.post(url,json=datos)
                assert respuesta.status_code == 201, respuesta.text
                final = respuesta.json()
                ajuste = final["cierres"][-1]
                assert (ajuste["anulados_excepcionales"],ajuste["imputables"],ajuste["actor"],ajuste["motivo"]) == (240,0,4,datos["motivo"])
                reintegro = final["cargos"][-1]
                assert reintegro["id_reserva"] == cargo["id_reserva"] and reintegro["fecha_reintegro"]
                assert reintegro["cierre_corrector"] == ajuste["id"]
                assert (await c.get(saldo)).json() == original
                assert (await c.post(url,json=datos)).status_code == 409
                assert (await c.get(p2)).json()["minutos_pendientes"] == 240
                # Una reevaluación posterior debe conservar todos los minutos anulados.
                correccion = await c.post(p1+"/cierres",json={**sin,"id_cierre_anterior":ajuste["id"]})
                assert correccion.json()["minutos_pendientes"] == 0
                pendiente = await c.post(base+"/permisos/empleados/1/liquidar-pendientes")
                assert pendiente.json() == {"id_empleado":1,"dias_convertidos":0,"minutos_pendientes":240}
                return
            resumen_horas = base + "/permisos/empleados/1/resumen"
            listado = base + "/permisos/empleados/1"
            historial = base + "/ajustes/empleados/1"
            for lector in (1, 4):
                app.state.actor_vacaciones_local = lector
                permisos_leidos = (await c.get(listado)).json()
                assert any(str(p["id_permiso"]) == p2.split("/")[-1] for p in permisos_leidos)
                assert (await c.get(resumen_horas)).json() == {
                    "id_empleado":1, "minutos_imputables":480,"minutos_pendientes":0,
                    "minutos_convertidos":480, "minutos_reintegrados":0}
            app.state.actor_vacaciones_local = 1
            assert (await c.get(historial)).status_code == 403
            app.state.actor_vacaciones_local = 2
            assert (await c.get(listado)).status_code == (await c.get(resumen_horas)).status_code == 403
            app.state.actor_vacaciones_local = 4
            conciliacion = base + "/historicos/1/conciliacion"
            informe = (await c.get(conciliacion)).json()
            assert informe["coincide"]
            fuente = next(p for p in informe["periodos"] if p["id_saldo"] == cargo["id_saldo"])
            assert Decimal(fuente["dias_cargados"]) == 1 and fuente["movimientos"][0]["estado"] == "CARGADO"
            lote = cargo["id_conversion"]
            reversion = p2+f"/conversiones/{lote}/reversion"
            motivo = {"motivo":"Error de imputación"}
            directo = await c.post(reversion, json=motivo)
            assert directo.status_code == 200, directo.text
            for _ in range(2):
                assert (await c.get(resumen_horas)).json() == {
                    "id_empleado":1, "minutos_imputables":480,"minutos_pendientes":480,
                    "minutos_convertidos":0, "minutos_reintegrados":480}
            evento, = [m for m in (await c.get(historial)).json() if m["tipo"] == "REINTEGRO"]
            assert evento["id_saldo"] == cargo["id_saldo"] and evento["id_conversion"] == lote
            assert len(evento["documentos"]) == 2 and Decimal(evento["dias_reintegrados"]) == 1
            assert directo.json()["minutos_pendientes"] == 240
            informe = (await c.get(conciliacion)).json()
            assert informe["coincide"]
            fuente = next(p for p in informe["periodos"] if p["id_saldo"] == cargo["id_saldo"])
            assert Decimal(fuente["dias_reintegrados"]) == 1 and fuente["movimientos"][0]["estado"] == "REINTEGRADO"
            assert directo.json() == (await c.post(reversion,json=motivo)).json()
            assert (await c.post(reversion,json={"motivo":"diferente"})).status_code == 409
            liquidar = base + "/permisos/empleados/1/liquidar-pendientes"
            # Reservar los 10 días normales antes de liquidar los 480 minutos pendientes.
            async with factory() as sesion:
                lunes = await _proximo_lunes_habil(sesion)
            fin = (lunes + timedelta(days=9)).isoformat()
            h = _preparar_pdf(tmp_path, "reserva-saldo-acreditado")
            reserva = await c.post(base+"/solicitudes",json={
                "id_empleado":1,"fecha_inicio":lunes.isoformat(),"fecha_fin":fin,"motivo":"Ensayo",
                "documentos":{"VACACIONES":{"inicio":lunes.isoformat(),"fin":fin,"dias":10,"sha256":h,"fuentes_previstas":[fuente_saldo(1,10,5,0)]}}})
            assert reserva.status_code == 201, reserva.text
            pendiente = await c.post(liquidar)
            assert pendiente.json() == {"id_empleado":1, "dias_convertidos":0,"minutos_pendientes":480}
            tramo, = reserva.json()["documentos"]
            app.state.actor_vacaciones_local = 2
            rechazo = await c.post(base+f'/documentos/{tramo["id_documento"]}/versiones/{tramo["id_version"]}/intervenciones',
                                   json={"orden":1,"medio":"CHECK","decision":"RECHAZADA","observacion":"Ensayo","sha256_entrada":h})
            assert rechazo.status_code == 201, rechazo.text
            app.state.actor_vacaciones_local = 4
            assert (await c.post(liquidar)).json()["dias_convertidos"] == 1
            assert (await c.post(liquidar)).json()["dias_convertidos"] == 0
            corregido = await c.post(p1+"/cierres", json={**aceptado,"id_cierre_anterior":inicial})
            assert corregido.status_code == 201, corregido.text
            final = corregido.json()
            ajustes = (await c.get(historial)).json()
            assert any(m["tipo"] == "CIERRE_CORREGIDO" and m["id_cierre_corrector"] == final["cierres"][-1]["id"] for m in ajustes)
            assert final["minutos_pendientes"] == 0 and final["cierres"][-1]["imputables"] == 0
            assert len(final["cargos"]) == 2
            ultimo = final["cargos"][-1]
            assert ultimo["cierre_corrector"] == final["cierres"][-1]["id"]
            assert ultimo["id_saldo"] == cargo["id_saldo"] and ultimo["fecha_reintegro"]
            assert final["cierres"][0]["estado_respaldo"] == "RECHAZADO"
            # La corrección del otro permiso sólo imputa los minutos no recuperados.
            recuperado = await c.post(p2+"/cierres", json={**sin,
                "id_cierre_anterior":segundo.json()["cierres"][0]["id"], "minutos_recuperados":120})
            assert recuperado.status_code == 201, recuperado.text
            assert recuperado.json()["cierres"][-1]["imputables"] == 120
            assert (await c.get(saldo)).json() == original
            assert (await c.get(p2)).json()["minutos_pendientes"] == 120
            assert (await c.post(p1+"/cierres", json={**aceptado,"id_cierre_anterior":inicial})).status_code == 409

    escenario_v3(comprobar)

def test_preaviso_inclusivo_y_justificacion_visible(escenario_v3, tmp_path):
    from httpx import ASGITransport, AsyncClient
    from app.main import crear_app
    from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF

    async def comprobar(factory):
        app = crear_app()
        app.state.sesiones = factory
        app.state.lector_pdf = DirectorioPDF(tmp_path)
        app.state.actor_vacaciones_local = 1
        base = "/api/v2/vacaciones"
        async with factory() as sesion:
            hoy = await sesion.scalar(text("SELECT (now() AT TIME ZONE 'America/Guayaquil')::date"))
            assert await sesion.scalar(text("SELECT vacaciones_v3.dias_laborales(date '2026-11-16',date '2026-11-18'+1)")) == 3
        laborables = [hoy + timedelta(days=i) for i in range(7) if (hoy+timedelta(days=i)).weekday()<5]
        feriado, inicio = laborables[1:3]
        huella = _preparar_pdf(tmp_path, "plazo")
        def peticion(dia, disponibles=9):
            fecha = dia.isoformat()
            return {"id_empleado":1, "fecha_inicio":fecha, "fecha_fin":fecha, "motivo":"Ensayo",
                    "documentos":{"VACACIONES":{"inicio":fecha,"fin":fecha,"dias":1,"sha256":huella,"fuentes_previstas":[fuente_saldo(1,1,5,disponibles)]}}}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as cliente:
            async with factory.begin() as sesion:
                await sesion.execute(text("INSERT INTO vacaciones_v3.feriados VALUES (:f,'Ensayo',true)"),{"f":feriado})
            assert (await cliente.post(base+"/solicitudes",json=peticion(inicio))).status_code == 409
            async with factory.begin() as sesion:
                await sesion.execute(text("UPDATE vacaciones_v3.feriados SET obligatorio=false WHERE fecha=:f"),{"f":feriado})
            assert (await cliente.post(base+"/solicitudes",json=peticion(inicio))).status_code == 201
            corta = peticion(hoy, disponibles=8)
            assert (await cliente.post(base+"/solicitudes",json=corta)).status_code == 409
            corta["justificacion_plazo"] = "Emergencia familiar documentada"
            res = await cliente.post(base+"/solicitudes",json=corta)
            assert res.status_code == 201, res.text
            documento = res.json()["documentos"][0]["id_documento"]
            app.state.actor_vacaciones_local = 2
            vista = await cliente.get(f"{base}/documentos/{documento}")
            assert vista.json()["justificacion_plazo"] == corta["justificacion_plazo"]
            app.state.actor_vacaciones_local = 999
            assert (await cliente.get(f"{base}/documentos/{documento}")).status_code == 404

    escenario_v3(comprobar)


@pytest.mark.parametrize(("desde", "hasta", "valido"), [
    ("2026-11-23T13:00:00Z", "2026-11-23T21:00:00Z", True),  # 08:00-16:00 Quito
    ("2026-11-27T15:59", "2026-11-27T16:00", True),
    ("2026-11-23T07:59", "2026-11-23T08:10", False),
    ("2026-11-23T15:59", "2026-11-23T16:01", False),
    ("2026-11-24T15:00", "2026-11-25T09:00", False),
    ("2026-11-28T08:00", "2026-11-28T09:00", False),
    ("2026-11-29T08:00", "2026-11-29T09:00", False),
])
def test_permiso_jornada_quito(desde, hasta, valido):
    from pydantic import ValidationError
    from app.modules.vacaciones.permisos.v2.schema import PermisoCrear

    datos = dict(id_empleado=1, modalidad="MEDICO", variante_documental="HORAS_NORMAL",
                 desde=desde, hasta=hasta, motivo="Consulta", sha256_formulario="a" * 64)
    if valido:
        assert PermisoCrear(**datos).desde.tzinfo is None
    else:
        with pytest.raises(ValidationError):
            PermisoCrear(**datos)


def test_api_cruces_en_ambos_sentidos_y_en_paralelo(escenario_v3, tmp_path):
    from httpx import ASGITransport, AsyncClient
    from app.main import crear_app
    from app.modules.vacaciones.solicitudes.v2.archivos import DirectorioPDF

    async def comprobar(factory):
        async with factory.begin() as sesion:
            await _ruta_permiso(sesion)
            lunes = await _proximo_lunes_habil(sesion)
        app = crear_app()
        app.state.sesiones = factory
        app.state.lector_pdf = DirectorioPDF(tmp_path)
        app.state.actor_vacaciones_local = 1
        base = "/api/v2/vacaciones"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as cliente:
            for offset, orden in enumerate(("permisos", "solicitudes", "paralelo")):
                dia = lunes + timedelta(days=offset * 7)
                inicio, fin = dia.isoformat(), (dia + timedelta(days=2)).isoformat()
                centro = (dia + timedelta(days=1)).isoformat()
                cuerpos = {
                    "solicitudes": {
                        "id_empleado": 1, "fecha_inicio": inicio, "fecha_fin": fin, "motivo": "Ensayo",
                        "documentos": {"VACACIONES": {"inicio": inicio, "fin": fin, "dias": 3,
                                        "fuentes_previstas": [fuente_saldo(1,3,5,4 if orden=="paralelo" else 7)],
                                        "sha256": _preparar_pdf(tmp_path, f"vac-{offset}")}}},
                    "permisos": {
                        "id_empleado": 1, "desde": centro + "T08:00", "hasta": centro + "T09:00",
                        "modalidad": "MEDICO", "variante_documental": "HORAS_NORMAL", "motivo": "Ensayo",
                        "sha256_formulario": _preparar_pdf(tmp_path, f"permiso-{offset}")}}
                if orden == "paralelo":
                    respuestas = await asyncio.gather(*(
                        cliente.post(f"{base}/{ruta}", json=datos) for ruta, datos in cuerpos.items()
                    ))
                else:
                    primera = await cliente.post(f"{base}/{orden}", json=cuerpos.pop(orden))
                    assert primera.status_code == 201, primera.text
                    ruta, datos = cuerpos.popitem()
                    # Una huella sin archivo confirma que se detecta el cruce antes de leer el PDF.
                    if ruta == "permisos":
                        datos["sha256_formulario"] = "0" * 64
                    else:
                        datos["documentos"]["VACACIONES"]["sha256"] = "0" * 64
                    respuestas = [primera, await cliente.post(f"{base}/{ruta}", json=datos)]
                assert sorted(r.status_code for r in respuestas) == [201, 422], [r.text for r in respuestas]
                conflicto = next(r for r in respuestas if r.status_code == 422)
                assert centro in conflicto.json()["detail"]
            async with factory() as sesion:
                assert await sesion.scalar(text("SELECT count(*) FROM vacaciones_v3.solicitudes")) == 3

    escenario_v3(comprobar)


@pytest.mark.parametrize("primera", ["PERMISO", "VACACIONES"])
def test_sql_cruce_tras_esperar_al_otro_escritor(escenario_v3, primera):
    from datetime import datetime, time

    async def comprobar(factory):
        async with factory.begin() as sesion:
            await _ruta_permiso(sesion)
            dia = await _proximo_lunes_habil(sesion)

        async def insertar(sesion, tipo):
            solicitud = await sesion.scalar(text("""
                INSERT INTO vacaciones_v3.solicitudes (id_empleado,tipo,inicio,fin,motivo)
                VALUES (1,:tipo,:dia,:dia,'Dos sesiones') RETURNING id
            """), {"tipo": tipo, "dia": dia})
            if tipo == "PERMISO":
                await sesion.execute(text("""
                    INSERT INTO vacaciones_v3.permisos (solicitud,id_empleado,modalidad,desde,hasta)
                    VALUES (:solicitud,1,'MEDICO',:desde,:hasta)
                """), {"solicitud": solicitud, "desde": datetime.combine(dia,time(8)),
                       "hasta": datetime.combine(dia,time(9))})
            await sesion.execute(text("""
                INSERT INTO vacaciones_v3.versiones (documento,archivo_base,creado_por)
                SELECT id,1,1 FROM vacaciones_v3.documentos_solicitud WHERE solicitud=:solicitud
            """), {"solicitud": solicitud})

        async with factory() as a, factory() as b, factory() as monitor:
            await insertar(a, primera)
            proceso_a = await a.scalar(text("SELECT pg_backend_pid()"))
            proceso_b = await b.scalar(text("SELECT pg_backend_pid()"))
            segunda = "VACACIONES" if primera == "PERMISO" else "PERMISO"
            tarea = asyncio.create_task(insertar(b, segunda))
            try:
                async with asyncio.timeout(5):
                    while not await monitor.scalar(text("""
                        SELECT CAST(:a AS integer) = ANY(pg_blocking_pids(:b))
                    """), {"a": proceso_a, "b": proceso_b}):
                        await asyncio.sleep(0.02)
                await a.commit()
                with pytest.raises(DBAPIError) as error:
                    await tarea
                assert error.value.orig.sqlstate == "V3001"
            finally:
                await a.rollback()
                await asyncio.gather(tarea, return_exceptions=True)

    escenario_v3(comprobar)


async def _comprobar_circuito_liberado(factory, anticipo):
    parametros = {"doc": anticipo["id_documento"], "version": anticipo["id_version"],
                  "archivo": anticipo["id_archivo"]}
    async with factory() as sesion:
        for consulta in ("""
            INSERT INTO vacaciones_v3.versiones(documento, archivo_base, creado_por)
            VALUES (:doc,:archivo,1)
        """, """
            INSERT INTO vacaciones_v3.intervenciones
                (version,documento,orden,actor,registrado_por,decision,medio,entrada,salida,observacion)
            VALUES (:version,:doc,1,2,2,'OBSERVADA','CHECK',:archivo,:archivo,'Corregir')
        """):
            with pytest.raises(DBAPIError, match="tramo liberado"):
                async with sesion.begin_nested():
                    await sesion.execute(text(consulta), parametros)


def test_anticipo_aplicable_antes_del_primer_aniversario(escenario_v3):
    async def comprobar(factory):
        async with factory.begin() as s:
            # Empleado de ensayo con un único período, todavía sin acreditar.
            await s.execute(text("""
                INSERT INTO core.empleados(id_empleado,id_unidad,cargo,fecha_ingreso)
                VALUES (5,1,'Analista',(now() AT TIME ZONE 'America/Guayaquil')::date - 120)
            """))
            await s.execute(text("""
                INSERT INTO vacaciones_v3.responsables
                SELECT 5,rol,empleado FROM vacaciones_v3.responsables WHERE solicitante=1
            """))
            await s.execute(text("""
                INSERT INTO vacaciones_v3.saldos(id_empleado,inicio,acreditacion)
                SELECT id_empleado,fecha_ingreso,fecha_ingreso + interval '1 year'
                FROM core.empleados WHERE id_empleado=5
            """))
            dia = await _proximo_lunes_habil(s)
            solicitud = await s.scalar(text("""
                INSERT INTO vacaciones_v3.solicitudes(id_empleado,tipo,inicio,fin,motivo,permite_anticipo)
                VALUES (5,'VACACIONES',:dia,:dia,'Anticipo proporcional',true) RETURNING id
            """), {"dia": dia})
            doc = await s.scalar(text("""
                SELECT id FROM vacaciones_v3.documentos_solicitud
                WHERE solicitud=:solicitud AND tipo='ANTICIPADAS' AND dias=1
            """), {"solicitud": solicitud})
            assert doc is not None
            entrada = 1
            version = await s.scalar(text("""
                INSERT INTO vacaciones_v3.versiones(documento,archivo_base,creado_por) VALUES (:doc,1,5) RETURNING id
            """), {"doc": doc})
            for orden, actor in enumerate((2,4,3), 1):
                salida = await s.scalar(text("""
                    INSERT INTO vacaciones_v3.archivos(clave_objeto,sha256) VALUES(:clave,:huella) RETURNING id
                """), {"clave": f"anticipo/{orden}.pdf", "huella": _sha(f"anticipo-{orden}")})
                await s.execute(text("""
                    INSERT INTO vacaciones_v3.intervenciones
                        (version,documento,orden,actor,registrado_por,decision,medio,entrada,salida,constancia,entrega_verificada)
                    VALUES (:v,:doc,:orden,:actor,:actor,'CONFORME','ELECTRONICA',:entrada,:salida,'Ensayo',:entrega)
                """), {"v": version, "doc": doc, "orden": orden, "actor": actor, "entrada": entrada,
                       "salida": salida, "entrega": orden == 1})
                entrada = salida
            assert await s.scalar(text("""
                SELECT efecto FROM vacaciones_v3.efectos_documento WHERE documento=:doc
            """), {"doc": doc}) == "APLICADO"

    escenario_v3(comprobar)


def test_lecturas_empleado_sin_escrituras(escenario_v3):
    from httpx import ASGITransport, AsyncClient
    from app.core.database import obtener_sesion
    from app.main import crear_app

    async def comprobar(factory):
        app = crear_app()

        async def sesion_solo_lectura():
            async with factory.begin() as sesion:
                await sesion.execute(text("SET TRANSACTION READ ONLY"))
                yield sesion

        app.dependency_overrides[obtener_sesion] = sesion_solo_lectura
        base = "/api/v2/vacaciones"
        rutas = [base + recurso for recurso in (
            "/solicitudes/empleados/1", "/permisos/empleados/1",
            "/permisos/empleados/1/resumen", "/ajustes/empleados/1",
        )]
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://itq") as cliente:
            for url in rutas:
                assert (await cliente.get(url)).status_code == 401
            app.state.actor_vacaciones_local = 4
            for url in rutas:
                respuesta = await cliente.get(url)
                assert respuesta.status_code == 200, respuesta.text
                if url.endswith("/resumen"):
                    assert respuesta.json() == {"id_empleado": 1, "minutos_imputables": 0,
                        "minutos_pendientes": 0, "minutos_convertidos": 0, "minutos_reintegrados": 0}
                else:
                    assert respuesta.json() == []
            assert (await cliente.get(base + "/solicitudes/999/resultado")).status_code == 404
    escenario_v3(comprobar)
