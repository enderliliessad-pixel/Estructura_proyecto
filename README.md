# ITQConecta · Vacaciones, Permisos y Talento Humano

Backend desarrollado con FastAPI, SQLAlchemy y PostgreSQL para gestionar solicitudes de vacaciones, saldos por período, reservas, aprobaciones, permisos por horas, ajustes y apertura de datos históricos.

## Documentos · Borrador Word y presentación manual del PDF

El Word completado es un borrador descargable. El trabajador lo revisa, lo exporta manualmente a PDF y sube ese PDF para presentar el trámite. Se conserva el PDF en el historial y el Word queda en la copia descargada por el usuario. Esta adaptación utiliza python-docx y la biblioteca estándar de Python. La instalación de la base sigue hasta SQL 16 del Bloque 3 documental.

| Operación | Resultado |
| --- | --- |
| POST /api/v2/vacaciones/solicitudes/borrador | ZIP con uno o dos DOCX originales completados y presentacion.json con el desglose previsto. Solo consulta datos. |
| POST /api/v2/vacaciones/permisos/borrador | ZIP con TTHH.002 completado y presentacion.json. Solo consulta datos. |
| POST /api/v2/vacaciones/documentos/empleados/{id_empleado}/pdf | Carga multipart del campo archivo para el titular o su TH. Devuelve sha256 del PDF privado. |
| POST /api/v2/vacaciones/solicitudes | Presentación definitiva de vacaciones con documentos y sus huellas PDF. Crea la solicitud y reserva saldo. |
| POST /api/v2/vacaciones/permisos | Presentación definitiva del permiso con sha256_formulario. Crea el permiso y su primera versión. |

**Presentar un borrador de alta desde Windows**

Con la API ejecutándose en 127.0.0.1:8000 y el actor de prueba configurado en Uvicorn, abre otra terminal en esta carpeta y ejecuta `python presentar_borrador.py` con el entorno virtual activo. Selecciona el ZIP descargado y el PDF revisado de cada tramo. Comprueba empleado, fechas y archivos antes de confirmar. La herramienta carga los PDF, copia las huellas devueltas y presenta el trámite. Conserva el ZIP original. En caso de cambio de saldo (409), revisa el detalle y genera un nuevo borrador. Para corregir un documento cuya versión vigente esté observada, ejecuta `python presentar_borrador.py --corregir ID_DOCUMENTO` como titular o TH asignado. Selecciona el PDF corregido y confirma. El cliente obtiene el ID de versión, carga el PDF y registra la nueva versión con la huella devuelta. El comando sin argumentos sigue presentando altas.

**Editar una solicitud o un permiso pendiente**

Genera el ZIP desde el borrador de solicitudes o permisos indicando en `sustituye` el ID del trámite pendiente. Revisa cada Word y exporta su PDF. Desde la carpeta del proyecto ejecuta `python presentar_borrador.py --editar ID_TRAMITE` con el mismo ID. El ZIP de edición contiene los datos nuevos y omite el ID de destino. Por eso la ventana muestra el titular, el ID y las fechas originales para que los compruebes antes de confirmar. Selecciona el PDF correspondiente a cada tramo. El cliente carga los PDF, incorpora sus huellas y envía la sustitución por el PUT existente. Al terminar muestra el ID del nuevo trámite. Una observación durante la revisión se atiende con `--corregir ID_DOCUMENTO`.

**Adjuntar un justificativo a un permiso existente**

El permiso médico se presenta con el PDF del formulario TTHH.002. Más adelante, cuando se disponga del certificado, ejecutar `python presentar_borrador.py --justificativo ID_PERMISO`. Usar el ID del permiso devuelto por la API, seleccionar el certificado PDF y confirmar. El cliente consulta el titular, carga el PDF en su carpeta y vincula su huella al permiso. La respuesta confirma la recepción del respaldo. Su evaluación corresponde a TH.

**Prueba en Swagger**

1. Configurar el actor de ensayo, sus responsables, las rutas y los períodos de saldo como en las operaciones existentes. El directorio privado de PDF se configura en DIRECTORIO_PDF_VACACIONES.
2. Ejecutar POST /api/v2/vacaciones/solicitudes/borrador con el siguiente cuerpo, sustituyendo los datos por los del ensayo.

```json
{
  "id_empleado": 1,
  "fecha_inicio": "2027-03-01",
  "fecha_fin": "2027-03-02",
  "motivo": "Vacaciones",
  "permite_anticipo": true,
  "formulario": {
    "nombres_completos": "Ana Prueba",
    "cedula": "0100000001",
    "fecha_reincorporacion": "2027-03-03",
    "informe_entregado": true,
    "reemplazo": "Luis Prueba"
  }
}
```

3. Descargar y extraer el ZIP. Revisar los DOCX y exportar cada uno a PDF utilizando la herramienta de edición de documentos disponible para el trabajador. Para una solicitud mixta se exporta cada tramo por separado.
4. Subir cada PDF usando POST /api/v2/vacaciones/documentos/empleados/1/pdf. En presentacion.json, reemplazar los 64 ceros del campo sha256 de cada tramo por la huella devuelta al subir su PDF.
5. Copiar el contenido completo de presentacion.json al cuerpo de POST /api/v2/vacaciones/solicitudes. La respuesta 201 confirma la reserva y entrega los IDs de documento y versión. Si el desglose ha cambiado desde que se preparó el Word, la API devuelve 409 con los tramos recalculados y revierte el alta. Preparar entonces el borrador actualizado y sus PDF.
   Cada tramo de vacaciones incluye `fuentes_previstas` en el orden de consumo. Copia esa lista tal como la devuelve el borrador. Identifica cada período o crédito, los días que aporta y las cifras de utilización y disponibilidad utilizadas para completar el Word. La previsión existente también devuelve la lista por tramo.
   Tanto el POST como el PUT comparan esos datos con la reserva calculada por PostgreSQL dentro de la transacción. Si cambia una fuente o una cantidad, recibirás 409. Vuelve a descargar el Word, revísalo, exporta el PDF y usa el nuevo JSON. En una edición rechazada sigue vigente el trámite anterior. Para presentar un borrador de vacaciones generado con una versión anterior, vuelve a prepararlo. Un JSON que omite las fuentes recibe 422.

6. Descargar el PDF desde GET /api/v2/vacaciones/documentos/{id_documento}/versiones/{id_version}/pdf para comprobar el archivo registrado.

