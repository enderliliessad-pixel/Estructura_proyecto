# API de Vacaciones — ITQ Conecta

Backend desarrollado con FastAPI, SQLAlchemy y PostgreSQL para gestionar solicitudes de vacaciones, saldos por período, reservas, aprobaciones, permisos por horas, ajustes y apertura de datos históricos.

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

### Orden de los scripts SQL

| Orden | Archivo | Función |
|---|---|---|
| 00 | `sql/00_crear_base.sql` | Crea la base `gestion_vacaciones_itq`. |
| 01 | `sql/01_core_dependencias.sql` | Crea las dependencias mínimas de Core para ejecutar el módulo de forma independiente. |
| 02 | `sql/02_vacaciones.sql` | Crea las cinco tablas iniciales del esquema `vacaciones`. |
| 03 | `sql/03_periodos_y_descuentos.sql` | Añade fechas a los saldos y crea `descuentos_por_periodo`. |
| 04 | `sql/04_reservas_y_aprobacion.sql` | Crea las reservas por período y los responsables de Talento Humano; añade controles de consistencia. |
| 05 | `sql/05_periodos_unicos.sql` | Comprueba solapamientos existentes y evita duplicar la fecha de inicio de un período por empleado. |
| 06 | `sql/06_unificacion_desde_05.sql` | Amplía las tablas existentes para permisos por horas, reversos, correcciones y reintegros. No crea tablas nuevas. |
| 07 | `sql/07_apertura_historica.sql` | Añade `apertura_historica` a `saldos` y limita la apertura a una por empleado. No crea tablas nuevas. |
| 08 | `sql/08_operaciones_th_y_parametros.sql` | Crea `parametros`, añade el respaldo de regularizaciones y la versión de reserva, distingue responsables y amplía el historial. |
| 09 | `sql/09_revision_fechas_y_cancelacion.sql` | Amplía los tipos y controles de `aprobaciones` para revisión de fechas, edición por el trabajador y cancelación documentada. Añade un índice para no reutilizar revisiones. No crea tablas ni columnas. |

### Instalación en una base nueva

1. Ejecuta el SQL 00 conectado a la base `postgres`, con autocommit y fuera de una transacción.
2. Conéctate a `gestion_vacaciones_itq`.
3. Ejecuta el SQL 01 si las dependencias de Core todavía no existen.
4. Ejecuta los scripts 02, 03, 04, 05, 06, 07, 08 y 09, en ese orden.

El SQL 01 es una preparación local de las dependencias necesarias. Si Core ya proporciona esas tablas, no lo ejecutes sobre ellas.

### Actualización de una base existente

Conserva una copia de respaldo y detén el servidor antes de aplicar las migraciones pendientes.

No vuelvas a ejecutar los scripts de creación 00, 01 o 02 sobre una base ya preparada. Aplica únicamente los scripts que falten. Si ya aplicaste el 08, ejecuta solamente el 09. Si llegaste al 07, ejecuta 08 y 09. Si llegaste al 05, ejecuta 06, 07, 08 y 09, en ese orden. Esta entrega necesita el 09 antes de utilizar los nuevos eventos del historial.

El SQL 06 válido para esta versión es `06_unificacion_desde_05.sql`. No lo combines con los antiguos scripts de tablas separadas para horas, ajustes y reintegros. Si ya se aplicó ese diseño anterior, se debe revisar la base antes de continuar.

Si una migración falla, ejecuta `ROLLBACK`, revisa la causa y corrígela antes de reintentar.

Las migraciones no completan automáticamente las fechas de los saldos antiguos ni reconstruyen las vacaciones utilizadas. Esos datos deben revisarse con Talento Humano.

## Arranque y diagnóstico

Desde la raíz del proyecto:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Documentación interactiva: http://127.0.0.1:8000/docs
- Estado de la API: `GET /api/v1/vacaciones/estado`
- Estado de la conexión: `GET /api/v1/vacaciones/estado/bd`

La ruta `/estado` no consulta PostgreSQL. La ruta `/estado/bd` ejecuta una consulta de conexión y devuelve 503 si no está disponible.

El diagnóstico no comprueba todas las tablas ni autentica al usuario.

## Rutas disponibles

Todas las rutas de las siguientes tablas utilizan el prefijo:

```text
/api/v1/vacaciones
```

Los campos de entrada y los modelos de respuesta se pueden consultar en `/docs`.

### Estado laboral del personal

| Operación | Método y ruta |
|---|---|
| Consultar el personal, incluidos activos e inactivos | `GET /empleados` |
| Filtrar activos | `GET /empleados?estado=true` |
| Filtrar inactivos | `GET /empleados?estado=false` |

