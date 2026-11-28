-- ITQ / Paso 4. Instalación completa en esquema paralelo, una sola transacción.
-- Requiere core.empleados(id_empleado, id_unidad, cargo, fecha_ingreso) y core.unidades.
-- Ejecutar el archivo completo en DBeaver o SQL Editor con un propietario de ensayo.
-- No copia ni transforma expedientes históricos. No publicar este esquema privado.
BEGIN;
CREATE SCHEMA vacaciones_v3;
SET LOCAL search_path = vacaciones_v3, pg_catalog;

-- Consulta de ejemplo después de cargar los datos:
-- SELECT * FROM vacaciones_v3.resumen_saldo(2,clock_timestamp());
-- SELECT * FROM vacaciones_v3.estado_documentos WHERE id_empleado=2 ORDER BY solicitud,id;
-- Reservas con fecha_goce informada identifican el cargo de cada fecha de descanso.
--
-- CAPA 1. Reglas, petición y circuito documental.
CREATE TABLE parametros (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    vigente_desde date UNIQUE NOT NULL,
    dias_base smallint NOT NULL DEFAULT 15 CHECK (dias_base = 15),
    max_anticipo smallint NOT NULL DEFAULT 15 CHECK (max_anticipo = 15),
    max_por_solicitud smallint NOT NULL DEFAULT 15 CHECK (max_por_solicitud = 15),
    referencia text NOT NULL CHECK (trim(referencia) <> '')
);
-- Cargar la fecha efectiva respaldada por TH. No se inventa vigencia retroactiva.
CREATE TABLE feriados (
    fecha date PRIMARY KEY, descripcion text NOT NULL, obligatorio boolean NOT NULL DEFAULT true
);
CREATE TABLE archivos (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    clave_objeto text UNIQUE NOT NULL CHECK (trim(clave_objeto) <> ''),
    sha256 bytea NOT NULL CHECK (octet_length(sha256) = 32),
    registrado_en timestamptz NOT NULL DEFAULT statement_timestamp()
);
-- clave_objeto identifica una versión inmutable en almacenamiento privado. Hash de los bytes exactos.
CREATE TABLE saldos (
    id_saldo bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_empleado bigint NOT NULL REFERENCES core.empleados,
    inicio date NOT NULL, acreditacion date NOT NULL CHECK (acreditacion > inicio),
    parametro bigint NOT NULL REFERENCES parametros,
    dias_asignados numeric NOT NULL CHECK (dias_asignados BETWEEN 0 AND 30),
    utilizados_apertura numeric NOT NULL DEFAULT 0 CHECK (utilizados_apertura BETWEEN 0 AND dias_asignados),
    corte_apertura date, respaldo_apertura bigint REFERENCES archivos,
    CHECK ((corte_apertura IS NULL) = (respaldo_apertura IS NULL)),
    CHECK (utilizados_apertura = 0 OR corte_apertura IS NOT NULL),
    UNIQUE(id_empleado,inicio), UNIQUE(id_saldo,id_empleado)
);
CREATE FUNCTION verificar_periodo() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE ingreso date; n integer; regla parametros%ROWTYPE;
BEGIN
    PERFORM bloquear(NEW.id_empleado);
    SELECT fecha_ingreso INTO STRICT ingreso FROM core.empleados WHERE id_empleado = NEW.id_empleado;
    SELECT * INTO STRICT regla FROM parametros WHERE vigente_desde<=NEW.inicio ORDER BY vigente_desde DESC LIMIT 1;
    NEW.parametro:=regla.id;
    n := extract(year FROM NEW.inicio) - extract(year FROM ingreso);
    IF ingreso IS NULL OR n < 0 OR NEW.inicio <> (ingreso + make_interval(years=>n))::date
       OR NEW.acreditacion <> (ingreso + make_interval(years=>n+1))::date THEN
        RAISE EXCEPTION 'Período incompatible con el aniversario en Core';
    END IF;
    IF NEW.respaldo_apertura IS NULL THEN
        NEW.dias_asignados:=regla.dias_base+least(15,greatest(0,n+1-5));
    ELSIF NEW.dias_asignados IS NULL THEN
        RAISE EXCEPTION 'Indique la asignación que consta en la apertura histórica';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER periodo_anual BEFORE INSERT ON saldos FOR EACH ROW EXECUTE FUNCTION verificar_periodo();

-- Mes comercial: intervalo [inicio,corte), último día de febrero y día 31 como día 30.
-- Se recorta al período. Caso de un aniversario completo: siempre 360 días.
CREATE FUNCTION indice_360(d date) RETURNS integer LANGUAGE sql IMMUTABLE STRICT AS $$
 SELECT extract(year FROM d)::int*360 + (extract(month FROM d)::int-1)*30 +
   CASE WHEN extract(month FROM d)=2 AND extract(day FROM d+1)=1 THEN 30
        ELSE least(30,extract(day FROM d)::int) END
$$;
CREATE FUNCTION dias_proporcionales(inicio date, aniversario date, corte date, base_anual numeric)
RETURNS numeric LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
 SELECT CASE WHEN corte <= inicio THEN 0 WHEN corte >= aniversario THEN base_anual
 ELSE (least(360,greatest(0,indice_360(corte)-indice_360(inicio))) * base_anual / 360) END
$$;

CREATE TYPE clase AS ENUM ('VACACIONES','ANTICIPADAS','PERMISO');
CREATE TYPE funcion AS ENUM ('ENTREGA','AUTORIZACION','REVISION_TH','FIRMA');
CREATE TYPE perfil AS ENUM ('PERSONAL_ACADEMICO','PERSONAL_ADMINISTRATIVO','COORD_ACADEMICO',
    'COORD_ADMINISTRATIVO','VINCULACION_PRACTICAS','TALENTO_HUMANO');
CREATE TABLE rutas (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, unidad bigint NOT NULL REFERENCES core.unidades,
    cargo text NOT NULL CHECK (trim(cargo)<>''), tipo clase NOT NULL, vigente_desde date NOT NULL,
    perfil perfil NOT NULL, formulario text NOT NULL, referencia text NOT NULL, UNIQUE(unidad,cargo,tipo,vigente_desde)
);
CREATE TABLE pasos_ruta (
    ruta bigint NOT NULL REFERENCES rutas, orden smallint NOT NULL CHECK (orden>0),
    funcion funcion NOT NULL, rol text NOT NULL CHECK(trim(rol)<>''), firma_requerida boolean NOT NULL,
    PRIMARY KEY(ruta,orden)
);
-- Directorio de autoridades por solicitante y rol. Admite diferentes jefes dentro de una unidad.
CREATE TABLE responsables (
    solicitante bigint NOT NULL REFERENCES core.empleados, rol text NOT NULL,
    empleado bigint NOT NULL REFERENCES core.empleados, PRIMARY KEY(solicitante,rol)
);