El POST de borrador de permiso recibe el mismo horario, motivo, modalidad y variante del alta, junto al campo formulario con nombres_completos y cedula. Puede incluir observacion, calamidad_domestica y recuperacion según el formulario. Su ZIP contiene presentacion.json con sha256_formulario que debe reemplazarse por la huella del PDF subido.

Los borradores no crean solicitudes, archivos en la base, reservas, versiones ni correos. La carga privada tampoco inicia una revisión. Los destinatarios reciben el PDF cuando la presentación definitiva registra la primera versión, mediante el mecanismo del Bloque 3.

**Edición pendiente.** Para preparar el borrador de una edición, enviar sustituye con el ID del trámite vigente a la operación de borrador correspondiente. Se verifica que siga pendiente y sin intervenciones. La previsión de vacaciones considera disponible la reserva de ese trámite para calcular su sustitución, sin modificarla. El ZIP contiene el cuerpo para el PUT existente. Al editar un permiso, indica la modalidad registrada. Puedes omitir la variante para reutilizar la original. Si envías una modalidad o variante distinta, recibirás 409 antes de que se genere el Word. Después de exportar y subir los nuevos PDF, usar PUT /solicitudes/{id_solicitud} o PUT /permisos/{permiso}. La liberación de la reserva anterior y el nuevo registro se confirman juntos.

**Correcciones observadas.** Se conserva el flujo de carga y nueva versión del Bloque 2 para el PDF corregido. La regeneración automática de un Word a partir de una solicitud presentada requiere los campos originales que el esquema actual no almacena. Para preparar un nuevo borrador se declaran nuevamente esos datos. La definición de la firma del solicitante continúa pendiente de TH.

La fecha del borrador es la fecha de preparación en Quito. La fecha efectiva de presentación se registra al aceptar el PDF. Las verificaciones definitivas de plazo, jornada, cruces, configuración de responsables y saldo se realizan en el alta o edición correspondiente. La comprobación automática del PDF verifica cabecera, huella y desglose declarado. La revisión del contenido y su firma siguen el circuito documental.


## Bloque documental 3 · Envío de documentos con Gmail personal

El trabajador y los responsables del trámite conservan sus identidades y permisos. En este ensayo se usan dos buzones de destino: uno representa al titular y el otro a los responsables. Cada aviso guarda el ID de la persona que corresponde según la ruta del documento. Los buzones personales se configuran exclusivamente en el entorno de ensayo.

| Evento | Destino de prueba | PDF adjunto |
| --- | --- | --- |
| Alta o corrección de versión | Responsable del primer paso | PDF base de esa versión |
| Conformidad que deja otro paso pendiente | Responsable del siguiente paso | PDF de salida de la intervención |
| Observación | Titular | PDF observado |
| Resolución con efecto definitivo | Titular | Último PDF del tramo aprobado, rechazado o dejado sin efecto por el tramo normal |

Una solicitud mixta conserva sus dos documentos. Se comprueba el SHA-256 del adjunto y se omiten las solicitudes de revisión o corrección que ya fueron atendidas o sustituidas. Las operaciones de retiro y edición mantienen su flujo propio.

**Instalación de ensayo en Windows**

1. Preparar PostgreSQL como se indica en el Bloque 2 y ejecutar después `sql/16_v3_correos_documentales.sql` en la base de prueba. La migración registra los avisos futuros en la misma transacción que el evento documental. Redis y Gmail pueden estar desconectados sin perder el aviso. No se importan trámites anteriores. Los avisos se acumulan desde la instalación, incluso con el worker apagado. Usar datos ficticios mientras las direcciones sean las de ensayo.
2. Ejecutar `python -m pip install -r requirements.txt`. Tener Redis accesible desde el worker y beat, por ejemplo en WSL en `127.0.0.1:6379`. En el `.env` local copiar los cuatro valores de `.env.correo-prueba` (incluido en el ZIP y excluido de Git) y configurar `REDIS_URL`, `DIRECTORIO_PDF_VACACIONES` y `GMAIL_TOKEN`. Esta última es una ruta a un archivo privado fuera del repositorio, en una carpeta existente accesible al worker.
3. En Google Cloud habilitar Gmail API, configurar el consentimiento OAuth y, en modo de pruebas externo, agregar la cuenta remitente como usuario de prueba. Crear un cliente OAuth de tipo escritorio y descargar el JSON fuera del proyecto. Desde la raíz ejecutar `python -m app.modules.vacaciones.correos.gmail "E:/ITQ/credenciales/cliente-google.json"`. Seleccionar en el navegador la cuenta indicada en `CORREO_REMITENTE`. Se solicita el alcance `gmail.send`. Las cuentas destinatarias solo necesitan recibir los correos. Si Google revoca o vence el acceso, repetir esta autorización local.
4. El usuario técnico del worker necesita leer las tablas documentales consultadas y ejecutar `SELECT, UPDATE` en `vacaciones_v3.correos_documentales`. Por ejemplo, con el nombre real del rol: `GRANT SELECT, UPDATE ON vacaciones_v3.correos_documentales TO rol_backend;`. Los triggers escriben con los permisos de su propietario. El worker necesita acceso de lectura al mismo directorio privado de PDF que utiliza la API.
5. Poner `CORREO_PRUEBAS_ACTIVO=true`. Con Uvicorn en ejecución, abrir otras dos terminales en el proyecto, activar el entorno virtual y arrancar un worker y una sola instancia de beat.

```powershell
python -m celery -A app.modules.vacaciones.correos.tareas:app worker --pool=solo -l INFO
```

```powershell
python -m celery -A app.modules.vacaciones.correos.tareas:app beat -l INFO
```

**Comprobar la entrega.** Crear una solicitud ficticia en Swagger. Abrir el mensaje en el buzón del responsable y comparar el PDF recibido con la descarga de esa versión. Registrar una observación y revisar el buzón del titular. La columna `id_gmail` acredita la aceptación por la API de Gmail. La llegada a la bandeja se comprueba en el buzón destinatario.

```sql
SELECT id, documento, version, orden, evento, destinatario, archivo, intentos,
       disponible_en, aceptado_en, id_gmail, omitido, ultimo_error
FROM vacaciones_v3.correos_documentales ORDER BY id DESC;
```

Beat programa el procesamiento cada 15 segundos. Los fallos de lectura, integridad o envío se registran y se reintentan con espera creciente. Si Gmail acepta un correo y el proceso pierde la respuesta antes de guardar el ID, el reintento puede producir un duplicado. Una integración institucional posterior deberá sustituir la selección de buzones de ensayo por la dirección del empleado identificado en cada aviso y adaptar el transporte si el instituto usa otra API.