Devuelve `id_empleado`, `fecha_ingreso`, `estado` y `estado_laboral`. Usa `limite` (50 por defecto, máximo 200) y `desplazamiento` para recorrer todas las páginas. `estado_laboral` muestra `ACTIVO`, `INACTIVO` o `SIN_DEFINIR` cuando Core conserva un valor nulo. El dato se lee de `core.empleados.estado`; aquí no se crea otra tabla ni se cambia el estado laboral. El frontend puede utilizar esta consulta para mostrar la sección solicitada por TH. Este ZIP contiene la API, no esa pantalla.

### Solicitudes y aprobaciones

| Operación | Método y ruta |
|---|---|
| Listar solicitudes de un empleado | `GET /solicitudes/{id_empleado}` |
| Crear una solicitud pendiente | `POST /solicitudes` |
| Consultar una solicitud | `GET /solicitudes/detalle/{id_solicitud}` |
| Editar una solicitud pendiente | `PUT /solicitudes/detalle/{id_solicitud}` |
| Cancelar una solicitud pendiente | `PATCH /solicitudes/detalle/{id_solicitud}/cancelar` |
| Consultar el historial de reservas | `GET /solicitudes/detalle/{id_solicitud}/reservas` |
| Incorporar la reserva de una solicitud pendiente antigua | `POST /solicitudes/detalle/{id_solicitud}/reserva` |
| Consultar decisiones | `GET /solicitudes/{id_solicitud}/aprobaciones` |
| Aprobar y descontar los días reservados | `POST /solicitudes/{id_solicitud}/aprobacion` |
| Rechazar y liberar la reserva | `POST /solicitudes/{id_solicitud}/rechazo` |

### Saldos, períodos y cálculos

| Operación | Método y ruta |
|---|---|
| Consultar saldos | `GET /saldos/{id_empleado}` |
| Consultar el resumen por períodos | `GET /saldos/{id_empleado}/resumen` |
| Prever la distribución de días | `GET /saldos/{id_empleado}/prevision` |
| Generar períodos faltantes | `POST /saldos/{id_empleado}/periodos` |
| Calcular los días de una ausencia | `GET /calculos/dias` |

### Feriados

| Operación | Método y ruta |
|---|---|
| Listar feriados | `GET /feriados` |
| Consultar un feriado | `GET /feriados/{id_feriado}` |
| Crear un feriado | `POST /feriados` |
| Editar un feriado | `PUT /feriados/{id_feriado}` |
| Activar o desactivar un feriado | `PATCH /feriados/{id_feriado}/estado` |

### Permisos por horas

| Operación | Método y ruta |
|---|---|
| Listar permisos de un empleado | `GET /permisos/{id_empleado}` |
| Crear un permiso pendiente | `POST /permisos` |
| Consultar acumulación y minutos sobrantes | `GET /permisos/{id_empleado}/resumen` |
| Consultar el historial de reservas por horas | `GET /permisos/{id_empleado}/reservas` |
| Consultar un permiso | `GET /permisos/detalle/{id_permiso}` |
| Editar un permiso pendiente | `PUT /permisos/detalle/{id_permiso}` |
| Cancelar un permiso pendiente | `PATCH /permisos/detalle/{id_permiso}/cancelar` |
| Aprobar y convertir las horas acumuladas | `POST /permisos/detalle/{id_permiso}/aprobacion` |
| Rechazar un permiso | `POST /permisos/detalle/{id_permiso}/rechazo` |
| Incorporar un permiso pendiente antiguo revisado | `POST /permisos/detalle/{id_permiso}/conciliacion` |
| Consultar descuentos asociados al permiso | `GET /permisos/detalle/{id_permiso}/descuentos` |

### Ajustes

| Operación | Método y ruta |
|---|---|
| Revertir una solicitud aprobada | `POST /ajustes/solicitudes/{id_solicitud}/reverso` |
| Corregir una solicitud aprobada | `POST /ajustes/solicitudes/{id_solicitud}/correccion` |
| Revertir un permiso aprobado | `POST /ajustes/permisos/{id_permiso}/reverso` |
| Corregir un permiso aprobado | `POST /ajustes/permisos/{id_permiso}/correccion` |
| TH verifica las fechas de una solicitud histórica | `POST /ajustes/solicitudes/{id_solicitud}/revision-fechas` |
| El trabajador aplica la verificación de fechas | `POST /ajustes/solicitudes/{id_solicitud}/correccion-fechas` |
| Consultar ajustes, regularizaciones y correcciones históricas | `GET /ajustes/empleados/{id_empleado}` |

### Históricos

