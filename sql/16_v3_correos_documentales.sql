BEGIN;
CREATE TABLE IF NOT EXISTS vacaciones_v3.correos_documentales (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    documento bigint NOT NULL, version bigint NOT NULL, orden smallint NOT NULL,
    evento text NOT NULL, destinatario bigint NOT NULL REFERENCES core.empleados,
    archivo bigint NOT NULL REFERENCES vacaciones_v3.archivos,
    FOREIGN KEY(version,documento) REFERENCES vacaciones_v3.versiones(id,documento),
    UNIQUE(version,orden,evento,destinatario),
    intentos integer NOT NULL DEFAULT 0, disponible_en timestamptz NOT NULL DEFAULT now(),
    aceptado_en timestamptz, id_gmail text, omitido boolean NOT NULL DEFAULT false, ultimo_error text
);
CREATE INDEX IF NOT EXISTS correo_pendiente ON vacaciones_v3.correos_documentales(disponible_en,id)
    WHERE aceptado_en IS NULL AND NOT omitido;

CREATE OR REPLACE FUNCTION vacaciones_v3.encolar_correo_documental() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,vacaciones_v3,pg_temp AS $$
DECLARE doc bigint; ver bigint; pdf bigint; paso smallint := 0; evento_correo text; destino bigint;
BEGIN
    doc := NEW.documento;
    IF TG_TABLE_NAME='versiones' THEN
        ver:=NEW.id; pdf:=NEW.archivo_base; evento_correo:='REVISION';
    ELSIF TG_TABLE_NAME='intervenciones' THEN
        ver:=NEW.version; pdf:=NEW.salida; paso:=NEW.orden;
        IF NEW.decision='RECHAZADA' THEN RETURN NEW; END IF;
        evento_correo:=CASE WHEN NEW.decision='OBSERVADA' THEN 'OBSERVADA' ELSE 'REVISION' END;
    ELSE
        IF NEW.causa NOT IN ('APROBADA','RECHAZADA','REQUIERE_NUEVA_SOLICITUD') THEN RETURN NEW; END IF;
        evento_correo:=NEW.causa;
        SELECT v.id,coalesce((SELECT i.salida FROM intervenciones i WHERE i.version=v.id
                               ORDER BY i.orden DESC LIMIT 1),v.archivo_base)
          INTO STRICT ver,pdf FROM versiones v WHERE v.documento=doc ORDER BY v.numero DESC LIMIT 1;
    END IF;
    IF evento_correo='REVISION' THEN
        SELECT p.actor,p.orden INTO destino,paso FROM pasos_documento p
        WHERE p.documento=doc AND p.orden>paso ORDER BY p.orden LIMIT 1;
        IF destino IS NULL THEN RETURN NEW; END IF;
    ELSE
        SELECT id_empleado INTO STRICT destino FROM documentos_solicitud WHERE id=doc;
    END IF;
    INSERT INTO correos_documentales(documento,version,orden,evento,destinatario,archivo)
    VALUES(doc,ver,paso,evento_correo,destino,pdf) ON CONFLICT DO NOTHING;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION vacaciones_v3.encolar_correo_documental() FROM PUBLIC;
CREATE OR REPLACE TRIGGER correo_version AFTER INSERT ON vacaciones_v3.versiones
FOR EACH ROW EXECUTE FUNCTION vacaciones_v3.encolar_correo_documental();
CREATE OR REPLACE TRIGGER correo_intervencion AFTER INSERT ON vacaciones_v3.intervenciones
FOR EACH ROW EXECUTE FUNCTION vacaciones_v3.encolar_correo_documental();
CREATE OR REPLACE TRIGGER correo_resultado AFTER INSERT ON vacaciones_v3.efectos_documento
FOR EACH ROW EXECUTE FUNCTION vacaciones_v3.encolar_correo_documental();
COMMIT;