## Bloque documental 2 · Transferencia privada de PDF

Las dos operaciones comparten la ruta `/api/v2/vacaciones/documentos/{id_documento}/versiones/{id_version}/pdf`. Los IDs se obtienen del detalle del documento. Instalar las dependencias del paquete para habilitar la carga de archivos desde Swagger.

| Método | Uso |
| --- | --- |
| GET | Descarga el último PDF registrado de esa versión (el inicial si aún no tiene intervenciones). El parámetro opcional `id_archivo` selecciona el PDF base o la salida de una intervención de esa misma versión. |
| POST | Recibe el campo multipart `archivo`, guarda el PDF en el directorio privado del titular y devuelve `id_documento`, `id_version` y `sha256`. |

El titular, el TH asignado y los responsables de la ruta del documento pueden descargarlo con los permisos de consulta existentes. La descarga comprueba la huella antes de devolver los bytes. El nombre enviado por el usuario no determina la ubicación del archivo.

La carga prepara el archivo para una acción del flujo vigente. Ante una observación, el titular o su TH sube la corrección y usa la huella en el POST de versiones existente junto a `id_version_observada`. En un paso pendiente, el responsable de ese paso puede cargar el PDF resultante y usar su huella como `sha256_salida` al registrar la intervención. Esta última operación conserva su verificación de firma. La carga comprueba la cabecera PDF y calcula la huella. Un archivo preparado que todavía no fue vinculado permanece privado y no aparece entre las descargas de la versión. Los respaldos médicos conservan su operación específica.

## Bloque 3 · Provisión y apertura de saldos

El TH asignado al trabajador realiza estas operaciones usando su identidad de sesión. La primera establece o completa los períodos desde el ingreso hasta la fecha actual en Quito. La segunda incorpora la situación certificada al comenzar el control. Ambas responden 200 con los IDs creados y conservados. Un reintento completo conserva los registros y sus respaldos.

| Ruta | Uso |
|---|---|
| POST /api/v2/vacaciones/saldos/{id_empleado}/periodos | Sin cuerpo. Para un trabajador nuevo sin saldo previo, llamar al iniciar su control y al cumplirse cada aniversario. También completa una serie ya iniciada. |
| POST /api/v2/vacaciones/historicos/{id_empleado}/apertura | Para trabajadores con saldo previo, llamar antes de la provisión ordinaria. TH presenta el corte, la huella SHA-256 de la certificación PDF y los importes históricos por período. |

La provisión es explícita. El módulo permite que TH la repita y que la integración la invoque al cumplir el aniversario. Un GET de saldo o previsión sigue siendo de solo lectura. Para un trabajador con un aniversario cumplido y sin períodos registrados, el POST ordinario devuelve 409 e indica que hace falta la apertura. Si existe consumo previo durante el primer año, TH debe usar también la apertura antes de generar la serie.

En la apertura, cada inicio corresponde a un aniversario calculado desde la fecha de ingreso original. Se declaran todos los períodos que hayan empezado hasta el corte, incluido el período en curso. Para cada uno se indican los días asignados y los utilizados al corte (incluidos los anticipos ya imputados). La cifra asignada al período en curso representa su asignación anual; el cupo anticipable conserva el cálculo proporcional. Los días disponibles históricos por sí solos no identifican los períodos de origen. Si TH solo dispone de un total global, debe certificar la distribución antes de registrarla. Para un período agotado se certifica el importe utilizado completo.

Ejemplo de cuerpo para ingreso el 15/09/2024 y corte el 30/09/2025 (reemplazar la huella por la del PDF real):

```json
{
  "fecha_corte": "2025-09-30",
  "sha256_respaldo": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "periodos": [
    {"inicio":"2024-09-15","dias_asignados":15,"utilizados_apertura":4.5},
    {"inicio":"2025-09-15","dias_asignados":15,"utilizados_apertura":0}
  ]
}
```

El saldo acreditado del ejemplo al corte es 10,5 días. El respaldo se prepara en el directorio privado con la clave `vacaciones/{id_empleado}/{sha256}.pdf`. TH verifica su contenido institucional; el backend comprueba la identidad de sesión, los bytes y la huella, y enlaza el mismo archivo a los períodos certificados. La identificación del certificante debe constar en el PDF. El esquema vigente guarda el corte y el archivo en cada período; no tiene una columna de actor de apertura. La operación no verifica firmas acreditadas.

La apertura también provisiona los períodos posteriores al corte hasta hoy según los parámetros vigentes. Para una puesta en marcha, elegir un corte que incluya el consumo histórico conciliado. Cualquier ausencia posterior pendiente de registro sigue su propio trámite. Un corte anterior a la apertura no permite reconstruir un saldo histórico. Una certificación diferente sobre un período ya registrado devuelve 409 y revierte toda la operación. Se conserva el procedimiento pendiente con TH para rectificaciones.

La instalación que ya tiene el SQL 14 utiliza las tablas y funciones existentes. Debe existir un parámetro con vigencia aplicable al inicio de cada período, incluso para la apertura, por la validación vigente de PostgreSQL. El rol de conexión requiere las lecturas existentes de Core, responsables, archivos y saldos, EXECUTE sobre vacaciones_v3.verificar_serie(bigint,date), INSERT sobre las columnas id_empleado, inicio, acreditacion, dias_asignados, utilizados_apertura, corte_apertura y respaldo_apertura de vacaciones_v3.saldos, y el permiso de registro de archivos usado en el alta documental.


## Bloque 2 · Calendario, cálculo de días y previsión

En una instalación del Bloque 1 ejecuta completo `sql/14_v3_calendario_prevision.sql` con el propietario de las funciones. Para una instalación nueva usa el consolidado actualizado. La migración comparte entre el alta y la consulta las funciones de cómputo de días y de división entre documentos. El alta conserva el bloqueo del calendario y la copia de los feriados de la solicitud. Editar el calendario afecta los futuros cálculos y conserva las copias documentales anteriores.

| Método y ruta relativa a /api/v2/vacaciones | Uso |
|---|---|
| GET /feriados | Calendario ordenado por fecha, incluidas fechas de carácter no obligatorio |
| GET /feriados/{fecha} | Detalle por fecha ISO |
| POST /feriados | Alta por TH. El cuerpo requiere fecha, descripcion y obligatorio |
| PUT /feriados/{fecha} | Edición completa por TH. La URL identifica la fecha actual y el cuerpo contiene la fecha resultante. Una fecha duplicada devuelve 409 |
| GET /calculos/dias | fecha_inicio y fecha_fin inclusivas. Devuelve días calendario, días computables y fechas excluidas |
| GET /saldos/{id_empleado}/prevision | Cobertura al instante de consulta para las fechas solicitadas. Requiere al titular o a su TH asignado |