| Operación | Método y ruta |
|---|---|
| Revisar una propuesta de apertura sin guardarla | `POST /historicos/{id_empleado}/revision` |
| Confirmar la apertura histórica | `POST /historicos/{id_empleado}/apertura` |
| Consultar la apertura registrada | `GET /historicos/{id_empleado}/apertura` |
| Comparar la apertura y los movimientos con los saldos actuales | `GET /historicos/{id_empleado}/conciliacion` |
| Corregir cantidades de un período de apertura | `POST /historicos/{id_empleado}/correccion` |

### Reglas y regularizaciones de TH

| Operación | Método y ruta |
|---|---|
| Consultar regla vigente, programada y espera de decisiones | `GET /parametros` |
| Programar una versión con respaldo de TH y Financiero | `POST /parametros` |
| Consultar versiones anteriores | `GET /parametros/historial` |
| Registrar vacaciones pasadas con respaldo | `POST /regularizaciones/solicitudes` |
| Registrar permisos pasados con respaldo | `POST /regularizaciones/permisos` |

## Funcionamiento general

### Solicitudes, reservas y descuentos

Las solicitudes pendientes gestionadas por el sistema reservan días por período. La aprobación final registra el descuento y consume la reserva. El rechazo o la cancelación de una solicitud pendiente libera sus reservas.

El cálculo incluye las fechas inicial y final y los fines de semana. Excluye las fechas únicas de los feriados activos registrados. `fecha_fin` representa el último día de ausencia, no el día de regreso.

Al crear una solicitud se puede omitir `dias_solicitados`. Si se envía, debe coincidir con el cálculo del sistema.

El cálculo y la previsión reciben `fecha_inicio` y `fecha_fin` como parámetros de consulta.

La previsión no modifica saldos ni crea reservas. Considera los períodos acreditados, las reservas activas y el anticipo permitido del período en curso. Utiliza primero los períodos antiguos y no constituye una aprobación.

La generación de períodos se ejecuta mediante su endpoint; no es una tarea automática en segundo plano. Conserva los períodos existentes. Si hay años anteriores, exige apertura certificada. Nunca genera como libres períodos omitidos al corte. Para iniciar en el primer año, sin saldos ni actividad anterior, TH envía `motivo_inicio` y `referencia_inicio`; el comprobante de inicio queda en `apertura_historica`.

### Permisos por horas

Los permisos se calculan en minutos. Cada 480 minutos aprobados equivalen a un día de vacaciones y los minutos sobrantes se conservan para la siguiente acumulación.

El sistema registra las reservas correspondientes y los períodos afectados por los descuentos. Los permisos antiguos deben revisarse antes de incorporarlos al flujo gestionado.

### Ajustes

Los ajustes permiten revertir o corregir documentos aprobados compatibles con el flujo gestionado por el sistema.

- El reverso anula el documento y devuelve los días que correspondan según sus movimientos. En permisos, también se recalcula la acumulación de horas.
- La corrección administrativa existente de una solicitud futura o de un permiso aprobado anula el original y crea un reemplazo aprobado, tras validar al decisor. Las fechas de solicitudes históricas usan el nuevo recorrido de verificación y edición del trabajador, explicado abajo; su reemplazo gestionado queda pendiente de aprobación.
- Se conserva el responsable, el motivo, el documento original, el reemplazo cuando existe y la información anterior y posterior al ajuste.

Estas operaciones utilizan `aprobaciones` y `descuentos_por_periodo`. No requieren tablas separadas de ajustes o reintegros.

Si alguna validación falla, la transacción se revierte para evitar cambios parciales.

### Históricos

El módulo permite registrar los saldos y minutos sobrantes anteriores al uso del sistema, a partir de información revisada por Talento Humano.

La apertura incluye los períodos, los días asignados, utilizados y disponibles, los minutos sobrantes, la fecha de corte, la referencia de la fuente y el responsable.

Primero se envían los datos a `/revision`. Si la revisión permite continuar, se confirma en `/apertura` incluyendo la `huella_revision` devuelta. Si los datos o el estado de la base cambian, puede ser necesario realizar una nueva revisión.

La apertura está pensada para empleados sin actividad previa registrada en el sistema. No es una importación general de solicitudes antiguas ni permite sobrescribir libremente una apertura existente.

Los datos de control se conservan en `saldos.apertura_historica`, sin crear otra tabla.

La conciliación compara la apertura, sus correcciones documentadas y los movimientos posteriores con los saldos actuales. Informa diferencias; no las corrige automáticamente.

