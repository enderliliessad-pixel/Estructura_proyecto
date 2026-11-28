BEGIN;
SET LOCAL search_path=vacaciones_v3,pg_catalog;
ALTER TABLE vacaciones_v3.cierres_permiso
    ADD COLUMN IF NOT EXISTS anulados_excepcionales integer NOT NULL DEFAULT 0 CHECK (anulados_excepcionales>=0),
    ADD COLUMN IF NOT EXISTS certificado_medico_aceptado boolean;

CREATE OR REPLACE FUNCTION preparar_solicitud() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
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

CREATE OR REPLACE FUNCTION validar_cierre() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE p permisos%ROWTYPE; ultimo cierres_permiso%ROWTYPE; anulados_previos bigint; dia date; fin_ausencia date;
BEGIN
    SELECT * INTO STRICT p FROM permisos WHERE solicitud=NEW.permiso;
    NEW.id_empleado:=p.id_empleado; PERFORM bloquear(p.id_empleado); PERFORM exigir_th(p.id_empleado,NEW.actor);
    NEW.fecha:=clock_timestamp(); dia:=(NEW.fecha AT TIME ZONE 'America/Guayaquil')::date;
    fin_ausencia:=(p.hasta-interval '1 second')::date;
    LOCK TABLE feriados IN SHARE MODE;
    -- Tres jornadas hábiles completas después de la última fecha de ausencia.
    IF dias_laborales(fin_ausencia+1,dia)<3 THEN RAISE EXCEPTION 'Margen de tres días laborales aún abierto'; END IF;
    IF NOT EXISTS(SELECT FROM documentos_solicitud d JOIN efectos_documento e ON d.id=e.documento
       WHERE d.solicitud=p.solicitud AND e.efecto='APLICADO') THEN RAISE EXCEPTION 'Permiso sin aprobación'; END IF;
    SELECT * INTO ultimo FROM cierres_permiso WHERE permiso=p.solicitud ORDER BY id DESC LIMIT 1;
    IF NEW.anterior IS DISTINCT FROM ultimo.id THEN RAISE EXCEPTION 'Vincule la corrección con el último cierre'; END IF;
    IF NEW.anulados_excepcionales>0 AND (ultimo.id IS NULL OR NEW.anulados_excepcionales>ultimo.imputables
       OR (NEW.estado_respaldo,NEW.documento_presentado,NEW.recuperados,NEW.certificado_medico_aceptado)
          IS DISTINCT FROM
          (ultimo.estado_respaldo,ultimo.documento_presentado,ultimo.recuperados,ultimo.certificado_medico_aceptado)) THEN
        RAISE EXCEPTION 'La anulación requiere el cierre vigente y minutos imputables suficientes';
    END IF;
    NEW.certificado_medico_aceptado:=coalesce(NEW.certificado_medico_aceptado,false)
        OR (p.modalidad='MEDICO' AND NEW.estado_respaldo='ACEPTADO');
    IF NEW.certificado_medico_aceptado AND (NEW.estado_respaldo<>'ACEPTADO' OR NEW.recuperados>0) THEN
        RAISE EXCEPTION 'Un certificado médico aceptado no admite minutos recuperados';
    END IF;
    -- Las anulaciones permanecen vigentes incluso después de nuevos cierres correctivos.
    SELECT coalesce(sum(anulados_excepcionales),0) INTO anulados_previos FROM cierres_permiso WHERE permiso=NEW.permiso;
    IF NEW.recuperados + anulados_previos + NEW.anulados_excepcionales > p.minutos THEN
        RAISE EXCEPTION 'Los minutos recuperados o anulados superan la duración del permiso';
    END IF;
    NEW.imputables:=CASE WHEN NEW.estado_respaldo='ACEPTADO' THEN 0
        ELSE p.minutos-NEW.recuperados-anulados_previos-NEW.anulados_excepcionales END;
    RETURN NEW;
END $$;
COMMIT;