El calendario es institucional. Puede mantenerlo un actor registrado como empleado responsable con rol TH en `vacaciones_v3.responsables`. Las lecturas de calendario y cálculo requieren identidad. La fecha es la clave. Una fecha con `obligatorio=false` sigue en el calendario y cuenta en el goce. El esquema carece de un estado administrativo de activación.

La previsión admite `fecha_inicio`, `fecha_fin`, `permite_anticipo` (por defecto false) y el ajuste opcional `cupo_redondeado_th` para el TH asignado. El máximo por solicitud es 15 días computables. El resultado informa la cobertura normal, el anticipo cubierto y los días faltantes. Cuando falta cobertura, `tramos` es una lista vacía para evitar preparar formularios incompletos. La previsión informa cobertura contable. Al registrar la solicitud se verifican de nuevo saldo, fechas, cruces, preaviso y documentos.

El rol técnico necesita SELECT en el calendario y responsables, las lecturas y ejecución que usa el resumen de saldos, EXECUTE en las funciones calendario_goce(date,date), tramos_goce(date,date,date[],numeric) y fuentes(bigint,timestamptz,numeric), y para mantenimiento INSERT y UPDATE sobre fecha, descripcion y obligatorio en vacaciones_v3.feriados. Las designaciones de TH se verifican con el actor de la petición.


## Consultas por trabajador sobre vacaciones_v3

Prefijo común `/api/v2/vacaciones`. Los listados y el historial aceptan `limite` (25 por defecto, máximo 100) y `desplazamiento` (0 por defecto).

| Método y ruta | Acceso | Contenido |
|---|---|---|
| GET /solicitudes/empleados/{id_empleado} | Titular o TH asignado | Vacaciones, incluidas las pendientes, con su cabecera y documentos |
| GET /solicitudes/{id_solicitud}/resultado | Titular o TH asignado | Motivo, fecha de presentación, rango, justificación del preaviso, opción de anticipo, solicitud sustituida, tramos y fuentes |
| GET /permisos/empleados/{id_empleado} | Titular o TH asignado | Permisos del trabajador con documento y estado |
| GET /permisos/empleados/{id_empleado}/resumen | Titular o TH asignado | Minutos imputables vigentes, pendientes, convertidos vigentes y reintegrados históricos |
| GET /ajustes/empleados/{id_empleado} | TH asignado | Versiones corregidas, cierres correctores, cancelaciones por fecha y reintegros por reserva |

Los minutos imputables vigentes son la suma de pendientes y convertidos vigentes. Los minutos reintegrados son un acumulado histórico y pueden haber vuelto a convertirse. En el historial, un reintegro identifica su reserva en `id_movimiento`, los documentos involucrados y el período o crédito de origen. Los eventos documentales sin descuento de días llevan las referencias de fuente en nulo.

En instalaciones con permisos por columna, el rol del backend necesita SELECT sobre las columnas consultadas en solicitudes, estado_documentos, documentos_solicitud, responsables, permisos, versiones, cierres_permiso, minutos_pendientes, minutos_convertidos, cancelaciones_parciales, reservas_por_periodo, reintegros y reversiones_horas de vacaciones_v3. La entrega no requiere cambios de estructura.

## Reglas para el formulario de vacaciones

El formulario puede consultar `GET /api/v2/vacaciones/reglas` al abrir una solicitud normal, anticipada o mixta. La respuesta HTTP 200 contiene dos listas de texto comunes a los trabajadores.

| Campo | Uso en el formulario |
|---|---|
| `reglas_al_solicitar` | Mostrar las tres indicaciones de TH sobre anticipo, permisos por horas y fechas de ausencia. |
| `condiciones` | Mostrar el detalle del preaviso, cálculo proporcional, antigüedad, límite por solicitud, documentos, respaldos y créditos. |

La consulta funciona sin parámetros y puede repetirse.

## Actualización 13 · Saldo y cierre documental en v2

Para actualizar una base que ya tiene el bloque 12, ejecuta completo `sql/13_v3_integridad_documental.sql` en DBeaver como propietario de las funciones. El script reemplaza tres funciones en una transacción y se puede repetir. Para instalaciones nuevas, el consolidado ya incluye el bloque. Copia el backend actualizado, conserva tu configuración local y reinicia Uvicorn. El rol del backend necesita la lectura de `vacaciones_v3.responsables` y `vacaciones_v3.efectos_documento` del flujo documental existente.

- El titular y el responsable de TH asignado pueden consultar el resumen de saldo, incluido el corte histórico. Sin identidad se devuelve 401. Un tercero recibe 403.
- El acuse final exige resolución APROBADA y efecto APLICADO. Un anticipo aprobado en espera del normal o liberado tras su rechazo devuelve 409. Repetir el archivo con el mismo PDF, referencia y responsable devuelve el mismo acuse. PostgreSQL también cierra versiones e intervenciones en tramos liberados por dependencia.
- Antes del primer aniversario se puede solicitar anticipo proporcional con cupo y aprobación. Para los permisos por horas rige la jornada local de Quito de lunes a viernes, de 08:00 a 16:00 del mismo día. Cada 480 minutos imputables equivalen a un día.
- `fecha_fin` es el último día de ausencia. Para regresar el lunes tras salir el viernes, envía viernes–domingo (tres días si no hay feriados obligatorios). Para regresar el miércoles tras salir el lunes, con martes feriado obligatorio, envía lunes–martes (un día). Navidad usa el calendario de feriados y los rangos de vacaciones de la planificación institucional.

La migración valida las nuevas escrituras. Si se usó el archivo antes de este bloque, esta consulta de solo lectura identifica acuses previos que TH debe revisar:

```sql
SELECT a.documento, a.referencia_fisica, e.decision_documental, e.efecto
FROM vacaciones_v3.archivo_expediente a
JOIN vacaciones_v3.estado_documentos e ON e.id = a.documento
WHERE e.decision_documental IS DISTINCT FROM 'APROBADA' OR e.efecto <> 'APLICADO';
```

## Actualización 12 de vacaciones_v3