CREATE FUNCTION dias_laborales(desde date, hasta_exclusivo date) RETURNS integer
LANGUAGE sql STABLE SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
 SELECT count(*)::int FROM generate_series(0,hasta_exclusivo-desde-1) g(i)
 WHERE extract(isodow FROM desde+i)<=5 AND NOT EXISTS
   (SELECT FROM feriados f WHERE f.fecha=desde+i AND f.obligatorio)
$$;
CREATE TABLE solicitudes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, id_empleado bigint NOT NULL REFERENCES core.empleados,
    tipo clase NOT NULL CHECK(tipo IN ('VACACIONES','PERMISO')), inicio date NOT NULL, fin date NOT NULL CHECK(fin>=inicio),
    motivo text NOT NULL CHECK(trim(motivo)<>''), justificacion_plazo text CHECK(trim(justificacion_plazo)<>''),
    presentada_en timestamptz NOT NULL DEFAULT statement_timestamp(),
    parametro bigint NOT NULL REFERENCES parametros, -- El solicitante permite o descarta cubrir el faltante mediante anticipo.
    permite_anticipo boolean NOT NULL DEFAULT false,
    proporcional_calculado numeric, dias_comerciales integer,
    cupo_redondeado_th numeric CHECK(cupo_redondeado_th BETWEEN 0 AND 15),
    redondeado_por bigint REFERENCES core.empleados,
    CHECK ((cupo_redondeado_th IS NULL)=(redondeado_por IS NULL)),
    dias_computados integer NOT NULL CHECK(dias_computados>=0),
    sustituye bigint, UNIQUE(id,id_empleado), FOREIGN KEY(sustituye,id_empleado) REFERENCES solicitudes(id,id_empleado),
    CHECK(sustituye IS DISTINCT FROM id)
);
CREATE TABLE feriados_solicitud (
    solicitud bigint NOT NULL REFERENCES solicitudes, fecha date NOT NULL, descripcion text NOT NULL,
    PRIMARY KEY(solicitud,fecha)
);
CREATE TABLE documentos_solicitud (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    solicitud bigint NOT NULL, id_empleado bigint NOT NULL, tipo clase NOT NULL,
    inicio date NOT NULL, fin date NOT NULL CHECK(fin>=inicio),
    dias numeric NOT NULL CHECK(dias BETWEEN 0 AND 15),
    -- Fracciones de día de goce en las fechas de frontera, sin convertirlas a horas de reloj.
    fraccion_inicio numeric NOT NULL DEFAULT 0 CHECK(fraccion_inicio>=0 AND fraccion_inicio<1),
    fraccion_fin numeric NOT NULL DEFAULT 1 CHECK(fraccion_fin>0 AND fraccion_fin<=1),
    CHECK(inicio<>fin OR fraccion_inicio<fraccion_fin),
    ruta bigint NOT NULL REFERENCES rutas,
    FOREIGN KEY(solicitud,id_empleado) REFERENCES solicitudes(id,id_empleado),
    UNIQUE(solicitud,tipo), UNIQUE(id,id_empleado),
    CHECK((tipo='PERMISO')=(dias=0))
);
CREATE TABLE pasos_documento (
    documento bigint NOT NULL REFERENCES documentos_solicitud, orden smallint NOT NULL, funcion funcion NOT NULL,
    rol text NOT NULL, actor bigint NOT NULL REFERENCES core.empleados, firma_requerida boolean NOT NULL,
    PRIMARY KEY(documento,orden)
);
CREATE TABLE versiones (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, documento bigint NOT NULL REFERENCES documentos_solicitud,
    numero integer NOT NULL CHECK(numero>0), archivo_base bigint NOT NULL REFERENCES archivos,
    creado_por bigint NOT NULL REFERENCES core.empleados, creado_en timestamptz NOT NULL DEFAULT statement_timestamp(),
    UNIQUE(documento,numero), UNIQUE(id,documento)
);
CREATE TYPE decision AS ENUM ('CONFORME','OBSERVADA','RECHAZADA');
CREATE TYPE evidencia AS ENUM ('CHECK','ELECTRONICA','AUTOGRAFA_ESCANEADA');
CREATE TABLE intervenciones (
    version bigint NOT NULL, documento bigint NOT NULL, orden smallint NOT NULL,
    actor bigint NOT NULL REFERENCES core.empleados, registrado_por bigint NOT NULL REFERENCES core.empleados,
    decision decision NOT NULL, medio evidencia NOT NULL, entrada bigint NOT NULL REFERENCES archivos,
    salida bigint NOT NULL REFERENCES archivos, constancia text, observacion text,
    fecha timestamptz NOT NULL DEFAULT statement_timestamp(), PRIMARY KEY(version,orden),
    FOREIGN KEY(version,documento) REFERENCES versiones(id,documento),
    FOREIGN KEY(documento,orden) REFERENCES pasos_documento,
    CHECK(decision='CONFORME' OR nullif(trim(observacion),'') IS NOT NULL),
    CHECK(medio='CHECK' OR nullif(trim(constancia),'') IS NOT NULL),
    CHECK(medio<>'CHECK' OR entrada=salida)
);
CREATE TABLE resoluciones (
    documento bigint PRIMARY KEY REFERENCES documentos_solicitud, version bigint,
    resultado text NOT NULL CHECK(resultado IN ('APROBADA','RECHAZADA','CANCELADA')),
    actor bigint NOT NULL REFERENCES core.empleados, fecha timestamptz NOT NULL DEFAULT statement_timestamp(),
    motivo text, archivo_final bigint REFERENCES archivos,
    autoriza_cancelacion bigint REFERENCES core.empleados,
    CHECK((resultado='CANCELADA')=(autoriza_cancelacion IS NOT NULL)),
    FOREIGN KEY(version,documento) REFERENCES versiones(id,documento),
    CHECK((resultado='APROBADA')=(archivo_final IS NOT NULL)),
    CHECK(resultado='CANCELADA' OR version IS NOT NULL),
    CHECK(resultado='APROBADA' OR nullif(trim(motivo),'') IS NOT NULL)
);
-- Acuse del archivo físico institucional. La FK apunta exactamente al PDF de la resolución.
ALTER TABLE resoluciones ADD UNIQUE(documento,archivo_final);
CREATE TABLE archivo_expediente (
    documento bigint PRIMARY KEY, pdf_final bigint NOT NULL,
    referencia_fisica text NOT NULL CHECK(trim(referencia_fisica)<>''),
    archivado_por bigint NOT NULL REFERENCES core.empleados, archivado_en timestamptz NOT NULL DEFAULT statement_timestamp(),
    FOREIGN KEY(documento,pdf_final) REFERENCES resoluciones(documento,archivo_final)
);
CREATE FUNCTION verificar_archivista() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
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
CREATE TRIGGER validar BEFORE INSERT ON archivo_expediente FOR EACH ROW EXECUTE FUNCTION verificar_archivista();
CREATE TABLE permisos (
    solicitud bigint PRIMARY KEY, id_empleado bigint NOT NULL, modalidad text NOT NULL
      CHECK(modalidad IN ('MEDICO','RECUPERABLE','CARGO_VACACIONES')),
    desde timestamp(0) NOT NULL, hasta timestamp(0) NOT NULL,
    minutos integer GENERATED ALWAYS AS ((extract(epoch FROM hasta-desde)/60)::int) STORED,
    certificado bigint REFERENCES archivos,
    CONSTRAINT permiso_mismo_dia CHECK (desde::date = hasta::date),
    CONSTRAINT permiso_horario_laboral CHECK (extract(isodow FROM desde) BETWEEN 1 AND 5
        AND desde::time >= time '08:00' AND hasta::time <= time '16:00'),
    CHECK(hasta>desde AND extract(second FROM desde)=0 AND extract(second FROM hasta)=0),
    FOREIGN KEY(solicitud,id_empleado) REFERENCES solicitudes(id,id_empleado), UNIQUE(solicitud,id_empleado)
);
CREATE FUNCTION verificar_serie(empleado bigint, corte date) RETURNS void LANGUAGE plpgsql
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE ingreso date;
BEGIN
    SELECT fecha_ingreso INTO STRICT ingreso FROM core.empleados WHERE id_empleado=empleado;
    IF ingreso IS NULL OR ingreso>corte THEN RAISE EXCEPTION 'Corte anterior al ingreso o ingreso desconocido'; END IF;
    IF EXISTS(SELECT FROM generate_series(0,extract(year FROM corte)::int-extract(year FROM ingreso)::int) n
       WHERE (ingreso+make_interval(years=>n))::date<=corte AND NOT EXISTS(SELECT FROM saldos s
         WHERE s.id_empleado=empleado AND s.inicio=(ingreso+make_interval(years=>n))::date
           AND (s.corte_apertura IS NULL OR s.corte_apertura<=corte))) THEN
        RAISE EXCEPTION 'Falta un período o la apertura no cubre esa fecha de corte'; END IF;