`POST /historicos/{id_empleado}/correccion` modifica las cantidades certificadas de un período ya incluido en la apertura. Solo TH, con motivo, referencia y los valores actuales que revisó. Conserva el comprobante original y los movimientos posteriores. Rechaza cambios que dejan reservas sin saldo. Las fechas, los períodos omitidos al corte y los minutos históricos requieren revisión adicional; esta ruta no los modifica.

### Regularizaciones

Las fechas pasadas se registran en las rutas de regularización. TH aporta el documento, motivo y referencia del registro revisado contra su Excel. Esta referencia se conserva; la API no almacena el archivo firmado ni verifica automáticamente el Excel.

- `incluida_en_apertura: true`: requiere apertura con un corte que cubra la ausencia. Se guarda como `HISTORICA` o `HISTORICO`, sin reservar, descontar ni sumar minutos. TH debe haber confirmado su inclusión en la fuente.
- `incluida_en_apertura: false`: queda `PENDIENTE`, valida cruces y saldo, y requiere la decisión correspondiente. El respaldo permite tramitar fechas anteriores al corte sin asumir que ya se descontaron.

La misma referencia no puede repetirse para un empleado entre solicitudes y permisos. Los cruces también contemplan documentos históricos. El historial administrativo conserva responsable, motivo, fecha y datos del documento. Si una solicitud histórica existente tiene un error de fecha, TH verifica y el trabajador utiliza las rutas de revisión y corrección de fechas. El registro inicial de vacaciones pasadas que nunca se incorporaron sigue correspondiendo a TH. Los permisos por horas mantienen su recorrido de ajustes; la nueva edición de fechas descrita aquí corresponde a solicitudes de vacaciones en días.

### Reglas con vigencia y solicitudes en cola

`parametros` guarda versiones de la configuración. Conserva los cinco valores anteriores: máximo de anticipo, máximo por solicitud con acumulados, días anuales base, años antes del incremento y máximo anual. La migración conserva los valores anteriores 15, 20, 15, 5 y 30; no los presenta como una nueva norma firmada por TH.

La opción nueva `permitir_anticipo_primer_anio` se guarda dentro de `valores` en cada versión nueva y comienza en `false`. Al leer versiones anteriores que no tienen esa clave, el esquema aplica `false` por compatibilidad. No se reescriben los acuerdos anteriores.

Una versión nueva exige responsables locales de TH y del Vicerrectorado Financiero, motivo, referencia y fecha futura. Solo se admite una versión futura a la vez. Mientras exista, se bloquean aprobación, rechazo y corrección que aprueba un reemplazo. Los documentos siguen `PENDIENTE` y sus reservas se conservan; la cancelación documentada sigue disponible, con la petición y la verificación del responsable competente.

Al llegar la fecha se usan las reglas nuevas, sin tareas programadas ni aprobación automática. Las solicitudes cuya reserva usó otra versión se recalculan al aprobar. Si no cumplen, siguen pendientes y la transacción restaura su reserva. Una reducción del anticipo no borra consumos anteriores.

La equivalencia de horas continúa en **480 minutos por día**. Su cambio con consumos y reintegros anteriores requiere definir con TH la transición del acumulado y ampliar la contabilidad; no se cambió una constante de forma que altere el historial.

## Responsables e integración con Core

La tabla `vacaciones.responsables_talento_humano` conserva la habilitación local y añade `rol`: `TH` o `VICERRECTORADO_FINANCIERO`. Los registros anteriores conservan `TH`. El responsable financiero se configura con su ID real existente; SQL 08 no inventa empleados. Se debe registrar a todo el personal de TH cuyos documentos deba resolver Financiero. El nombre de la tabla se conserva por compatibilidad.

Esta habilitación no autentica a quien realiza la petición. La integración de identidad, sesión, roles y permisos corresponde a Core.

TH decide documentos de empleados ordinarios y el Vicerrectorado Financiero decide vacaciones y permisos del personal registrado como TH. Nadie puede resolver su propio documento. La API registra la decisión final disponible en el módulo. El circuito de firmas previas no está implementado como un flujo de tres aprobadores dentro de esta versión.

## Pruebas