En una base con la migración 11 aplicada, detén Uvicorn y ejecuta **todo** `sql/12_v3_validaciones_permisos_cruces.sql` en DBeaver como propietario de los objetos de v3. En una base nueva usa el consolidado actualizado después de instalar las dependencias de Core. La migración se puede repetir. No requiere cargar datos.

Los dos CHECK de `permisos` se validan también contra filas previas. Si una incumple, PostgreSQL revierte la migración. Para localizar los registros afectados y revisarlos con TH:

```sql
SELECT solicitud, id_empleado, desde, hasta
FROM vacaciones_v3.permisos
WHERE desde::date <> hasta::date OR extract(isodow FROM desde) > 5
   OR desde::time < time '08:00' OR hasta::time > time '16:00';
```

Los cruces entre trámites se comprueban en las altas nuevas. Un tramo ocupa su rango inclusivo, aunque un feriado dentro del rango no descuente saldo. Una cancelación libera la fecha de ese documento. Si dos tramos comparten una fecha fraccionada, ambos deben haberla liberado. El cierre contable de minutos tampoco libera la fecha de un permiso aprobado.

Para un rol técnico con privilegios restringidos, sustituye `rol_backend` por el rol de conexión real. El control previo usa la identidad y las lecturas de ese rol:

```sql
GRANT EXECUTE ON FUNCTION vacaciones_v3.validar_cruce_ausencias(bigint,vacaciones_v3.clase,date,date) TO rol_backend;
GRANT SELECT (id, solicitud, id_empleado, tipo, inicio, fin, efecto) ON vacaciones_v3.estado_documentos TO rol_backend;
GRANT SELECT (solicitud, id_empleado, desde) ON vacaciones_v3.permisos TO rol_backend;
GRANT SELECT (documento, fecha_goce) ON vacaciones_v3.cancelaciones_parciales TO rol_backend;
```

Copia los archivos de `app` y las pruebas actualizadas, conserva el `.env` local y reinicia Uvicorn. Las rutas y los cuerpos de entrada y salida siguen siendo los mismos. En `POST /api/v2/vacaciones/permisos` y `POST /api/v2/vacaciones/solicitudes`, un cruce devuelve HTTP 422 con la fecha en conflicto. El horario para permisos es local de Quito. Se admite terminar a las 16:00.

## Actualización 11 de vacaciones_v3

Para actualizar desde el bloque de archivo y permisos:

1. Detén Uvicorn y copia los archivos del proyecto conservando tu `.env`, tu entorno virtual y el directorio privado de PDF.
2. Si ya instalaste el bloque 10, ejecuta el script completo `sql/11_v3_preaviso_y_anulacion_minutos.sql` en DBeaver en la conexión que contiene `vacaciones_v3`. Si tu instalación es anterior al bloque 10, ejecuta primero `sql/10_v3_respaldos_permiso.sql`. Para instalaciones nuevas el consolidado ya incluye ambos cambios.
3. Si el rol privado del backend tiene permisos por columna, agrega los siguientes al conjunto documentado del bloque 10. Sustituye `rol_backend` por el usuario o rol técnico configurado.

```sql
GRANT SELECT (id, justificacion_plazo) ON vacaciones_v3.solicitudes TO rol_backend;
GRANT SELECT (anulados_excepcionales, certificado_medico_aceptado),
      INSERT (anulados_excepcionales, certificado_medico_aceptado)
ON vacaciones_v3.cierres_permiso TO rol_backend;
```

4. Desde la raíz del proyecto ejecuta en PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

En `/docs` busca `POST /api/v2/vacaciones/permisos/{permiso}/anulaciones-minutos`. La acción usa el ID del último cierre y la identidad de TH del servidor. Por ejemplo, para anular 120 minutos de un cierre de prueba ya existente:

```json
{"id_cierre_anterior": 8, "minutos": 120, "motivo": "TH verificó que estos minutos se imputaron por duplicado"}
```

La actualización agrega dos columnas a los cierres y reemplaza dos funciones de v3 dentro de una transacción. El histórico se conserva. La regla de preaviso incluye el día de envío y el día de inicio cuando son laborales. El cierre de permisos exige tres jornadas laborales completas posteriores a la ausencia. Una anulación crea un cierre nuevo, conserva el motivo y responsable, y devuelve a la fuente los descuentos afectados. Si corresponde, se liquidan nuevamente los minutos legítimos de otros permisos.

## Paso 5 · Consulta de saldo consolidado

`GET /api/v2/vacaciones/saldos/{id_empleado}/resumen` lee `vacaciones_v3`. Acepta `fecha_consulta=AAAA-MM-DD` para consultar un cierre histórico. Por defecto usa el instante actual en Quito. El total disponible incluye los compensatorios libres. El anticipo se informa aparte, con los decimales devueltos por PostgreSQL.

La conexión del backend debe apuntar a la base que ya contiene Core y el esquema creado con `sql/ITQ_vacaciones_consolidado.sql`. El rol de conexión necesita lectura y ejecución sobre las dependencias del resumen. La prueba de privilegios en `tests/test_postgresql_vacaciones_v3.py` muestra las concesiones por objeto. Si un empleado de Core carece de los períodos o la apertura necesarios para el corte, la API devuelve 409.

Para probar la ruta consolidada, carga los datos de ensayo en `vacaciones_v3`. La suite de PostgreSQL crea y elimina su propia base temporal.

Desde la raíz del proyecto, con las dependencias de `requirements-dev.txt` y la variable `VACACIONES_TEST_DATABASE_URL` del entorno de ensayo:

```powershell
python -m pytest tests/test_postgresql_vacaciones_v3.py -v
```

## Paso 5 · Crear una solicitud con sus formularios iniciales

`POST /api/v2/vacaciones/solicitudes` registra vacaciones. Las fechas y el motivo pertenecen a la petición. Cada entrada de `documentos` describe el PDF preparado para un tramo y contiene su SHA-256 hexadecimal. Las claves posibles son `VACACIONES` y `ANTICIPADAS`. Un tramo normal puede consumir varios períodos y créditos compensatorios con un solo formulario normal.

Ejemplo de cuerpo para un empleado con 10 días normales y anticipo suficiente. Las huellas son ilustrativas. Las fechas presuponen que el calendario aplicable no contiene feriados obligatorios dentro del rango.