END $$;
CREATE FUNCTION bloquear(empleado bigint) RETURNS void LANGUAGE plpgsql
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    IF current_setting('transaction_isolation')<>'read committed' THEN
        RAISE EXCEPTION 'Usar READ COMMITTED para el bloqueo operativo por empleado'; END IF;
    PERFORM 1 FROM core.empleados WHERE id_empleado=empleado FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Empleado inexistente'; END IF;
END $$;

-- Comprobar el hash entre los dos tramos evita archivar el mismo PDF aunque se haya subido con otra clave.
CREATE FUNCTION verificar_pdf_del_tramo(tramo bigint, archivo bigint) RETURNS void LANGUAGE plpgsql
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    IF EXISTS(SELECT FROM documentos_solicitud d JOIN documentos_solicitud otro ON otro.solicitud=d.solicitud AND otro.id<>d.id
       JOIN versiones v ON v.documento=otro.id
       JOIN archivos f ON f.id=v.archivo_base OR EXISTS(SELECT FROM intervenciones i WHERE i.version=v.id AND i.salida=f.id)
       WHERE d.id=tramo AND f.sha256=(SELECT a.sha256 FROM archivos a WHERE a.id=archivo)) THEN
       RAISE EXCEPTION 'El PDF ya pertenece al otro tramo de esta petición'; END IF;
END $$;
CREATE FUNCTION nueva_version() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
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
CREATE TRIGGER versionar BEFORE INSERT ON versiones FOR EACH ROW EXECUTE FUNCTION nueva_version();

CREATE FUNCTION validar_intervencion() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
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
CREATE TRIGGER validar BEFORE INSERT ON intervenciones FOR EACH ROW EXECUTE FUNCTION validar_intervencion();

CREATE FUNCTION validar_resolucion() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE v versiones%ROWTYPE; ultimo intervenciones%ROWTYPE; titular bigint;
BEGIN
    SELECT id_empleado INTO STRICT titular FROM documentos_solicitud WHERE id=NEW.documento;
    PERFORM bloquear(titular);
    PERFORM 1 FROM documentos_solicitud WHERE id=NEW.documento FOR UPDATE;
    SELECT * INTO v FROM versiones WHERE documento=NEW.documento ORDER BY numero DESC LIMIT 1;
    IF NEW.version IS DISTINCT FROM v.id THEN RAISE EXCEPTION 'La resolución exige la versión vigente'; END IF;
    SELECT * INTO ultimo FROM intervenciones WHERE version=v.id ORDER BY orden DESC LIMIT 1;
    IF NEW.resultado='APROBADA' AND (ultimo.version IS NULL OR ultimo.decision<>'CONFORME'
       OR NEW.archivo_final IS DISTINCT FROM ultimo.salida OR EXISTS(
         SELECT FROM pasos_documento p WHERE p.documento=NEW.documento AND NOT EXISTS
          (SELECT FROM intervenciones i WHERE i.version=v.id AND i.orden=p.orden AND i.decision='CONFORME'))) THEN
        RAISE EXCEPTION 'Faltan conformidades o el binario final es incorrecto'; END IF;
    IF NEW.resultado='RECHAZADA' AND ultimo.decision IS DISTINCT FROM 'RECHAZADA' THEN
        RAISE EXCEPTION 'Falta el rechazo de la autoridad asignada al paso'; END IF;
    IF NEW.resultado='CANCELADA' AND (NOT EXISTS(SELECT FROM pasos_documento WHERE documento=NEW.documento
       AND funcion='AUTORIZACION' AND actor=NEW.autoriza_cancelacion) OR NOT EXISTS(SELECT FROM responsables
       WHERE solicitante=titular AND rol='TH' AND responsables.empleado=NEW.actor)) THEN
        RAISE EXCEPTION 'Cancelación pendiente de autoridad competente o registro TH'; END IF;
    IF NEW.resultado='CANCELADA' AND ultimo.decision='RECHAZADA' THEN RAISE EXCEPTION 'Ya existe rechazo'; END IF;
    NEW.fecha:=clock_timestamp();
    RETURN NEW;
