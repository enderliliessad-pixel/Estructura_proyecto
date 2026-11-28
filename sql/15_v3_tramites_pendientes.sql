-- Aplicar después de SQL 14, también en instalaciones del consolidado del Bloque 4.
BEGIN;

ALTER TABLE vacaciones_v3.resoluciones DROP CONSTRAINT resoluciones_resultado_check,
    ADD CONSTRAINT resoluciones_resultado_check
    CHECK (resultado IN ('APROBADA','RECHAZADA','CANCELADA','SUSTITUIDA'));
ALTER TABLE vacaciones_v3.resoluciones ADD COLUMN IF NOT EXISTS referencia_peticion text;

-- El rol de la API sólo necesita EXECUTE sobre esta operación, nunca INSERT en resoluciones/efectos.
CREATE OR REPLACE FUNCTION vacaciones_v3.retirar_pendiente(
    peticion bigint, clase_esperada vacaciones_v3.clase, agente bigint,
    solicitante bigint, razon text, referencia text, autorizaciones jsonb
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE
    titular bigint; editar boolean := autorizaciones IS NULL; th boolean; tramo record;
    autoridad bigint; cantidad integer; instante timestamptz;
BEGIN
    SELECT id_empleado INTO titular FROM solicitudes WHERE id=peticion AND tipo=clase_esperada;
    IF NOT FOUND THEN RAISE EXCEPTION 'Trámite inexistente' USING ERRCODE='V3404'; END IF;
    PERFORM bloquear(titular);
    SELECT EXISTS(SELECT FROM responsables WHERE rol='TH' AND responsables.solicitante=titular
                  AND empleado=agente) INTO th;
    IF agente IS NULL OR NOT (th OR (editar AND agente=titular)) OR
       (NOT editar AND (agente=titular OR retirar_pendiente.solicitante IS DISTINCT FROM titular)) THEN
        RAISE EXCEPTION 'La gestión no corresponde al actor o al titular indicado' USING ERRCODE='V3403';
    END IF;
    IF EXISTS(SELECT FROM estado_documentos d WHERE d.solicitud=peticion
              AND (d.decision_documental IS NOT NULL OR d.efecto<>'PENDIENTE'
                   OR EXISTS(SELECT FROM intervenciones i WHERE i.documento=d.id)))
       OR EXISTS(SELECT FROM cierres_permiso WHERE permiso=peticion) THEN
        RAISE EXCEPTION 'El trámite ya tiene intervención, resolución, efecto definitivo o cierre';
    END IF;
    SELECT count(*) INTO cantidad FROM documentos_solicitud WHERE solicitud=peticion;
    IF cantidad=0 THEN RAISE EXCEPTION 'Faltan los documentos del trámite'; END IF;
    IF NOT editar AND (nullif(trim(referencia),'') IS NULL OR nullif(trim(razon),'') IS NULL
            OR jsonb_array_length(autorizaciones)<>cantidad) THEN
        RAISE EXCEPTION 'Se exige petición referenciada y autorización de cada documento';
    END IF;
    -- En una mixta se cancela primero el anticipo para que cada efecto apunte a su propia resolución.
    FOR tramo IN SELECT d.id, (SELECT v.id FROM versiones v WHERE v.documento=d.id
                              ORDER BY numero DESC LIMIT 1) AS version
                 FROM documentos_solicitud d WHERE d.solicitud=peticion ORDER BY d.tipo='VACACIONES',d.id LOOP
        IF tramo.version IS NULL THEN RAISE EXCEPTION 'Falta la versión del documento'; END IF;
        IF NOT editar THEN
            SELECT a.id_autoridad INTO autoridad FROM jsonb_to_recordset(autorizaciones)
                 AS a(id_documento bigint,id_autoridad bigint) WHERE a.id_documento=tramo.id;
            IF autoridad=titular THEN
                RAISE EXCEPTION 'El titular no puede autorizar su propio retiro' USING ERRCODE='V3403';
            END IF;
            IF NOT EXISTS(SELECT FROM pasos_documento WHERE documento=tramo.id AND funcion='AUTORIZACION'
                          AND actor=autoridad) THEN
                RAISE EXCEPTION 'La autoridad indicada no corresponde al documento';
            END IF;
        END IF;
        INSERT INTO resoluciones(documento,version,resultado,actor,motivo,autoriza_cancelacion,referencia_peticion)
        VALUES(tramo.id,tramo.version,CASE WHEN editar THEN 'SUSTITUIDA' ELSE 'CANCELADA' END,
               agente,CASE WHEN editar THEN 'Edición previa a intervención' ELSE razon END,autoridad,referencia)
        RETURNING fecha INTO instante;
        IF editar THEN
            INSERT INTO efectos_documento(documento,efecto,causa,resolucion_origen,fecha)
            VALUES(tramo.id,'LIBERADO','SUSTITUIDA',tramo.id,instante);
        END IF;
    END LOOP;
    RETURN titular;
END $$;
REVOKE ALL ON FUNCTION vacaciones_v3.retirar_pendiente(bigint,vacaciones_v3.clase,bigint,bigint,text,text,jsonb) FROM PUBLIC;

-- Una sustitución sólo se confirma junto a su sucesora, de la misma clase y empleado.
CREATE OR REPLACE FUNCTION vacaciones_v3.comprobar_sustitucion() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog,vacaciones_v3,pg_temp AS $$
DECLARE origen bigint;
BEGIN
    IF TG_TABLE_NAME='resoluciones' THEN
        SELECT solicitud INTO STRICT origen FROM documentos_solicitud WHERE id=NEW.documento;
    ELSE
        origen:=NEW.sustituye;
        IF NOT EXISTS(SELECT FROM estado_documentos WHERE solicitud=origen AND decision_documental='SUSTITUIDA') THEN
            RETURN NULL;
        END IF;
    END IF;
    IF (SELECT count(*) FROM solicitudes WHERE sustituye=origen)<>1
       OR NOT EXISTS(SELECT FROM solicitudes a JOIN solicitudes b ON b.sustituye=a.id AND b.tipo=a.tipo WHERE a.id=origen)
       OR EXISTS(SELECT FROM estado_documentos WHERE solicitud=origen AND
                 (decision_documental IS DISTINCT FROM 'SUSTITUIDA' OR efecto<>'LIBERADO')) THEN
        RAISE EXCEPTION 'La edición exige liberar todos los tramos y registrar una única sustitución';
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION vacaciones_v3.comprobar_sustitucion() FROM PUBLIC;
DROP TRIGGER IF EXISTS sustitucion_completa ON vacaciones_v3.resoluciones;
CREATE CONSTRAINT TRIGGER sustitucion_completa AFTER INSERT ON vacaciones_v3.resoluciones
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.resultado='SUSTITUIDA')
EXECUTE FUNCTION vacaciones_v3.comprobar_sustitucion();
DROP TRIGGER IF EXISTS sucesora_unica ON vacaciones_v3.solicitudes;
CREATE CONSTRAINT TRIGGER sucesora_unica AFTER INSERT ON vacaciones_v3.solicitudes
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.sustituye IS NOT NULL)
EXECUTE FUNCTION vacaciones_v3.comprobar_sustitucion();

COMMIT;