```json
{
  "id_empleado": 1,
  "fecha_inicio": "2027-03-01",
  "fecha_fin": "2027-03-15",
  "motivo": "Vacaciones",
  "permite_anticipo": true,
  "documentos": {
    "VACACIONES": {
      "inicio": "2027-03-01", "fin": "2027-03-10", "dias": 10,
      "fuentes_previstas": [{"id_saldo": 1, "dias": "10", "utilizados": "5", "disponibles": "0"}],
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    "ANTICIPADAS": {
      "inicio": "2027-03-11", "fin": "2027-03-15", "dias": 5,
      "fuentes_previstas": [{"id_saldo": 2, "dias": "5", "utilizados": "0", "disponibles": "2.5"}],
      "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    }
  }
}
```

Si una fecha se comparte entre los tramos, el formulario indica `fraccion_inicio` y `fraccion_fin` (por defecto 0 y 1). El servicio compara el desglose declarado con los tramos que PostgreSQL acaba de reservar. Si los tipos, fechas, días o fracciones difieren, devuelve 409 con el desglose calculado y revierte la transacción. La comprobación se hace sobre los metadatos del formulario. La lectura del binario verifica su cabecera y su huella. La revisión del contenido corresponde al circuito documental.

**Almacenamiento.** El backend lee cada PDF ya preparado bajo la clave inmutable `vacaciones/<id_empleado>/<sha256>.pdf`. Calcula SHA-256 sobre sus bytes y registra la clave, la huella y la versión inicial en la misma transacción que las reservas. La respuesta 201 entrega los identificadores de solicitud, documentos, archivos y versiones, más la cantidad reservada por fuente. Un error revierte los registros de PostgreSQL. El PDF preparado sigue en el almacén para poder reintentar.

Para desarrollo hay un lector opcional de directorio privado, de solo lectura. `DIRECTORIO_PDF_VACACIONES` indica la carpeta raíz. Al preparar los archivos en ella se conserva la estructura de claves y los objetos se mantienen inmutables. En Windows se puede obtener la huella con `(Get-FileHash .\formulario.pdf -Algorithm SHA256).Hash.ToLowerInvariant()`. El adaptador institucional posterior implementará `LectorPDF.abrir(clave)` y se inyectará mediante `obtener_lector_pdf`. Esta ruta no recibe rutas de disco ni sube archivos.

**Actor.** En integración, Core aportará `request.state.id_empleado_autenticado`. Para un ensayo directo por la interfaz de loopback se puede fijar `ACTOR_VACACIONES_LOCAL` en el entorno y abrir el servidor en `127.0.0.1`. Mantener esa variable desactivada en despliegues compartidos o detrás de un proxy. Registrar para otra persona o presentar `cupo_redondeado_th` exige ser el TH designado para el titular. El backend registra el actor real de la versión y PostgreSQL valida el intervalo permitido del redondeo.

La configuración de ambos adaptadores es opcional para iniciar la API y abrir `/docs`. Las pruebas de este bloque están en `tests/test_postgresql_vacaciones_v3.py` y usan archivos y datos temporales. El DDL consolidado ya instalado es suficiente.

## Paso 5 · Intervenir sobre una versión

| Método y ruta bajo `/api/v2/vacaciones` | Resultado |
| --- | --- |
| `GET /documentos/{id_documento}` | Tramo con fechas, días, pasos, versiones e intervenciones. Incluye los archivos y huellas de entrada y salida, identidad, medio, fecha, observación, constancia, decisión documental y efecto en el saldo. |
| `POST /documentos/{id_documento}/versiones/{id_version}/intervenciones` | Registra el paso del actor autenticado y devuelve el documento actualizado. |
| `POST /documentos/{id_documento}/versiones` | Recibe `id_version_observada` y `sha256` del PDF corregido preparado en el almacén privado. El titular o su TH pueden registrar la corrección. La nueva versión empieza en el primer paso. |

El titular, los actores asignados al documento y su responsable de TH pueden leer el historial. Para intervenir se usa el actor de Core y el orden indicado por `siguiente_paso`. Para el primer paso, `sha256_entrada` es la huella base de la versión. En los demás pasos es la huella de salida de la intervención anterior.

Para observar el formulario, envía por ejemplo `{"orden":1,"decision":"OBSERVADA","medio":"CHECK","sha256_entrada":"<huella real>","observacion":"Corregir el rango indicado en el formulario."}`. Una observación conserva la reserva. Un rechazo requiere motivo y activa la resolución del DDL. La conformidad que exige firma requiere el medio correspondiente y la huella de salida. El jefe marca además `entrega_verificada: true` al dar conformidad a las vacaciones.

**Bloque documental 4 · Firma del responsable del paso vigente**

1. Desde la versión vigente, descarga el PDF de entrada. Para firma electrónica, el responsable lo firma localmente con su herramienta y conserva su .p12 y su contraseña. Para firma manuscrita, firma el papel y lo escanea a PDF.
2. Carga el resultado con el POST existente de PDF de esa versión. Registra la decisión con el POST de intervenciones, indicando el orden, la huella del PDF vigente, la huella devuelta por la carga y el medio elegido. Si el jefe inmediato da conformidad a vacaciones, también confirma la entrega según la regla existente.
3. Con `ELECTRONICA`, el verificador local exige una nueva firma PDF en una revisión incremental que conserve los bytes anteriores, la integridad y las restricciones de firmas previas. Comprueba la firma y la cadena de certificados con pyHanko. Las exportaciones que reescriben el PDF y las revisiones adicionales posteriores a la firma quedan fuera de este perfil. La constancia incluye la huella del certificado. En esta fase la identidad del certificado queda sin cotejar con Core. El actor de la sesión sigue teniendo que ser el responsable asignado.
4. Con `AUTOGRAFA_ESCANEADA`, el responsable revisa el contenido y registra su decisión. La constancia indica recepción del PDF escaneado. La apreciación de la firma manuscrita pertenece al circuito documental. Si se imprime un PDF con firmas electrónicas previas, estas siguen siendo verificables en el archivo digital anterior, que se conserva en el historial.
5. En el entorno virtual instala las dependencias de `requirements.txt`. Para firma electrónica, indica en el .env la ruta a un archivo PEM con los certificados públicos raíz aceptados, por ejemplo `FIRMAS_CA_PEM=E:/ITQ/confianza/raices.pem`. Si el emisor publica listas de revocación, configura también `FIRMAS_CRL_PEM` con las CRL vigentes en formato PEM. El verificador opera localmente, aplica la política de revocación hard-fail de pyHanko y requiere una cadena que pueda construir con la evidencia disponible. La confianza se configura con fuentes institucionales. Reinicia la API al instalar las dependencias.
6. Una evidencia inválida devuelve 422 y el paso sigue pendiente. Un almacén o configuración de confianza indisponible devuelve 503. El proveedor institucional puede conectarse posteriormente mediante `crear_app(verificador_firmas=...)`.