END $$;
CREATE TRIGGER validar BEFORE INSERT ON resoluciones FOR EACH ROW EXECUTE FUNCTION validar_resolucion();

-- Una resolución por documento. El efecto contable se evalúa después, considerando su petición.
CREATE FUNCTION aplicar_decision() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    IF NEW.decision='RECHAZADA' OR (NEW.decision='CONFORME' AND NOT EXISTS(
       SELECT FROM pasos_documento WHERE documento=NEW.documento AND orden>NEW.orden)) THEN
       INSERT INTO resoluciones(documento,version,resultado,actor,motivo,archivo_final)
       VALUES(NEW.documento,NEW.version,CASE NEW.decision WHEN 'RECHAZADA' THEN 'RECHAZADA' ELSE 'APROBADA' END,
              NEW.actor,NEW.observacion,CASE WHEN NEW.decision='CONFORME' THEN NEW.salida END);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER decidir AFTER INSERT ON intervenciones FOR EACH ROW EXECUTE FUNCTION aplicar_decision();


-- CAPA 2. Efectos por documento y detalle del cargo por fuente y fecha de goce.
-- Una fila definitiva por documento sirve también de aviso durable al trabajador.
CREATE TABLE efectos_documento (
    documento bigint PRIMARY KEY REFERENCES documentos_solicitud,
    efecto text NOT NULL CHECK(efecto IN ('APLICADO','LIBERADO')),
    causa text NOT NULL, resolucion_origen bigint NOT NULL REFERENCES resoluciones(documento),
    fecha timestamptz NOT NULL
);
CREATE FUNCTION resolver_efectos() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE peticion bigint; instante timestamptz:=NEW.fecha;
BEGIN
    SELECT solicitud INTO STRICT peticion FROM documentos_solicitud WHERE id=NEW.documento;
    INSERT INTO efectos_documento(documento,efecto,causa,resolucion_origen,fecha)
    SELECT d.id,
      CASE WHEN x.resultado='APROBADA' AND NOT dependencia.impedido THEN 'APLICADO' ELSE 'LIBERADO' END,
      CASE WHEN x.resultado IN ('RECHAZADA','CANCELADA') THEN x.resultado
           WHEN dependencia.impedido THEN 'REQUIERE_NUEVA_SOLICITUD' ELSE 'APROBADA' END,
      NEW.documento,instante
    FROM documentos_solicitud d LEFT JOIN resoluciones x ON x.documento=d.id
    LEFT JOIN documentos_solicitud normal ON d.tipo='ANTICIPADAS' AND normal.solicitud=d.solicitud AND normal.tipo='VACACIONES'
    LEFT JOIN resoluciones rn ON rn.documento=normal.id
    CROSS JOIN LATERAL (SELECT coalesce(rn.resultado IN ('RECHAZADA','CANCELADA'),false) impedido) dependencia
    WHERE d.solicitud=peticion AND (dependencia.impedido OR x.resultado IN ('RECHAZADA','CANCELADA')
        OR (x.resultado='APROBADA' AND (normal.id IS NULL OR rn.resultado='APROBADA')))
    ON CONFLICT(documento) DO NOTHING;
    RETURN NEW;
END $$;
CREATE TRIGGER aplicar AFTER INSERT ON resoluciones FOR EACH ROW EXECUTE FUNCTION resolver_efectos();
CREATE VIEW estado_documentos AS
 SELECT d.id,d.solicitud,d.id_empleado,d.tipo,d.inicio,d.fin,d.dias,x.resultado AS decision_documental,
        coalesce(e.efecto,'PENDIENTE') AS efecto,e.causa,e.fecha
 FROM documentos_solicitud d LEFT JOIN resoluciones x ON x.documento=d.id LEFT JOIN efectos_documento e ON e.documento=d.id;

CREATE TABLE reservas_por_periodo (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, documento bigint, conversion bigint, id_empleado bigint NOT NULL,
    saldo bigint, credito bigint, fecha_goce date, dias numeric NOT NULL CHECK(dias>0 AND dias<'Infinity'::numeric),
    fecha timestamptz NOT NULL,
    CHECK(num_nonnulls(documento,conversion)=1 AND num_nonnulls(saldo,credito)=1),
    CHECK((documento IS NOT NULL)=(fecha_goce IS NOT NULL)), CHECK(documento IS NULL OR dias<=1),
    FOREIGN KEY(documento,id_empleado) REFERENCES documentos_solicitud(id,id_empleado),
    FOREIGN KEY(saldo,id_empleado) REFERENCES saldos(id_saldo,id_empleado)
);
CREATE INDEX reserva_saldo ON reservas_por_periodo(saldo);
CREATE INDEX reserva_credito ON reservas_por_periodo(credito);
CREATE INDEX reserva_documento ON reservas_por_periodo(documento,fecha_goce);
CREATE INDEX reserva_conversion ON reservas_por_periodo(conversion);
CREATE TABLE cancelaciones_parciales (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, documento bigint NOT NULL REFERENCES documentos_solicitud,
    fecha_goce date NOT NULL, autoriza bigint NOT NULL REFERENCES core.empleados,
    registra_th bigint NOT NULL REFERENCES core.empleados, motivo text NOT NULL CHECK(trim(motivo)<>''),
    fecha timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(documento,fecha_goce)
);
CREATE TABLE reintegros (
    reserva bigint PRIMARY KEY REFERENCES reservas_por_periodo, cancelacion bigint REFERENCES cancelaciones_parciales,
    reversion bigint, fecha timestamptz NOT NULL, CHECK(num_nonnulls(cancelacion,reversion)=1)
);
CREATE FUNCTION movimiento_al_corte(instante timestamptz)
RETURNS TABLE(saldo bigint,credito bigint,usados numeric,reservados numeric)
LANGUAGE sql STABLE SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
 SELECT r.saldo,r.credito,
    sum(CASE WHEN (r.conversion IS NOT NULL OR e.efecto='APLICADO') AND i.reserva IS NULL THEN r.dias ELSE 0 END),
    sum(CASE WHEN r.documento IS NOT NULL AND e.documento IS NULL THEN r.dias ELSE 0 END)
 FROM reservas_por_periodo r LEFT JOIN efectos_documento e ON e.documento=r.documento AND e.fecha<=instante
 LEFT JOIN reintegros i ON i.reserva=r.id AND i.fecha<=instante WHERE r.fecha<=instante GROUP BY r.saldo,r.credito
