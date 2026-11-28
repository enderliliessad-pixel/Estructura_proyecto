-- Aplicar después de la migración 11. El CHECK también valida el histórico.
BEGIN;
SET LOCAL search_path = pg_catalog, vacaciones_v3, pg_temp;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint
        WHERE conrelid = 'vacaciones_v3.permisos'::regclass AND conname = 'permiso_mismo_dia') THEN
        ALTER TABLE vacaciones_v3.permisos ADD CONSTRAINT permiso_mismo_dia
            CHECK (desde::date = hasta::date);
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint
        WHERE conrelid = 'vacaciones_v3.permisos'::regclass AND conname = 'permiso_horario_laboral') THEN
        ALTER TABLE vacaciones_v3.permisos ADD CONSTRAINT permiso_horario_laboral
            CHECK (extract(isodow FROM desde) BETWEEN 1 AND 5
        AND desde::time >= time '08:00' AND hasta::time <= time '16:00');
    END IF;
END $$;

-- La ocupación se decide por fecha y documento. Un mismo día puede pertenecer
-- a dos tramos fraccionados, cada uno con su propia cancelación o liberación.
CREATE OR REPLACE FUNCTION vacaciones_v3.validar_cruce_ausencias(
    titular bigint, tipo_nuevo vacaciones_v3.clase, primer_dia date, ultimo_dia date
) RETURNS void LANGUAGE plpgsql STABLE STRICT SECURITY INVOKER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE dia_ocupado date;
BEGIN
    IF tipo_nuevo = 'PERMISO' THEN
        IF EXISTS (
            SELECT FROM estado_documentos d
            WHERE d.id_empleado = titular AND d.tipo IN ('VACACIONES', 'ANTICIPADAS')
              AND primer_dia BETWEEN d.inicio AND d.fin AND d.efecto <> 'LIBERADO'
              AND NOT EXISTS (
                  SELECT FROM cancelaciones_parciales c
                  WHERE c.documento = d.id AND c.fecha_goce = primer_dia
              )
        ) THEN
            RAISE EXCEPTION 'El empleado tiene vacaciones activas el %; no se puede registrar el permiso.', primer_dia
                USING ERRCODE = 'V3001';
        END IF;
    ELSE
        SELECT min(p.desde::date) INTO dia_ocupado
        FROM permisos p JOIN estado_documentos d ON d.solicitud = p.solicitud AND d.tipo = 'PERMISO'
        WHERE p.id_empleado = titular AND d.efecto <> 'LIBERADO'
          AND p.desde::date BETWEEN primer_dia AND ultimo_dia;
        IF dia_ocupado IS NOT NULL THEN
            RAISE EXCEPTION 'El empleado tiene un permiso por horas activo el %; revise el rango de vacaciones.', dia_ocupado
                USING ERRCODE = 'V3001';
        END IF;
    END IF;
END $$;
REVOKE ALL ON FUNCTION vacaciones_v3.validar_cruce_ausencias(bigint,vacaciones_v3.clase,date,date) FROM PUBLIC;

