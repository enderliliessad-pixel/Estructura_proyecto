-- Ejecutar sobre vacaciones_v3 existente. También se incluye en el consolidado para instalaciones nuevas.
BEGIN;
ALTER TABLE vacaciones_v3.permisos ADD COLUMN IF NOT EXISTS variante_documental text
    CHECK (variante_documental IN ('HORAS_NORMAL','HORAS_ANTICIPADA'));

CREATE TABLE IF NOT EXISTS vacaciones_v3.respaldos_permiso (
    permiso bigint NOT NULL REFERENCES vacaciones_v3.permisos(solicitud),
    archivo bigint NOT NULL REFERENCES vacaciones_v3.archivos(id),
    presentado_por bigint NOT NULL REFERENCES core.empleados(id_empleado),
    fecha timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(permiso, archivo)
);
CREATE OR REPLACE TRIGGER proteger BEFORE UPDATE OR DELETE ON vacaciones_v3.respaldos_permiso
    FOR EACH ROW EXECUTE FUNCTION vacaciones_v3.inmutable();

-- Conservar certificados iniciales y respaldos usados por cierres históricos.
CREATE OR REPLACE FUNCTION vacaciones_v3.validar_respaldo_presentado() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    IF NEW.documento_presentado IS NOT NULL
       AND NOT EXISTS (SELECT FROM respaldos_permiso WHERE permiso=NEW.permiso AND archivo=NEW.documento_presentado)
       AND NOT EXISTS (SELECT FROM permisos WHERE solicitud=NEW.permiso AND certificado=NEW.documento_presentado)
       AND NOT EXISTS (SELECT FROM cierres_permiso WHERE permiso=NEW.permiso AND documento_presentado=NEW.documento_presentado)
    THEN RAISE EXCEPTION 'El respaldo debe haber sido presentado para este permiso'; END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION vacaciones_v3.validar_respaldo_presentado() FROM PUBLIC;
CREATE OR REPLACE TRIGGER respaldo_presentado BEFORE INSERT ON vacaciones_v3.cierres_permiso
    FOR EACH ROW EXECUTE FUNCTION vacaciones_v3.validar_respaldo_presentado();
COMMIT;