$$;
CREATE FUNCTION balance(corte timestamptz)
RETURNS TABLE(id_saldo bigint,id_empleado bigint,inicio date,acreditacion date,dias_asignados numeric,
             dias_utilizados numeric,dias_reservados numeric,dias_libres numeric)
LANGUAGE sql STABLE SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
 SELECT s.id_saldo,s.id_empleado,s.inicio,s.acreditacion,s.dias_asignados,
        s.utilizados_apertura+coalesce(m.usados,0),coalesce(m.reservados,0),
        s.dias_asignados-s.utilizados_apertura-coalesce(m.usados,0)-coalesce(m.reservados,0)
 FROM saldos s LEFT JOIN movimiento_al_corte(corte) m ON m.saldo=s.id_saldo
 WHERE s.inicio<=(corte AT TIME ZONE 'America/Guayaquil')::date
   AND (s.corte_apertura IS NULL OR s.corte_apertura<=(corte AT TIME ZONE 'America/Guayaquil')::date)
$$;
CREATE FUNCTION asentar_cancelacion() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE d documentos_solicitud%ROWTYPE;
BEGIN
    SELECT * INTO STRICT d FROM documentos_solicitud WHERE id=NEW.documento;
    PERFORM bloquear(d.id_empleado);
    IF d.tipo='PERMISO' OR NEW.fecha_goce NOT BETWEEN d.inicio AND d.fin OR NOT EXISTS
       (SELECT FROM efectos_documento WHERE documento=d.id AND efecto='APLICADO') THEN
        RAISE EXCEPTION 'La fecha debe pertenecer a un tramo autorizado para goce'; END IF;
    IF NOT EXISTS(SELECT FROM pasos_documento WHERE documento=d.id AND funcion='AUTORIZACION' AND actor=NEW.autoriza)
       OR NOT EXISTS(SELECT FROM responsables WHERE solicitante=d.id_empleado AND rol='TH' AND empleado=NEW.registra_th)
       THEN RAISE EXCEPTION 'La cancelación requiere autoridad competente y registro de TH'; END IF;
    NEW.fecha:=clock_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER validar BEFORE INSERT ON cancelaciones_parciales FOR EACH ROW EXECUTE FUNCTION asentar_cancelacion();
CREATE FUNCTION devolver_fecha() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    INSERT INTO reintegros(reserva,cancelacion,fecha) SELECT id,NEW.id,NEW.fecha FROM reservas_por_periodo
       WHERE documento=NEW.documento AND fecha_goce=NEW.fecha_goce;
    RETURN NEW;
END $$;
CREATE TRIGGER devolver AFTER INSERT ON cancelaciones_parciales FOR EACH ROW EXECUTE FUNCTION devolver_fecha();

-- CAPA 3. Créditos individuales, integración de fuentes y cierres por horas.
CREATE TABLE creditos_compensatorios (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, id_empleado bigint NOT NULL REFERENCES core.empleados,
    evento text NOT NULL CHECK(trim(evento)<>''), fecha_evento date NOT NULL, dias numeric NOT NULL CHECK(dias>0 AND dias<'Infinity'::numeric),
    otorgado_por bigint NOT NULL REFERENCES core.empleados, fecha timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(id_empleado,evento,fecha_evento), UNIQUE(id,id_empleado)
);
ALTER TABLE reservas_por_periodo ADD FOREIGN KEY(credito,id_empleado) REFERENCES creditos_compensatorios(id,id_empleado);
CREATE FUNCTION exigir_th(titular bigint,actor bigint) RETURNS void LANGUAGE plpgsql
SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    IF NOT EXISTS(SELECT FROM responsables WHERE solicitante=titular AND rol='TH' AND empleado=actor) THEN
        RAISE EXCEPTION 'El actor no está designado por TH para este empleado'; END IF;
END $$;
CREATE FUNCTION otorgar_credito() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    PERFORM bloquear(NEW.id_empleado); PERFORM exigir_th(NEW.id_empleado,NEW.otorgado_por);
    NEW.fecha:=clock_timestamp();
    IF NEW.fecha_evento>(NEW.fecha AT TIME ZONE 'America/Guayaquil')::date THEN RAISE EXCEPTION 'Asistencia futura'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER otorgar BEFORE INSERT ON creditos_compensatorios FOR EACH ROW EXECUTE FUNCTION otorgar_credito();

-- Devuelve saldos al instante del trámite. Sólo la última acreditación es saldo actual.
-- El período en curso genera anticipo sobre 15 días; el plus del propio período se acredita al aniversario.
CREATE FUNCTION fuentes(titular bigint, instante timestamptz, redondeo_th numeric DEFAULT NULL)
RETURNS TABLE(prioridad integer,saldo bigint,credito bigint,fecha_origen date,disponible numeric,reservado numeric)
LANGUAGE sql STABLE SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
 WITH corte AS (SELECT (instante AT TIME ZONE 'America/Guayaquil')::date dia),
 periodos AS (SELECT b.*,c.dia,max(acreditacion) FILTER(WHERE acreditacion<=c.dia) OVER() ultima
   FROM balance(instante) b CROSS JOIN corte c WHERE b.id_empleado=titular)
 SELECT CASE WHEN p.acreditacion>p.dia THEN 4 WHEN p.acreditacion=p.ultima THEN 3 ELSE 1 END,
   p.id_saldo,NULL::bigint,p.inicio,
   CASE WHEN p.acreditacion<=p.dia THEN p.dias_libres ELSE greatest(0,least(15,p.dias_asignados,
      coalesce(redondeo_th,dias_proporcionales(p.inicio,p.acreditacion,p.dia,15)))-p.dias_utilizados-p.dias_reservados) END,
   p.dias_reservados FROM periodos p
 UNION ALL SELECT 2,NULL::bigint,c.id,c.fecha_evento,c.dias-coalesce(m.usados,0)-coalesce(m.reservados,0),
   coalesce(m.reservados,0) FROM creditos_compensatorios c LEFT JOIN movimiento_al_corte(instante) m ON m.credito=c.id
   WHERE c.id_empleado=titular AND c.fecha<=instante