**Preparar los PDFs en Windows para la prueba final.** En el `.env` de la raíz del proyecto se pueden agregar estas opciones para un ensayo local:

```dotenv
DIRECTORIO_PDF_VACACIONES=E:/ITQ/PDF_privados
ACTOR_VACACIONES_LOCAL=1
```

Guarda la carpeta fuera del sitio web y del repositorio. Da al proceso del backend permiso de lectura y limita la escritura al encargado de preparar archivos. Reinicia Uvicorn después de cambiar el entorno. Usa la identidad local solo en un servidor de ensayo escuchando en `127.0.0.1`.

Con un formulario real en el directorio desde el que ejecutes PowerShell, prepara la copia correspondiente al empleado 1:

```powershell
$origen = '.\formulario.pdf'
$huella = (Get-FileHash -LiteralPath $origen -Algorithm SHA256).Hash.ToLowerInvariant()
$carpeta = 'E:\ITQ\PDF_privados\vacaciones\1'
New-Item -Path $carpeta -ItemType Directory -Force | Out-Null
$destino = Join-Path $carpeta "$huella.pdf"
if (!(Test-Path -LiteralPath $destino)) { Copy-Item -LiteralPath $origen -Destination $destino }
$huella
```

En `/docs`, abre `POST /api/v2/vacaciones/solicitudes` y selecciona **Try it out**. El ejemplo precargado es una petición normal de dos días. Reemplaza la huella de ejemplo por la impresa en PowerShell y ajusta el empleado y las fechas a los datos que cargues al final. El 201 contiene los identificadores de documento y versión para intervenir. Cada PDF posterior se prepara bajo el identificador del **titular de la solicitud**, aunque el actor del paso sea otra persona.

## Paso 5 · Consultar la resolución y el impacto por fuente

| Ruta bajo `/api/v2/vacaciones/solicitudes` | Información para el titular |
| --- | --- |
| `GET /{id_solicitud}/resultado` | Identifica cada tramo, su rango y fracciones, la decisión y su motivo, el responsable y la versión resuelta, y el efecto con su documento de origen. Cada fuente indica los días aún reservados, consumidos netos, liberados por resolución y reintegrados. |
| `GET /mis-avisos` | Devuelve un aviso por tramo con efecto definitivo, del más reciente al más antiguo. Acepta `limite` y `desplazamiento`. El identificador de documento identifica el aviso. |

El empleado consulta con la identidad de su sesión. El resultado muestra también el proporcional original y, cuando TH intervino en el redondeo, el cupo y su responsable. Las horas de decisión y efecto se presentan en la zona de Quito. El resumen de saldo existente permite consultar el corte actual o el de una fecha anterior.

La última conformidad o el rechazo disparan la resolución en la transacción de la intervención. PostgreSQL aplica o libera las reservas ya asignadas, siguiendo las fuentes elegidas al crear la solicitud. En una petición mixta, un anticipo aprobado antes del normal presenta decisión `APROBADA` y efecto `PENDIENTE`. Si el normal se rechaza, el anticipo queda liberado. La causa `REQUIERE_NUEVA_SOLICITUD` enlaza con el documento normal que originó la liberación. Si se aprueba el normal y se rechaza el anticipo, el empleado puede gozar del tramo normal.

Para el ensayo final, usa el identificador devuelto por el alta, consulta el resultado antes y después de intervenir y contrástalo con `GET /api/v2/vacaciones/saldos/{id_empleado}/resumen`. El documento conserva su secuencia de pasos y actores asignados según la ruta vigente al presentarse la petición. El envío a correos institucionales y la conexión con identidad y firma de producción corresponden a sus integraciones.

## Paso 5 · Archivo de TH, permisos por minutos y correcciones

**Instalación del bloque 10, previa a la actualización 11.** Ejecuta `sql/10_v3_respaldos_permiso.sql` en la base de desarrollo que contiene `vacaciones_v3`. La migración agrega la variante declarada al permiso y el registro de respaldos presentados con su archivo, actor y fecha. Conserva los certificados y cierres históricos. Los permisos previos quedan con variante sin clasificar. Para una instalación nueva, el consolidado ya incluye estos cambios.

**Rutas de API.** Los siguientes caminos se agregan bajo `/api/v2/vacaciones`. Los PDF se preparan en el almacén privado del titular con la configuración descrita antes.

| Método y ruta | Operación |
| --- | --- |
| `POST /permisos` | El titular o su TH identifica la modalidad, el formulario, el intervalo y el motivo. El permiso, su documento, su ruta y la primera versión se confirman juntos. La respuesta entrega `id_permiso` e `id_documento`. El circuito de intervenciones usa este último. |
| `GET /permisos/{permiso}` | Titular y TH pueden consultar minutos, respaldos, cierres, conversiones y reintegros. El historial identifica los minutos aportados por este permiso y los cargos por fuente del lote entero. |
| `POST /permisos/{permiso}/respaldos` | Presenta `{"sha256":"<huella del justificativo>"}` y devuelve el identificador del archivo. Adjuntar por segunda vez el mismo PDF conserva la primera presentación. |
| `POST /permisos/{permiso}/cierres` | TH registra la evaluación con estado, archivo si procede, minutos recuperados y motivo. Para corregir, envía el ID del último cierre en `id_cierre_anterior`. La corrección se agrega al historial. |
| `POST /permisos/{permiso}/conversiones/{conversion}/reversion` | TH aporta un motivo para revertir por error un lote que contiene minutos del permiso. Una repetición idéntica devuelve el mismo resultado. |
| `POST /permisos/empleados/{empleado}/liquidar-pendientes` | TH puede volver a liquidar después de que se acredite saldo. Devuelve los días recién convertidos y los minutos restantes del empleado. |
| `POST /documentos/{id_documento}/archivo` y `GET .../archivo` | TH registra el acuse con `sha256` del PDF final aprobado y `referencia_fisica`. La API verifica los bytes del archivo de la resolución. Una repetición idéntica conserva el acuse. La decisión documental y su efecto contable se consultan por separado. |
| `POST /documentos/{id_documento}/cancelaciones-parciales` y `GET .../cancelaciones-parciales` | TH registra `fecha_goce`, `autoriza` y `motivo` de una cancelación ya autorizada. La base comprueba la autoridad contra la ruta del documento. Cada devolución identifica la reserva original, el saldo o crédito y los días. |