CREATE OR REPLACE FUNCTION vacaciones_v3.preparar_solicitud() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE dia date; periodo saldos%ROWTYPE;
BEGIN
    PERFORM bloquear(NEW.id_empleado);
    NEW.presentada_en:=clock_timestamp(); dia:=(NEW.presentada_en AT TIME ZONE 'America/Guayaquil')::date;
    SELECT id INTO STRICT NEW.parametro FROM parametros WHERE vigente_desde<=dia ORDER BY vigente_desde DESC LIMIT 1;
    NEW.proporcional_calculado:=NULL; NEW.dias_comerciales:=NULL;
    IF NEW.sustituye IS NOT NULL AND EXISTS(SELECT FROM documentos_solicitud d
       LEFT JOIN efectos_documento e ON e.documento=d.id WHERE d.solicitud=NEW.sustituye AND e.efecto IS DISTINCT FROM 'LIBERADO'
       AND (d.tipo='PERMISO' OR EXISTS(SELECT FROM generate_series(0,d.fin-d.inicio) g(i)
          WHERE NOT EXISTS(SELECT FROM cancelaciones_parciales c WHERE c.documento=d.id AND c.fecha_goce=d.inicio+i)))) THEN
       RAISE EXCEPTION 'La petición sustituida aún tiene fechas activas'; END IF;
    IF NEW.tipo='PERMISO' THEN
       IF NEW.permite_anticipo OR NEW.cupo_redondeado_th IS NOT NULL THEN RAISE EXCEPTION 'Anticipo ajeno al permiso'; END IF;
       NEW.dias_computados:=0; RETURN NEW;
    END IF;
    PERFORM validar_cruce_ausencias(NEW.id_empleado, NEW.tipo, NEW.inicio, NEW.fin);
    PERFORM verificar_serie(NEW.id_empleado,dia);
    LOCK TABLE feriados IN SHARE MODE;
    IF NEW.inicio<dia OR (dias_laborales(dia,NEW.inicio+1)<3 AND nullif(trim(NEW.justificacion_plazo),'') IS NULL) THEN
       RAISE EXCEPTION 'Fecha pasada o preaviso inferior a tres días laborales sin justificación'; END IF;
    SELECT NEW.fin-NEW.inicio+1-count(*) INTO NEW.dias_computados FROM feriados
       WHERE obligatorio AND fecha BETWEEN NEW.inicio AND NEW.fin;
    IF NEW.dias_computados NOT BETWEEN 1 AND 15 THEN RAISE EXCEPTION 'El total de la petición debe ser de 1 a 15 días'; END IF;
    IF EXISTS(SELECT FROM documentos_solicitud d LEFT JOIN efectos_documento e ON e.documento=d.id
       WHERE d.id_empleado=NEW.id_empleado AND d.tipo<>'PERMISO' AND e.efecto IS DISTINCT FROM 'LIBERADO'
       AND d.inicio<=NEW.fin AND NEW.inicio<=d.fin AND EXISTS(
          SELECT FROM generate_series(0,least(d.fin,NEW.fin)-greatest(d.inicio,NEW.inicio)) g(i)
          WHERE NOT EXISTS(SELECT FROM cancelaciones_parciales c WHERE c.documento=d.id AND c.fecha_goce=greatest(d.inicio,NEW.inicio)+i)))
       THEN RAISE EXCEPTION 'Fechas ya reservadas o aprobadas'; END IF;
    SELECT * INTO STRICT periodo FROM saldos WHERE id_empleado=NEW.id_empleado AND inicio<=dia AND acreditacion>dia;
    NEW.dias_comerciales:=least(360,greatest(0,indice_360(dia)-indice_360(periodo.inicio)));
    NEW.proporcional_calculado:=NEW.dias_comerciales*15::numeric/360;
    -- TH elige el valor dentro de los límites del redondeo; el motor jamás redondea a favor o en contra.
    IF NEW.cupo_redondeado_th IS NOT NULL THEN
       PERFORM exigir_th(NEW.id_empleado,NEW.redondeado_por);
       IF NOT NEW.permite_anticipo OR NEW.cupo_redondeado_th NOT BETWEEN floor(NEW.proporcional_calculado) AND ceil(NEW.proporcional_calculado)
          THEN RAISE EXCEPTION 'El ajuste de TH debe corresponder al proporcional del anticipo'; END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION vacaciones_v3.controlar_permiso() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE s solicitudes%ROWTYPE;
BEGIN
    SELECT * INTO STRICT s FROM solicitudes WHERE id=NEW.solicitud;
    IF s.tipo<>'PERMISO' OR NEW.desde::date<>s.inicio OR (NEW.hasta-interval '1 second')::date<>s.fin THEN
       RAISE EXCEPTION 'El detalle del permiso no coincide con las fechas'; END IF;
    PERFORM bloquear(NEW.id_empleado);
    PERFORM validar_cruce_ausencias(NEW.id_empleado, s.tipo, NEW.desde::date, NEW.hasta::date);
    IF EXISTS(SELECT FROM permisos p JOIN documentos_solicitud d ON d.solicitud=p.solicitud
       LEFT JOIN efectos_documento e ON e.documento=d.id WHERE p.id_empleado=NEW.id_empleado
       AND e.efecto IS DISTINCT FROM 'LIBERADO' AND p.desde<NEW.hasta AND NEW.desde<p.hasta)
       THEN RAISE EXCEPTION 'Permisos superpuestos'; END IF;
    RETURN NEW;
END $$;
COMMIT;