Instala las dependencias de desarrollo y ejecuta:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
```

La suite incluye pruebas con bases de datos de prueba y dependencias sustituidas. Las pruebas de integración con PostgreSQL requieren una configuración específica y pueden aparecer como omitidas si no está disponible.

Las pruebas de PostgreSQL deben utilizar una base exclusiva de pruebas, nunca la base de trabajo.

Para revisar qué pruebas están incluidas en Git:

```powershell
git ls-files tests
git status --short
```

Mantén ignorados `.env`, los entornos virtuales y las cachés. `.env.example` debe contener únicamente valores de ejemplo.

## Actualización del 14 de noviembre de 2026

### Primer año: decisión provisional del proyecto

La primera acreditación ocurre al cumplir un año desde la fecha de ingreso. Por ejemplo: ingreso el **15/11/2026**, primera acreditación el **15/11/2027**, al comenzar el segundo año de servicio. No se espera hasta cumplir dos años.

Hasta la consulta prevista con TH para el lunes **16/11/2026**, se aplica la decisión provisional: antes de ese aniversario se deniegan vacaciones normales y anticipadas. También se aplica a los permisos por horas a cargo de vacaciones, aunque todavía no completen ocho horas. 

- La función `validar_derecho_vacaciones`, en `saldos/service.py`, concentra la validación.
- En solicitudes nuevas se evalúa la antigüedad **al registrar la petición**. Un trabajador en su primer año tampoco puede eludir el control pidiendo hoy fechas posteriores al aniversario.
- No hay un máximo de meses de anticipación para solicitar: una persona que ya cumplió el año puede pedir fechas lejanas, siempre que cumpla el resto de controles de saldo y cruce.
- En regularizaciones que todavía necesitan descuento se comprueba la antigüedad a la fecha de la ausencia. Los registros certificados como ya incluidos en la apertura se conservan como evidencia y no generan un consumo nuevo.
- La aprobación vuelve a comprobar la condición, incluso si el pendiente se creó con una versión anterior.
- La generación puede crear el período en curso durante el primer año para llevar su control. Esto no acredita ni habilita su uso.
- Resumen y previsión devuelven `fecha_primera_acreditacion` y `vacaciones_habilitadas`. Durante el bloqueo, el anticipo disponible es cero y la previsión no propone descuentos.
- La fecha usa `America/Guayaquil`. Para ingresos del 29 de febrero se conserva el cálculo de aniversario existente: 28 de febrero en años no bisiestos.

**Cambio después de consultar a TH:** si confirma que se permiten anticipos en el primer año, se puede publicar una nueva versión desde `POST /parametros`, conservando los demás valores revisados y poniendo `permitir_anticipo_primer_anio: true`. Se necesitan responsables, motivo, referencia y vigencia futura, como en cualquier acuerdo. Esto habilita el anticipo del período en curso; no adelanta su acreditación ni crea días de años futuros. Mientras la versión está programada se mantiene la cola existente. La opción no cambia sola el lunes.

Si TH define una condición distinta (por ejemplo, cierta antigüedad mínima), habrá que ajustar esta sección central y sus pruebas. La posibilidad de pedir una fecha lejana y la posibilidad de consumir días todavía no acreditados son decisiones diferentes.

### Corrección de fechas: TH verifica y el trabajador modifica

Se distinguen tres operaciones:

| Caso | Responsable y recorrido |
|---|---|
| Vacaciones pasadas que nunca se registraron | TH prepara el documento habitual y las incorpora desde `regularizaciones`, indicando si ya estaban descontadas en el Excel/apertura. |
| Solicitud histórica existente con error de fecha | El responsable competente verifica las fechas propuestas; el trabajador aplica esa revisión sobre su solicitud. |
| Cantidades equivocadas de un saldo de apertura | Se conserva la operación administrativa existente en `historicos/{id_empleado}/correccion`. No se otorga al trabajador permiso para escribir directamente en saldos. |

Para la segunda operación:

1. TH revisa el documento y envía las fechas exactas a `POST /ajustes/solicitudes/{id_solicitud}/revision-fechas`. Para solicitudes del personal de TH, la revisión corresponde a Financiero. Se guarda un evento `REVISION_FECHAS` con el documento anterior y la propuesta. La solicitud todavía no cambia.
2. La respuesta devuelve `id_aprobacion`; ese valor se utiliza como `id_revision`.
3. El trabajador envía su `id_trabajador` e `id_revision` a `POST /ajustes/solicitudes/{id_solicitud}/correccion-fechas`. El servicio comprueba que sea el dueño, que la revisión pertenezca a esa solicitud y que el documento no haya cambiado.
4. Se registra `EDICION_FECHAS` con el trabajador que ejecutó el cambio, el revisor, el motivo, la referencia y el antes/después. Una revisión solo se utiliza una vez. En estos eventos administrativos, `id_aprobador` identifica al actor del evento; en `EDICION_FECHAS` es el trabajador y no representa una aprobación. El revisor queda identificado aparte en `despues.id_revisor`.

Esta operación corresponde a solicitudes cuya ausencia ya terminó y a fechas corregidas también pasadas. Conserva el motivo original de la solicitud; el motivo de la rectificación queda en el historial. Comprueba que no haya cruces y que las fechas pertenezcan al vínculo laboral.

| Estado y contabilidad del documento | Resultado de la edición |
|---|---|
| `PENDIENTE` | Actualiza las fechas, recalcula días y reservas y conserva el estado pendiente. |
| `APROBADA` con descuentos gestionados | Conserva el original como `ANULADA`, reintegra sus descuentos trazables y crea un reemplazo `PENDIENTE` con una nueva reserva. La modificación del trabajador no aprueba el reemplazo: vuelve al procedimiento habitual de aprobación. |
| `HISTORICA`, o aprobada antigua sin descuentos gestionados | Corrige las fechas conservando los días certificados. TH debe enviar `dias_certificados` igual al consumo ya registrado. No vuelve a descontar ni altera la apertura. Si cambian las cantidades históricas se necesita revisar también el saldo en su operación específica. |

La anulación, el reintegro, la reserva y el evento se guardan en una transacción. Si existe un cruce, una revisión desactualizada o saldo insuficiente, no queda una corrección parcial. El endpoint antiguo `/correccion` ya no permite que TH modifique directamente las fechas de una solicitud histórica.

Ejemplo de verificación (IDs y referencia ilustrativos; usar los reales):

```json
{
  "id_responsable": 2,
  "fecha_inicio": "2026-10-21",
  "fecha_fin": "2026-10-22",
  "motivo": "Fechas verificadas contra la hoja de vacaciones",
  "referencia": "HOJA-CORREGIDA-EMPLEADO-1"
}
```

Para un documento ya contabilizado en la apertura, se añade `dias_certificados` con los días realmente certificados, sin inventar una cantidad a partir del ejemplo. El trabajador aplica la respuesta mediante:

```json
{
  "id_trabajador": 1,
  "id_revision": 25
}
```

El número 25 debe reemplazarse por el `id_aprobacion` devuelto por la verificación.

### Cancelación solicitada a TH

El trabajador presenta la petición; TH verifica y ejecuta la cancelación. Para documentos del personal de TH resuelve Financiero. Las rutas de cancelación de pendientes ahora requieren cuerpo JSON:

```json
{
  "id_solicitante": 1,
  "id_responsable": 2,
  "motivo": "Solicitud de cancelación revisada con el trabajador",
  "referencia": "SOLICITUD-CANCELACION-001"
}
```

`id_solicitante` debe ser el dueño del documento. Se registra `CANCELACION` en el historial y se liberan las reservas sin crear descuentos. Las rutas `/reverso` para documentos aprobados requieren los mismos campos; conservan su evento `REVERSO` y los reintegros existentes. La referencia identifica el respaldo recibido por TH; no hay carga de archivos firmados ni un nuevo sistema de firmas electrónicas.

**Cambio de contrato para el frontend:** `PATCH /solicitudes/detalle/{id}/cancelar`, `PATCH /permisos/detalle/{id}/cancelar` y los dos `POST /ajustes/.../{id}/reverso` requieren esos cuatro campos. Una petición sin cuerpo ya no cancela. Swagger muestra los esquemas actualizados.

### Reglas y fuentes para la tesis

Esta tabla diferencia las respuestas de TH, la decisión provisional del desarrollador y los controles técnicos. 

| Regla o decisión | Fuente / estado | Aplicación |
|---|---|---|
| TH incorpora vacaciones pasadas omitidas y prepara el documento habitual. | Confirmado por TH. | Regularizaciones con responsable, motivo y referencia. |
| Se utilizan los documentos habituales de aprobación para estos registros. | Confirmado por TH. | Se conserva su referencia; el circuito de firmas se realiza fuera de esta API. |
| El Excel y las hojas permiten comprobar si una ausencia ya se descontó. | Procedimiento actual descrito por TH. | Declaración `incluida_en_apertura`; no se inventa una importación del Excel todavía no entregado. |
| TH verifica la solicitud histórica con error y el trabajador modifica la fecha. | Aclaración expresa del usuario sobre las respuestas de TH. | Revisión y edición separadas, con ambos participantes en el historial. |
| La Vicerrectora Financiera valida los procesos vacacionales del personal de TH, incluidos permisos por horas y anticipados. | Confirmado por TH. | Se conserva la validación del decisor; no se permite autoaprobar. |
| No hay máximo de anticipación en el calendario para pedir vacaciones. | Confirmado por TH. | No se introduce un límite de meses o días hasta la fecha solicitada. |
| La primera acreditación se produce al cumplir un año desde el ingreso. | Regla confirmada y reiterada por el usuario. | Fecha de aniversario y períodos acreditados. |
| Antes del primer aniversario se deniegan vacaciones normales y anticipadas. | **Decisión provisional del desarrollador**, pendiente de consulta sobre anticipos el 16/11/2026. | Opción `permitir_anticipo_primer_anio = false`. |
| La cancelación se solicita a TH para que verifique y cancele. | Confirmado por TH. | Solicitante, responsable, motivo, referencia e historial. |
| Mostrar si cada trabajador está activo o inactivo. | Solicitud expresa de TH. | Consulta de `core.empleados.estado`; un nulo se informa como sin definir. |
| TH y Financiero acuerdan los cambios de reglas y determinan o comunican su vigencia. | Confirmado por TH. | Versiones de parámetros con responsables y respaldo. |
| Las solicitudes quedan en cola hasta que rija la nueva regla y se tramitan con ella. | Confirmado por TH. | Pendientes conservados y decisiones sujetas a la nueva versión. |
| Ocho horas de permiso equivalen a un día; se conservan los minutos sobrantes. | Confirmado previamente por TH. | Contabilidad existente de 480 minutos. |
| Consumo de períodos más antiguos primero. | Confirmado previamente por TH. | Distribución de días entre períodos. |
| Se cuentan ambos extremos y fines de semana; se excluyen feriados. | Confirmado previamente por TH. | Cálculo de días y calendario de feriados. |
| Acumulación hasta tres años y uso en el cuarto. | Información comunicada por TH. | No se introduce borrado ni caducidad automática; faltan las condiciones concretas para automatizar su aplicación. |
| Conservar el antes/después y evitar descuentos repetidos. | Control técnico y recomendación del profesor. | Historial, transacciones y comprobaciones de integridad. |

Los valores iniciales `maximo_anticipo=15`, `maximo_acumulados=20`, `dias_base=15`, `anios_para_incremento=5` y `maximo_anual=30` son los heredados del proyecto. Este cambio no los convierte en nuevas reglas confirmadas por TH. En particular, `maximo_acumulados` es el máximo por solicitud que usa períodos antiguos; no equivale a los tres años de acumulación. Deben contrastarse con el documento institucional pendiente.

### Relación con lo solicitado por el profesor

| Solicitud | Situación |
|---|---|
| Acta o documento de respaldo de TH. | Pendiente de entrega y validación por TH. No se fabrica un acta. |
| Tabla de reglas de negocio para la tesis. | Incluida arriba, con su fuente y estado. |
| Parámetros en base de datos. | Se conserva `vacaciones.parametros` del SQL 08 y se incorpora la opción del primer año en sus valores. Los parámetros nuevos se publican por versión. |
| Regularizar fechas pasadas con motivo e historial. | Implementado; los registros omitidos siguen a cargo de TH. |
| Autoaprobación identificada. | La respuesta de TH exige intervención de Financiero para su propio personal. Por esa razón se mantiene la prohibición de autoaprobación y se registra `autoaprobacion: false` en las decisiones. |
| Apertura histórica antes de generar períodos. | Se conserva la revisión/certificación de apertura y el inicio documentado para empleados sin historia previa. |

La equivalencia de horas todavía utiliza 480 minutos en la contabilidad. Hacerla variable exige definir cómo se convierten los minutos y reintegros ya existentes; no se presenta como una parametrización completa de todas las reglas. Tampoco se afirma que la integración con Core o el circuito electrónico de firmas estén terminados.

### Archivos cambiados y motivo

Las rutas de la siguiente tabla parten de la raíz del proyecto.

| Archivos | Cambio |
|---|---|
| `app/modules/vacaciones/parametros/schema.py` | Añade la opción provisional del primer año y su explicación en Swagger. |
| `app/modules/vacaciones/saldos/service.py` y `schema.py` | Centraliza el derecho por aniversario y muestra la habilitación en resumen/previsión. |
| `app/modules/vacaciones/reservas/service.py` | Comprueba antigüedad al reservar y al descontar una solicitud. |
| `app/modules/vacaciones/solicitudes/schema.py`, `service.py` y `router.py` | Exige petición y revisión para cancelar; registra el evento y documenta el primer año. |
| `app/modules/vacaciones/permisos/service.py` y `router.py` | Aplica el control de antigüedad a los permisos vacacionales y documenta/audita la cancelación. |
| `app/modules/vacaciones/ajustes/schema.py`, `repository.py`, `service.py` y `router.py` | Añade verificación de fechas, edición por el trabajador, control de reutilización y respaldo de reversos. Reutiliza reintegros y reservas. |
| `app/modules/vacaciones/aprobaciones/repository.py` | Separa las decisiones de aprobación de los nuevos eventos administrativos al consultar decisiones de una solicitud. |
| `app/modules/vacaciones/empleados/schema.py`, `repository.py`, `service.py` y `router.py` | Archivos nuevos para consultar el estado laboral sin duplicar la tabla de Core. No requieren modelo ORM propio. |
| `app/main.py` | Registra el router de consulta de empleados. |
| `sql/09_revision_fechas_y_cancelacion.sql` | Script nuevo: amplía dos restricciones de `aprobaciones` y añade un índice de uso único de revisiones. No crea tablas ni columnas. |
| `tests/test_reglas_confirmadas_th.py` | Pruebas nuevas del primer año, aniversarios, edición histórica, revisión obsoleta, reversión de fallos, responsables, cancelación y estado laboral. |
| `tests/test_ajustes.py`, `test_calculos_periodos.py`, `test_generacion_periodos.py`, `test_historicos.py`, `test_operaciones_th.py`, `test_permisos_horas.py`, `test_reservas_aprobacion.py` | Actualiza los cuerpos de cancelación y los escenarios afectados por el bloqueo del primer año; conserva las comprobaciones de saldos e historial. |
| `tests/test_postgresql_reservas.py` | Incluye SQL 09, su repetición y los nuevos recorridos contra restricciones de PostgreSQL. |
| `README.md` | Reúne instalación, SQL, rutas, reglas, decisiones provisionales, ejemplos y explicación de los cambios. |
| `docs/CAMBIOS_TH.md`, `docs/REGLAS_NEGOCIO.md` y `CAMBIOS_PERIODOS.md` | Se consolidan en este README y se retiran para no mantener guías antiguas con instrucciones diferentes. No se crean nuevos `.md`. |

### Qué falta para la integración

Los IDs enviados en las peticiones siguen siendo datos declarados para trabajar sin Core. El servicio comprueba propietario y asignaciones locales, pero no autentica al usuario. Al integrar, Core deberá proporcionar la identidad real del trabajador o responsable y validar los permisos; la interfaz no debe poder elegir libremente la identidad que ejecuta una operación.

El campo laboral se consume tal como existe en las dependencias locales: `core.empleados.estado`. Su nombre y exposición deben contrastarse con el Core definitivo del otro equipo. No se modifica su tabla ni se crean cuentas propias.

Quedan pendientes el documento/Excel real de TH, su posible importación, el respaldo formal de los valores heredados y el tratamiento institucional de cambios que alteren cantidades históricas y afecten trámites posteriores. La edición de fechas certificadas no intenta resolver por sí sola esas diferencias de saldo.

### Verificación de esta entrega

- **174 pruebas generales correctas**, incluidas 17 nuevas del comportamiento confirmado/provisional.
- **10 pruebas adicionales correctas con PGlite**, usando el SQL de PostgreSQL: migraciones repetibles, restricciones, reintegros, revisión de fechas por el trabajador y cancelación auditada.
- **10 pruebas de concurrencia real omitidas**: necesitan un servidor PostgreSQL dedicado; PGlite no sustituye esa comprobación.
- Entorno de verificación: Python 3.12 y dependencias instaladas desde los requisitos del proyecto. El entorno del usuario continúa siendo Python 3.13; no se ejecutaron estas pruebas en su equipo.
- La ejecución produjo un aviso de deprecación de Starlette sobre su cliente HTTP de pruebas; no hubo fallos en las pruebas completadas.
- Se comprobó que el SQL 09 conserve las nueve tablas de vacaciones existentes, sin añadir tablas ni columnas. Las pruebas usaron bases temporales, sin leer el `.env` del usuario ni modificar su base real.

### Cómo incorporar esta entrega

1. Guarda tus cambios locales y sincroniza tu copia de trabajo antes de integrar. Si hay conflictos, revisa los archivos; no aceptes todos los cambios de un lado automáticamente.
2. Copia el código y README actualizados sobre tu proyecto y retira los tres documentos consolidados indicados en la tabla. Conserva tu `.env`, entorno virtual y repositorio Git local.
3. Si tu base llega al SQL 08, aplica **solo `sql/09_revision_fechas_y_cancelacion.sql`**. Si falta el 08, aplícalo primero. El nuevo script no crea tablas ni columnas.
4. Arranca la API desde la raíz y abre `/docs`. Actualiza los cuerpos de las llamadas de cancelación y reverso del cliente.
5. Revisa `GET /parametros`: la opción del primer año debe aparecer en `false`. Verifica con tus datos de prueba la primera acreditación y los participantes de cada operación.

Las migraciones no se han ejecutado sobre la base real del usuario. El paquete excluye credenciales locales, cachés, entornos virtuales y metadatos `.git`.