**Ejemplo de alta de permiso.** En este ejemplo de cuatro horas, el intervalo está expresado en hora de Quito y `hasta` es el extremo exclusivo. Sustituye la huella por la del formulario correspondiente al titular.

```json
{
  "id_empleado": 1,
  "modalidad": "RECUPERABLE",
  "variante_documental": "HORAS_NORMAL",
  "desde": "2026-11-09T08:00:00-05:00",
  "hasta": "2026-11-09T12:00:00-05:00",
  "motivo": "Permiso personal",
  "sha256_formulario": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}
```

**Cuatro variantes y rutas provisionales.** Las vacaciones en días conservan los tipos `VACACIONES` y `ANTICIPADAS`. En horas, el detalle del permiso y la consulta de documento identifican `HORAS_NORMAL` o `HORAS_ANTICIPADA`. La modalidad (`MEDICO`, `RECUPERABLE` o `CARGO_VACACIONES`) es independiente. Ambas variantes por horas usan la ruta vigente de clase `PERMISO`; el solicitante aporta el PDF específico. Las rutas actuales por unidad, cargo y perfil son provisionales y dependen de TH. La etiqueta documental de anticipo por horas no habilita por sí sola un cargo al período superior. El motor del DDL consume períodos acreditados y compensatorios. Si TH autoriza anticipo contable o circuitos propios para horas, habrá que concretar el alcance y adaptar esa regla.

**Cierre y corrección.** Después de la última fecha de ausencia deben transcurrir tres jornadas laborales completas en Quito. Se excluyen sábados, domingos y feriados obligatorios. Se puede presentar evidencia durante el margen. El cierre exige un permiso aprobado. Un respaldo aceptado deja cero minutos imputables. Para los restantes se resta la recuperación de los minutos de ausencia. Cada 480 minutos imputables acumulados permiten consumir un día si hay saldo suficiente. El remanente se conserva. Un cierre corrector puede revertir los lotes afectados y volver a liquidar el remanente. La reversión directa devuelve el saldo y reincorpora los minutos al acumulador; para justificar la ausencia corresponde corregir su cierre. Una cancelación parcial de vacaciones devuelve sólo las fracciones del día autorizado al período o al crédito original.

**Permisos técnicos.** Conserva los permisos del rol privado del backend para el bloque anterior. El nuevo bloque necesita lectura de `permisos`, `respaldos_permiso`, `cierres_permiso`, `minutos_pendientes`, `minutos_convertidos`, `conversiones`, `reversiones_horas`, `reintegros`, `archivo_expediente` y `cancelaciones_parciales` en `vacaciones_v3`. Para escribir, concede al rol únicamente INSERT sobre las columnas de entrada según cada operación:

| Tabla | Columnas de INSERT |
| --- | --- |
| `permisos` | solicitud, id_empleado, modalidad, variante_documental, desde, hasta |
| `respaldos_permiso` | permiso, archivo, presentado_por |
| `cierres_permiso` | permiso, anterior, documento_presentado, estado_respaldo, recuperados, actor, motivo, certificado_medico_aceptado, anulados_excepcionales |
| `archivo_expediente` | documento, pdf_final, referencia_fisica, archivado_por |
| `cancelaciones_parciales` | documento, fecha_goce, autoriza, registra_th, motivo |

El rol técnico también requiere EXECUTE sobre `vacaciones_v3.convertir_horas(bigint)` y `vacaciones_v3.revertir_conversion(bigint,bigint,text,bigint)`. TH queda identificado por el actor del servidor. En una cancelación, `autoriza` identifica a la autoridad cuya autorización registra TH; el registro no constituye una firma electrónica de esa autoridad.

## Requisitos e instalación

Utiliza Python 3.13 y PostgreSQL. Puedes ejecutar los scripts SQL desde DBeaver u otro cliente compatible.

Abre la terminal en la raíz del proyecto, donde se encuentran `app/`, `sql/`, `README.md` y `requirements.txt`.

En PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

En Linux o macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Si el entorno virtual ya existe, actívalo sin volver a crearlo.

## Configuración

Si todavía no tienes `.env`, copia `.env.example` a `.env`. Conserva tu configuración si el archivo ya existe.

Completa las variables de conexión:

```dotenv
DB_HOST=localhost
DB_PORT=5432
DB_NAME=gestion_vacaciones_itq
DB_USER=postgres
DB_PASSWORD=CAMBIA_POR_TU_CONTRASENA_LOCAL
```

El archivo `.env` contiene configuración local y no debe subirse al repositorio. Esta versión utiliza las variables anteriores, no `DATABASE_URL`.

## Base de datos

Para una base nueva, crea la base si hace falta (script 00), conecta con ella y prepara las dependencias de Core. El script 01 sirve para desarrollo local cuando Core aún no está instalado. Ejecuta después el archivo completo `sql/ITQ_vacaciones_consolidado.sql`. El consolidado incluye los bloques 10 a 14. Los scripts incrementales se conservan para instalaciones anteriores de vacaciones_v3. Si la base llega al bloque 13, aplica ahora el script 14 antes de iniciar esta versión. Después del consolidado o de la actualización a SQL 14, ejecuta `sql/15_v3_tramites_pendientes.sql`. Las cuatro rutas, el permiso que necesita el rol técnico y las pruebas están en [BLOQUE_5.md](BLOQUE_5.md).

## Decisiones pendientes de Talento Humano

- Completar la definición de quién solicita, autoriza y registra las vacaciones gozadas omitidas y las rectificaciones históricas, con sus respaldos y su efecto en el saldo.
- Precisar el procedimiento de cancelación total de trámites ya aprobados. El reintegro por fecha de un documento aplicado ya está disponible.
- Confirmar las rutas institucionales por área y cargo. La integración con Core aportará las identidades definitivas.

La preparación de los formularios por tramo debe coordinarse en la integración. TH dispone de las operaciones de provisión y apertura del Bloque 3. El alta recibe PDF ya preparados y el cálculo de saldo requiere períodos registrados.

## Arranque y diagnóstico

Desde la raíz del proyecto:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Documentación interactiva: http://127.0.0.1:8000/docs
- Estado de la API: `GET /api/v2/vacaciones/estado`
- Estado de la conexión: `GET /api/v2/vacaciones/estado/bd`

La ruta `/estado` no consulta PostgreSQL. La ruta `/estado/bd` ejecuta una consulta de conexión y devuelve 503 si no está disponible.

El diagnóstico no comprueba todas las tablas ni autentica al usuario.
