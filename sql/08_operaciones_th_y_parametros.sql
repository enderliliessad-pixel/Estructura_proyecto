-- Ejecutar una vez después de SQL 07. Repetirlo no reinicia los datos.
-- Se crea solo parametros: las versiones de reglas no pertenecen a saldos ni a documentos.
BEGIN;
CREATE TABLE IF NOT EXISTS vacaciones.parametros (
    id_parametro SERIAL PRIMARY KEY,
    vigente_desde DATE NOT NULL UNIQUE,
    valores JSONB NOT NULL CHECK (jsonb_typeof(valores) = 'object'),
    id_responsable BIGINT REFERENCES core.empleados(id_empleado) ON DELETE RESTRICT,
    id_financiero BIGINT REFERENCES core.empleados(id_empleado) ON DELETE RESTRICT,
    motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
    referencia VARCHAR(150) NOT NULL UNIQUE CHECK (length(trim(referencia)) > 0),
    fecha_registro TIMESTAMP NOT NULL,
    CHECK ((id_parametro = 1) OR
        (id_responsable IS NOT NULL AND id_financiero IS NOT NULL AND id_responsable <> id_financiero))
);
-- Esta fila conserva el comportamiento anterior; no representa una nueva autorización de TH.
INSERT INTO vacaciones.parametros(id_parametro,vigente_desde,valores,motivo,referencia,fecha_registro)
VALUES (1,'1900-01-01','{"maximo_anticipo":15,"maximo_acumulados":20,"dias_base":15,"anios_para_incremento":5,"maximo_anual":30}',
        'Valores anteriores del proyecto; pendientes de respaldo documental de TH',
        'MIGRACION-08-BASE',CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
ON CONFLICT DO NOTHING;
SELECT setval(pg_get_serial_sequence('vacaciones.parametros','id_parametro'),
              (SELECT max(id_parametro) FROM vacaciones.parametros),true);

-- Reutilizamos la asignación local existente, sin crear usuarios ni autenticación propia.
ALTER TABLE vacaciones.responsables_talento_humano
    ADD COLUMN IF NOT EXISTS rol VARCHAR(30) NOT NULL DEFAULT 'TH';
ALTER TABLE vacaciones.responsables_talento_humano DROP CONSTRAINT IF EXISTS responsable_rol_valido;
ALTER TABLE vacaciones.responsables_talento_humano ADD CONSTRAINT responsable_rol_valido
    CHECK (rol IN ('TH','VICERRECTORADO_FINANCIERO'));

-- El respaldo queda junto al documento; los registros anteriores conservan NULL.
ALTER TABLE vacaciones.solicitudes ADD COLUMN IF NOT EXISTS gestion_th JSONB;
ALTER TABLE vacaciones.solicitudes ADD COLUMN IF NOT EXISTS id_parametro_reserva INTEGER
    REFERENCES vacaciones.parametros(id_parametro) ON DELETE RESTRICT;
ALTER TABLE vacaciones.permisos ADD COLUMN IF NOT EXISTS gestion_th JSONB;
CREATE UNIQUE INDEX IF NOT EXISTS uq_solicitud_referencia_th
ON vacaciones.solicitudes(id_empleado,(gestion_th->>'referencia')) WHERE gestion_th IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_permiso_referencia_th
ON vacaciones.permisos(id_empleado,(gestion_th->>'referencia')) WHERE gestion_th IS NOT NULL;

-- Ampliamos el historial existente para las dos operaciones administrativas nuevas.
ALTER TABLE vacaciones.aprobaciones DROP CONSTRAINT IF EXISTS aprobacion_tipo_intervencion;
ALTER TABLE vacaciones.aprobaciones ADD CONSTRAINT aprobacion_tipo_intervencion
    CHECK (tipo_intervencion IN ('DECISION','REVERSO','CORRECCION','REGULARIZACION','AJUSTE_HISTORICO'));
ALTER TABLE vacaciones.aprobaciones DROP CONSTRAINT IF EXISTS intervencion_coherente;
        ALTER TABLE vacaciones.aprobaciones ADD CONSTRAINT intervencion_coherente CHECK (
    (tipo_intervencion='DECISION' AND id_solicitud_nueva IS NULL AND id_permiso_nuevo IS NULL)
    OR (tipo_intervencion IN ('REVERSO','CORRECCION')
        AND id_empleado IS NOT NULL AND id_aprobador IS NOT NULL AND fecha IS NOT NULL
        AND observacion IS NOT NULL AND length(trim(observacion))>0
        AND antes IS NOT NULL AND despues IS NOT NULL
        AND (id_solicitud IS NOT NULL OR id_permiso IS NOT NULL)
        AND decision IS NOT NULL
        AND ((tipo_intervencion='REVERSO' AND decision='ANULADA' AND id_solicitud_nueva IS NULL AND id_permiso_nuevo IS NULL)
          OR (tipo_intervencion='CORRECCION' AND decision='CORREGIDA' AND (
            (id_solicitud IS NOT NULL AND id_solicitud_nueva IS NOT NULL AND id_solicitud<>id_solicitud_nueva AND id_permiso_nuevo IS NULL)
             OR (id_permiso IS NOT NULL AND id_permiso_nuevo IS NOT NULL AND id_permiso<>id_permiso_nuevo AND id_solicitud_nueva IS NULL)))))
    OR (tipo_intervencion IN ('REGULARIZACION','AJUSTE_HISTORICO')
        AND id_empleado IS NOT NULL AND id_aprobador IS NOT NULL AND fecha IS NOT NULL
        AND observacion IS NOT NULL AND length(trim(observacion))>0
        AND antes IS NOT NULL AND despues IS NOT NULL
        AND id_solicitud IS NULL AND id_permiso IS NULL
        AND id_solicitud_nueva IS NULL AND id_permiso_nuevo IS NULL
        AND decision IS NOT NULL
        AND ((tipo_intervencion='REGULARIZACION' AND decision='REGISTRADA')
          OR (tipo_intervencion='AJUSTE_HISTORICO' AND decision='CORREGIDA')))
);
COMMIT;
