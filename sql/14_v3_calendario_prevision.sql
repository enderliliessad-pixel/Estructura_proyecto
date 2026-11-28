-- Aplicar después del bloque 13 con el propietario de las funciones.
BEGIN;
SET LOCAL search_path = pg_catalog, vacaciones_v3, pg_temp;
CREATE OR REPLACE FUNCTION vacaciones_v3.calendario_goce(desde date, hasta date)
RETURNS TABLE(dias_computados integer, feriados_excluidos date[])
LANGUAGE sql STABLE STRICT SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
    SELECT (hasta-desde+1)-count(*)::integer,
           coalesce(array_agg(fecha ORDER BY fecha), ARRAY[]::date[])
    FROM feriados WHERE obligatorio AND fecha BETWEEN desde AND hasta
$$;

-- La frontera se expresa como fracción del día de goce, incluida para ambos
-- documentos cuando el último día normal se consume solo parcialmente.
CREATE OR REPLACE FUNCTION vacaciones_v3.tramos_goce(desde date, hasta date, fechas date[], normales numeric)
RETURNS TABLE(tipo vacaciones_v3.clase, inicio date, fin date, dias numeric, fraccion_inicio numeric, fraccion_fin numeric)
LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
    WITH reparto AS (
        SELECT cardinality(fechas)-normales AS anticipo,
               fechas[floor(normales)::integer+1] AS frontera, normales-trunc(normales) AS fraccion
    )
    SELECT 'VACACIONES'::clase, desde,
           CASE WHEN anticipo=0 THEN hasta WHEN fraccion>0 THEN frontera ELSE frontera-1 END,
           normales, 0::numeric, CASE WHEN fraccion=0 THEN 1 ELSE fraccion END
    FROM reparto WHERE normales>0
    UNION ALL
    SELECT 'ANTICIPADAS'::clase, CASE WHEN normales=0 THEN desde ELSE frontera END,
           hasta, anticipo, fraccion, 1::numeric FROM reparto WHERE anticipo>0
$$;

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
    SELECT dias_computados INTO NEW.dias_computados FROM calendario_goce(NEW.inicio,NEW.fin);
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
CREATE OR REPLACE FUNCTION vacaciones_v3.repartir_solicitud() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE fechas date[]; normales numeric; tramo record; doc_normal bigint; doc_anticipo bigint;
        f record; restante numeric:=NEW.dias_computados; tomada numeric; asignado numeric:=0; parte numeric; posicion int;
BEGIN
    IF NEW.tipo='PERMISO' THEN PERFORM abrir_documento(NEW,'PERMISO',NEW.inicio,NEW.fin,0); RETURN NEW; END IF;
    INSERT INTO feriados_solicitud SELECT NEW.id,fecha,descripcion FROM feriados
       WHERE obligatorio AND fecha BETWEEN NEW.inicio AND NEW.fin;
    SELECT array_agg(NEW.inicio+i ORDER BY i) INTO fechas FROM generate_series(0,NEW.fin-NEW.inicio) g(i)
       WHERE NOT EXISTS(SELECT FROM feriados_solicitud WHERE solicitud=NEW.id AND fecha=NEW.inicio+i);
    SELECT least(restante,coalesce(sum(disponible),0)) INTO normales FROM fuentes(NEW.id_empleado,NEW.presentada_en)
       WHERE prioridad<4;
    IF normales<NEW.dias_computados AND NOT NEW.permite_anticipo THEN
        RAISE EXCEPTION 'Saldo normal insuficiente; se requiere petición con anticipo';
    END IF;
    FOR tramo IN SELECT * FROM tramos_goce(NEW.inicio,NEW.fin,fechas,normales)
                 ORDER BY tipo LOOP
        IF tramo.tipo='VACACIONES' THEN
            doc_normal:=abrir_documento(NEW,tramo.tipo,tramo.inicio,tramo.fin,tramo.dias,tramo.fraccion_inicio,tramo.fraccion_fin);
        ELSE
            doc_anticipo:=abrir_documento(NEW,tramo.tipo,tramo.inicio,tramo.fin,tramo.dias,tramo.fraccion_inicio,tramo.fraccion_fin);
        END IF;
    END LOOP;
    -- Una fecha puede usar dos fuentes normales: conservar ambas fracciones para devolverlas correctamente.
    FOR f IN SELECT * FROM fuentes(NEW.id_empleado,NEW.presentada_en,NEW.cupo_redondeado_th) WHERE disponible>0
       ORDER BY prioridad,fecha_origen,saldo,credito LOOP
       tomada:=least(restante,f.disponible);
       WHILE tomada>0 LOOP
          posicion:=floor(asignado)::int+1; parte:=least(tomada,posicion-asignado);
          INSERT INTO reservas_por_periodo(documento,id_empleado,saldo,credito,fecha_goce,dias,fecha)
          VALUES(CASE WHEN f.prioridad=4 THEN doc_anticipo ELSE doc_normal END,NEW.id_empleado,
             f.saldo,f.credito,fechas[posicion],parte,NEW.presentada_en);
          asignado:=asignado+parte; restante:=restante-parte; tomada:=tomada-parte;
       END LOOP;
       EXIT WHEN restante=0;
    END LOOP;
    IF restante>0 THEN RAISE EXCEPTION 'Anticipo insuficiente. Faltan % días',restante; END IF;
    RETURN NEW;
END $$;
COMMIT;
