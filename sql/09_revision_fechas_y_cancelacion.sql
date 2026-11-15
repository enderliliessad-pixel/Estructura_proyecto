-- ejecutar después del SQL 08, con el servidor detenido
-- ampliamos el historial existente; no creamos tablas ni columnas
BEGIN;
ALTER TABLE vacaciones.aprobaciones DROP CONSTRAINT IF EXISTS aprobacion_tipo_intervencion;
ALTER TABLE vacaciones.aprobaciones ADD CONSTRAINT aprobacion_tipo_intervencion
    CHECK (tipo_intervencion IN ('DECISION','REVERSO','CORRECCION','REGULARIZACION','AJUSTE_HISTORICO','REVISION_FECHAS','EDICION_FECHAS','CANCELACION'));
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
    OR (tipo_intervencion IN ('REVISION_FECHAS','EDICION_FECHAS','CANCELACION')
        AND id_empleado IS NOT NULL AND id_aprobador IS NOT NULL AND fecha IS NOT NULL
        AND observacion IS NOT NULL AND length(trim(observacion)) > 0
        AND antes IS NOT NULL AND despues IS NOT NULL
        AND (id_solicitud IS NOT NULL OR id_permiso IS NOT NULL)
        AND id_solicitud_nueva IS NULL AND id_permiso_nuevo IS NULL
        AND decision IS NOT NULL
        AND ((tipo_intervencion='REVISION_FECHAS' AND decision='VERIFICADA')
          OR (tipo_intervencion='EDICION_FECHAS' AND decision='CORREGIDA')
          OR (tipo_intervencion='CANCELACION' AND decision='CANCELADA')))
);

-- una verificación solamente puede aplicarse una vez, aunque lleguen dos peticiones
CREATE UNIQUE INDEX IF NOT EXISTS uq_edicion_revision_fechas
ON vacaciones.aprobaciones ((despues->>'id_revision'))
WHERE tipo_intervencion='EDICION_FECHAS';
COMMIT;