$$;
CREATE FUNCTION resumen_saldo(empleado bigint, instante timestamptz)
RETURNS TABLE(total_disponible numeric,compensatorios_libres numeric,total_reservado_acreditado numeric,
              total_reservado_anticipo numeric,total_anticipable numeric,proporcional_base_periodo_actual numeric)
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE dia date:=(instante AT TIME ZONE 'America/Guayaquil')::date;
BEGIN
    PERFORM verificar_serie(empleado,dia);
    RETURN QUERY SELECT coalesce(sum(disponible) FILTER(WHERE prioridad<4),0),
        coalesce(sum(disponible) FILTER(WHERE prioridad=2),0),coalesce(sum(reservado) FILTER(WHERE prioridad<4),0),
        coalesce(sum(reservado) FILTER(WHERE prioridad=4),0),coalesce(sum(disponible) FILTER(WHERE prioridad=4),0),
        coalesce((SELECT dias_proporcionales(s.inicio,s.acreditacion,dia,15) FROM saldos s
                  WHERE s.id_empleado=empleado AND s.inicio<=dia AND dia<s.acreditacion),0)
      FROM fuentes(empleado,instante);
END $$;
-- La casilla de entrega del jefe se registra junto con su intervención en esa versión.
ALTER TABLE intervenciones ADD COLUMN entrega_verificada boolean NOT NULL DEFAULT false;
CREATE FUNCTION exigir_entrega() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    IF NEW.decision='CONFORME' AND EXISTS(SELECT FROM pasos_documento p JOIN documentos_solicitud d ON d.id=p.documento
        WHERE p.documento=NEW.documento AND p.orden=NEW.orden AND p.rol='JEFE_INMEDIATO' AND d.tipo<>'PERMISO')
        AND NOT NEW.entrega_verificada THEN RAISE EXCEPTION 'Falta el visto bueno sobre entrega de actividades'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER entrega BEFORE INSERT ON intervenciones FOR EACH ROW EXECUTE FUNCTION exigir_entrega();

CREATE FUNCTION abrir_documento(s solicitudes, tramo clase, inicio_tramo date, fin_tramo date, cantidad numeric, desde_fraccion numeric DEFAULT 0, hasta_fraccion numeric DEFAULT 1)
RETURNS bigint LANGUAGE plpgsql SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE ruta_elegida rutas%ROWTYPE; nuevo bigint; roles text[]; autoridad text;
BEGIN
    SELECT r.* INTO STRICT ruta_elegida FROM rutas r JOIN core.empleados e ON e.id_empleado=s.id_empleado
       WHERE r.unidad=e.id_unidad AND r.cargo=e.cargo AND r.tipo=tramo
         AND r.vigente_desde<=(s.presentada_en AT TIME ZONE 'America/Guayaquil')::date
       ORDER BY r.vigente_desde DESC LIMIT 1;
    INSERT INTO documentos_solicitud(solicitud,id_empleado,tipo,inicio,fin,dias,ruta,fraccion_inicio,fraccion_fin)
    VALUES(s.id,s.id_empleado,tramo,inicio_tramo,fin_tramo,cantidad,ruta_elegida.id,desde_fraccion,hasta_fraccion) RETURNING id INTO nuevo;
    INSERT INTO pasos_documento SELECT nuevo,p.orden,p.funcion,p.rol,
       (SELECT empleado FROM responsables WHERE solicitante=s.id_empleado AND rol=p.rol),p.firma_requerida
       FROM pasos_ruta p WHERE p.ruta=ruta_elegida.id;
    IF (SELECT count(*) FROM pasos_documento WHERE documento=nuevo AND funcion='AUTORIZACION')<>1 THEN
       RAISE EXCEPTION 'La ruta debe identificar la autoridad competente'; END IF;
    IF tramo='PERMISO' THEN RETURN nuevo; END IF;
    IF ruta_elegida.perfil IN ('PERSONAL_ACADEMICO','PERSONAL_ADMINISTRATIVO') AND ruta_elegida.formulario<>(
       CASE WHEN ruta_elegida.perfil='PERSONAL_ACADEMICO' THEN
              CASE WHEN tramo='VACACIONES' THEN 'SOL-TH-004' ELSE 'SOL-TH-009' END
            ELSE CASE WHEN tramo='VACACIONES' THEN 'SOL-TH-005' ELSE 'SOL-TH-008' END END)
       THEN RAISE EXCEPTION 'El formulario no corresponde al tipo de saldo o área'; END IF;
    SELECT array_agg(rol ORDER BY orden) INTO roles FROM pasos_documento WHERE documento=nuevo;
    autoridad:=CASE ruta_elegida.perfil
       WHEN 'PERSONAL_ACADEMICO' THEN 'VICERRECTOR_ACADEMICO'
       WHEN 'PERSONAL_ADMINISTRATIVO' THEN 'JEFE_INMEDIATO'
       WHEN 'COORD_ACADEMICO' THEN 'VICERRECTOR_ACADEMICO'
       WHEN 'VINCULACION_PRACTICAS' THEN 'VICERRECTOR_IDI'
       ELSE 'VICERRECTOR_ADMIN_FINANCIERO' END;
    IF ruta_elegida.perfil='PERSONAL_ACADEMICO' AND roles IS DISTINCT FROM
          ARRAY['JEFE_INMEDIATO','VICERRECTOR_ACADEMICO','TH','VICERRECTOR_ADMIN_FINANCIERO']
       OR ruta_elegida.perfil='PERSONAL_ADMINISTRATIVO' AND roles IS DISTINCT FROM
          ARRAY['JEFE_INMEDIATO','TH','VICERRECTOR_ADMIN_FINANCIERO'] THEN
       RAISE EXCEPTION 'Orden incompatible con el formulario ordinario'; END IF;
    IF NOT EXISTS(SELECT FROM pasos_documento a JOIN pasos_documento j ON j.documento=a.documento
       WHERE a.documento=nuevo AND a.rol=autoridad AND a.funcion='AUTORIZACION' AND a.firma_requerida
         AND j.rol='JEFE_INMEDIATO' AND j.orden<=a.orden) THEN
       RAISE EXCEPTION 'Falta entrega previa o autorización correspondiente al perfil'; END IF;
    IF ruta_elegida.perfil IN ('PERSONAL_ACADEMICO','PERSONAL_ADMINISTRATIVO') AND EXISTS(
       SELECT FROM pasos_documento WHERE documento=nuevo AND NOT firma_requerida) THEN
       RAISE EXCEPTION 'Los pasos impresos requieren firma'; END IF;
    RETURN nuevo;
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

