-- Ejecutar sobre vacaciones_v3 con la migración 12 instalada.
BEGIN;

CREATE OR REPLACE FUNCTION vacaciones_v3.verificar_archivista() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE titular bigint;
BEGIN
    SELECT id_empleado INTO STRICT titular FROM documentos_solicitud WHERE id=NEW.documento;
    PERFORM bloquear(titular);
    IF NOT EXISTS(SELECT FROM responsables r WHERE r.solicitante=titular AND r.rol='TH' AND r.empleado=NEW.archivado_por) THEN
       RAISE EXCEPTION 'El archivo corresponde al responsable de TH'; END IF;
    IF NOT EXISTS (SELECT FROM resoluciones r JOIN efectos_documento e ON e.documento=r.documento
        WHERE r.documento=NEW.documento AND r.resultado='APROBADA' AND e.efecto='APLICADO') THEN
        RAISE EXCEPTION 'El archivo requiere resolución aprobada y efecto aplicado';
    END IF;
    NEW.archivado_en:=clock_timestamp();
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION vacaciones_v3.nueva_version() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE anterior versiones%ROWTYPE; titular bigint;
BEGIN
    SELECT id_empleado INTO STRICT titular FROM documentos_solicitud WHERE id=NEW.documento;
    PERFORM bloquear(titular);
    PERFORM 1 FROM documentos_solicitud WHERE id=NEW.documento FOR UPDATE;
    IF EXISTS (SELECT FROM efectos_documento WHERE documento=NEW.documento AND efecto='LIBERADO') THEN
        RAISE EXCEPTION 'El tramo liberado tiene cerrado el circuito documental';
    END IF;
    IF EXISTS(SELECT FROM resoluciones WHERE documento=NEW.documento) THEN
        RAISE EXCEPTION 'Solicitud cerrada'; END IF;
    SELECT * INTO anterior FROM versiones WHERE documento=NEW.documento ORDER BY numero DESC LIMIT 1;
    IF anterior.id IS NOT NULL AND NOT EXISTS(SELECT FROM intervenciones
       WHERE version=anterior.id AND decision='OBSERVADA') THEN
        RAISE EXCEPTION 'Debe observar la versión antes de sustituirla'; END IF;
    PERFORM verificar_pdf_del_tramo(NEW.documento,NEW.archivo_base);
    NEW.numero:=coalesce(anterior.numero,0)+1;
    NEW.creado_en:=clock_timestamp();
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION vacaciones_v3.validar_intervencion() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE v versiones%ROWTYPE; p pasos_documento%ROWTYPE; previo bigint; empleado bigint;
BEGIN
    SELECT id_empleado INTO STRICT empleado FROM documentos_solicitud WHERE id=NEW.documento;
    PERFORM bloquear(empleado);
    PERFORM 1 FROM documentos_solicitud WHERE id=NEW.documento FOR UPDATE;
    IF EXISTS (SELECT FROM efectos_documento WHERE documento=NEW.documento AND efecto='LIBERADO') THEN
        RAISE EXCEPTION 'El tramo liberado tiene cerrado el circuito documental';
    END IF;
    SELECT * INTO STRICT v FROM versiones WHERE documento=NEW.documento ORDER BY numero DESC LIMIT 1;
    IF v.id<>NEW.version OR EXISTS(SELECT FROM resoluciones WHERE documento=NEW.documento)
       OR EXISTS(SELECT FROM intervenciones WHERE version=v.id AND decision<>'CONFORME') THEN
        RAISE EXCEPTION 'Versión cerrada, sustituida o con observaciones'; END IF;
    SELECT * INTO STRICT p FROM pasos_documento ps WHERE documento=NEW.documento AND NOT EXISTS
      (SELECT FROM intervenciones i WHERE i.version=v.id AND i.orden=ps.orden) ORDER BY orden LIMIT 1;
    IF p.orden<>NEW.orden OR p.actor<>NEW.actor OR
       (NEW.decision='CONFORME' AND p.firma_requerida AND NEW.medio='CHECK') THEN
        RAISE EXCEPTION 'Orden, responsable o medio incompatible con la ruta'; END IF;
    SELECT salida INTO previo FROM intervenciones WHERE version=v.id ORDER BY orden DESC LIMIT 1;
    IF NEW.entrada<>coalesce(previo,v.archivo_base) THEN RAISE EXCEPTION 'Cadena de archivos interrumpida'; END IF;
    PERFORM verificar_pdf_del_tramo(NEW.documento,NEW.salida);
    NEW.fecha:=clock_timestamp();
    RETURN NEW;
END $$;

COMMIT;