CREATE FUNCTION preparar_solicitud() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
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
CREATE TRIGGER preparar BEFORE INSERT ON solicitudes FOR EACH ROW EXECUTE FUNCTION preparar_solicitud();
CREATE FUNCTION repartir_solicitud() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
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
CREATE TRIGGER repartir AFTER INSERT ON solicitudes FOR EACH ROW EXECUTE FUNCTION repartir_solicitud();
CREATE FUNCTION exigir_formularios() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
BEGIN
    IF EXISTS(SELECT FROM documentos_solicitud d WHERE d.solicitud=NEW.id AND NOT EXISTS(SELECT FROM versiones WHERE documento=d.id))
       OR (NEW.tipo='PERMISO' AND NOT EXISTS(SELECT FROM permisos WHERE solicitud=NEW.id)) THEN
       RAISE EXCEPTION 'Adjunte el detalle del permiso y/o la primera versión de cada documento requerido'; END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER formularios AFTER INSERT ON solicitudes DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION exigir_formularios();

CREATE FUNCTION controlar_permiso() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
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
CREATE TRIGGER controlar BEFORE INSERT ON permisos FOR EACH ROW EXECUTE FUNCTION controlar_permiso();

-- Cada corrección es un nuevo cierre vinculado al anterior. El historial conserva los minutos originales.
CREATE TABLE cierres_permiso (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, permiso bigint NOT NULL, id_empleado bigint NOT NULL,
    anterior bigint UNIQUE, documento_presentado bigint REFERENCES archivos,
    estado_respaldo text NOT NULL CHECK(estado_respaldo IN ('ACEPTADO','RECHAZADO','SIN_RESPALDO')),
    recuperados integer NOT NULL DEFAULT 0 CHECK(recuperados>=0), imputables integer NOT NULL CHECK(imputables>=0),
    actor bigint NOT NULL REFERENCES core.empleados, motivo text NOT NULL CHECK(trim(motivo)<>''),
    fecha timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(id,permiso),
    FOREIGN KEY(permiso,id_empleado) REFERENCES permisos(solicitud,id_empleado),
    FOREIGN KEY(anterior,permiso) REFERENCES cierres_permiso(id,permiso),
    CHECK((estado_respaldo='SIN_RESPALDO')=(documento_presentado IS NULL))
);
CREATE UNIQUE INDEX primer_cierre ON cierres_permiso(permiso) WHERE anterior IS NULL;
CREATE TABLE conversiones (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, id_empleado bigint NOT NULL REFERENCES core.empleados,
    dias integer NOT NULL CHECK(dias>0), fecha timestamptz NOT NULL, UNIQUE(id,id_empleado)
);
ALTER TABLE reservas_por_periodo ADD FOREIGN KEY(conversion,id_empleado) REFERENCES conversiones(id,id_empleado);
CREATE TABLE minutos_convertidos (
    conversion bigint NOT NULL, permiso bigint NOT NULL, id_empleado bigint NOT NULL,
    minutos integer NOT NULL CHECK(minutos>0), PRIMARY KEY(conversion,permiso),
    FOREIGN KEY(conversion,id_empleado) REFERENCES conversiones(id,id_empleado),
    FOREIGN KEY(permiso,id_empleado) REFERENCES permisos(solicitud,id_empleado)
);
CREATE TABLE reversiones_horas (
    conversion bigint PRIMARY KEY REFERENCES conversiones, cierre_corrector bigint REFERENCES cierres_permiso,
    actor bigint NOT NULL REFERENCES core.empleados, motivo text NOT NULL CHECK(trim(motivo)<>''), fecha timestamptz NOT NULL
);
ALTER TABLE reintegros ADD FOREIGN KEY(reversion) REFERENCES reversiones_horas(conversion);
-- Reversión directa de una conversión mal imputada, o asociada a un cierre corregido.
-- La propia conversión identifica de forma única la reversión. Un reintento idéntico es inocuo.
CREATE FUNCTION revertir_conversion(lote bigint, responsable bigint, razon text, correccion bigint DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE titular bigint; anterior reversiones_horas%ROWTYPE; instante timestamptz;
BEGIN
    SELECT id_empleado INTO STRICT titular FROM conversiones WHERE id=lote;
    PERFORM bloquear(titular); PERFORM exigir_th(titular,responsable);
    SELECT * INTO anterior FROM reversiones_horas WHERE conversion=lote;
    IF FOUND THEN
       IF anterior.actor=responsable AND anterior.motivo=razon AND anterior.cierre_corrector IS NOT DISTINCT FROM correccion THEN
           RETURN; END IF;
       RAISE EXCEPTION 'La conversión ya tiene una reversión diferente';
    END IF;
    IF correccion IS NOT NULL AND NOT EXISTS(SELECT FROM cierres_permiso c JOIN minutos_convertidos m ON m.permiso=c.permiso
       WHERE c.id=correccion AND c.anterior IS NOT NULL AND c.actor=responsable AND m.conversion=lote) THEN
       RAISE EXCEPTION 'El cierre corrector no corresponde a esta conversión'; END IF;
    instante:=clock_timestamp();
    INSERT INTO reversiones_horas(conversion,cierre_corrector,actor,motivo,fecha)
        VALUES(lote,correccion,responsable,razon,instante);
    INSERT INTO reintegros(reserva,reversion,fecha) SELECT id,lote,instante FROM reservas_por_periodo WHERE conversion=lote;
END $$;
CREATE VIEW minutos_pendientes AS
 WITH vigentes AS (SELECT c.* FROM cierres_permiso c WHERE NOT EXISTS(SELECT FROM cierres_permiso n WHERE n.anterior=c.id)),
 usados AS (SELECT m.permiso,sum(m.minutos) minutos FROM minutos_convertidos m
    WHERE NOT EXISTS(SELECT FROM reversiones_horas r WHERE r.conversion=m.conversion) GROUP BY m.permiso)
 SELECT c.permiso,c.id_empleado,p.desde,c.imputables-coalesce(u.minutos,0) pendientes
 FROM vigentes c JOIN permisos p ON p.solicitud=c.permiso LEFT JOIN usados u ON u.permiso=c.permiso;

CREATE FUNCTION convertir_horas(titular bigint) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE instante timestamptz; dias_enteros int; por_asignar numeric; tomar numeric; lote bigint; f record; minutos_restantes int;
BEGIN
    PERFORM bloquear(titular); instante:=clock_timestamp();
    SELECT floor(coalesce(sum(pendientes),0)/480)::int INTO dias_enteros FROM minutos_pendientes WHERE id_empleado=titular;
    IF dias_enteros=0 THEN RETURN 0; END IF;
    PERFORM verificar_serie(titular,(instante AT TIME ZONE 'America/Guayaquil')::date);
    SELECT least(dias_enteros,floor(coalesce(sum(disponible),0))) INTO dias_enteros FROM fuentes(titular,instante) WHERE prioridad<4;
    IF dias_enteros=0 THEN RETURN 0; END IF;
    INSERT INTO conversiones(id_empleado,dias,fecha) VALUES(titular,dias_enteros,instante) RETURNING id INTO lote;
    por_asignar:=dias_enteros;
    FOR f IN SELECT * FROM fuentes(titular,instante) WHERE prioridad<4 AND disponible>0 ORDER BY prioridad,fecha_origen,saldo,credito LOOP
       tomar:=least(por_asignar,f.disponible);
       INSERT INTO reservas_por_periodo(conversion,id_empleado,saldo,credito,dias,fecha)
          VALUES(lote,titular,f.saldo,f.credito,tomar,instante);
       por_asignar:=por_asignar-tomar; EXIT WHEN por_asignar=0;
    END LOOP;
    minutos_restantes:=dias_enteros*480;
    FOR f IN SELECT * FROM minutos_pendientes WHERE id_empleado=titular AND pendientes>0 ORDER BY desde,permiso LOOP
       tomar:=least(minutos_restantes,f.pendientes);
       INSERT INTO minutos_convertidos VALUES(lote,f.permiso,titular,tomar);
       minutos_restantes:=minutos_restantes-tomar::int; EXIT WHEN minutos_restantes=0;
    END LOOP;
    IF minutos_restantes<>0 OR por_asignar<>0 THEN RAISE EXCEPTION 'Conversión incompleta'; END IF;
    RETURN dias_enteros;
END $$;
ALTER TABLE vacaciones_v3.cierres_permiso
    ADD COLUMN IF NOT EXISTS anulados_excepcionales integer NOT NULL DEFAULT 0 CHECK (anulados_excepcionales>=0),
    ADD COLUMN IF NOT EXISTS certificado_medico_aceptado boolean;
CREATE FUNCTION validar_cierre() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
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
CREATE TRIGGER validar BEFORE INSERT ON cierres_permiso FOR EACH ROW EXECUTE FUNCTION validar_cierre();
CREATE FUNCTION liquidar_cierre() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, vacaciones_v3, pg_temp AS $$
DECLARE lote record; exceso bigint;
BEGIN
    -- Revertir sólo los lotes necesarios para deshacer minutos que ya no son imputables.
    SELECT -pendientes INTO exceso FROM minutos_pendientes WHERE permiso=NEW.permiso;
    IF exceso>0 THEN
       FOR lote IN SELECT m.conversion,m.minutos FROM minutos_convertidos m WHERE m.permiso=NEW.permiso
          AND NOT EXISTS(SELECT FROM reversiones_horas r WHERE r.conversion=m.conversion) ORDER BY m.conversion DESC LOOP
          PERFORM revertir_conversion(lote.conversion,NEW.actor,NEW.motivo,NEW.id);
          exceso:=exceso-lote.minutos; EXIT WHEN exceso<=0;
       END LOOP;
    END IF;
    PERFORM convertir_horas(NEW.id_empleado);
    RETURN NEW;
END $$;
CREATE TRIGGER liquidar AFTER INSERT ON cierres_permiso FOR EACH ROW EXECUTE FUNCTION liquidar_cierre();
CREATE FUNCTION inmutable() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN RAISE EXCEPTION 'Registro histórico inmutable en %', TG_TABLE_NAME; END $$;
DO $$
DECLARE tabla text;
BEGIN
    FOREACH tabla IN ARRAY ARRAY['parametros','saldos','archivos','rutas','pasos_ruta','solicitudes','feriados_solicitud',
      'documentos_solicitud','pasos_documento','versiones','intervenciones','resoluciones','efectos_documento','archivo_expediente',
      'permisos','creditos_compensatorios','reservas_por_periodo','cancelaciones_parciales','reintegros','cierres_permiso',
      'conversiones','reversiones_horas','minutos_convertidos'] LOOP
       EXECUTE format('CREATE TRIGGER proteger BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION inmutable()',tabla);
    END LOOP;
END $$;
-- Uso institucional: cargar parámetros vigentes, saldos de apertura, rutas por unidad/cargo/formulario y responsables reales.
-- Insertar petición y primera versión de CADA documento en una transacción; en permisos incluir su detalle.
-- Enviar avisos a partir de estado_documentos/efectos_documento, usando el documento como clave de deduplicación.
-- El rol técnico verifica la identidad del actor, la firma y los bytes. El esquema no debe estar expuesto a la Data API.
-- Los triggers escriben las tablas derivadas con permisos del propietario; no conceder DML directo sobre ellas.
-- Al integrar el backend, conceder al rol institucional USAGE en el esquema y sólo INSERT por columnas de entrada
-- en solicitudes, versiones, intervenciones, permisos, cierres_permiso, cancelaciones_parciales, archivos y archivo_expediente.
-- Los encargados de TH administran créditos y los puntos de entrada de rectificación. Los catálogos tienen gestión separada.
-- Para un reintento directo: revertir_conversion(id_conversion,id_actor,motivo). Sus minutos vuelven al acumulador;
-- si la ausencia estaba justificada, registrar un cierre corrector para excluir sus minutos de futuras conversiones.
REVOKE ALL ON SCHEMA vacaciones_v3 FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA vacaciones_v3 FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA vacaciones_v3 FROM PUBLIC;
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
