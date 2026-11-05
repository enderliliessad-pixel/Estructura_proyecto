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

### Instalación en una base nueva

1. Ejecuta el SQL 00 conectado a la base `postgres`, con autocommit y fuera de una transacción.
2. Conéctate a `gestion_vacaciones_itq`.
3. Ejecuta el SQL 01 si las dependencias de Core todavía no existen.
4. Ejecuta los scripts 02, 03, 04, 05, 06 y 07, en ese orden.

El SQL 01 es una preparación local de las dependencias necesarias. Si Core ya proporciona esas tablas, no lo ejecutes sobre ellas.

### Actualización de una base existente

Conserva una copia de respaldo y detén el servidor antes de aplicar las migraciones pendientes.

No vuelvas a ejecutar los scripts de creación 00, 01 o 02 sobre una base ya preparada. Aplica únicamente los scripts que falten:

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
| Consultar ajustes de un empleado | `GET /ajustes/empleados/{id_empleado}` |

### Históricos

| Operación | Método y ruta |
|---|---|
| Revisar una propuesta de apertura sin guardarla | `POST /historicos/{id_empleado}/revision` |
| Confirmar la apertura histórica | `POST /historicos/{id_empleado}/apertura` |
| Consultar la apertura registrada | `GET /historicos/{id_empleado}/apertura` |
| Comparar la apertura y los movimientos con los saldos actuales | `GET /historicos/{id_empleado}/conciliacion` |

## Funcionamiento general

### Solicitudes, reservas y descuentos

Las solicitudes pendientes gestionadas por el sistema reservan días por período. La aprobación final registra el descuento y consume la reserva. El rechazo o la cancelación de una solicitud pendiente libera sus reservas.

El cálculo incluye las fechas inicial y final y los fines de semana. Excluye las fechas únicas de los feriados activos registrados. `fecha_fin` representa el último día de ausencia, no el día de regreso.

Al crear una solicitud se puede omitir `dias_solicitados`. Si se envía, debe coincidir con el cálculo del sistema.

El cálculo y la previsión reciben `fecha_inicio` y `fecha_fin` como parámetros de consulta.

La previsión no modifica saldos ni crea reservas. Considera los períodos acreditados, las reservas activas y el anticipo permitido del período en curso. Utiliza primero los períodos antiguos y no constituye una aprobación.

La generación de períodos se ejecuta mediante su endpoint; no es una tarea automática en segundo plano. Conserva los períodos existentes y requiere revisar la información histórica antes de generar períodos anteriores.

### Permisos por horas

Los permisos se calculan en minutos. Cada 480 minutos aprobados equivalen a un día de vacaciones y los minutos sobrantes se conservan para la siguiente acumulación.

El sistema registra las reservas correspondientes y los períodos afectados por los descuentos. Los permisos antiguos deben revisarse antes de incorporarlos al flujo gestionado.

### Ajustes

Los ajustes permiten revertir o corregir documentos aprobados compatibles con el flujo gestionado por el sistema.

- El reverso anula el documento y devuelve los días que correspondan según sus movimientos. En permisos, también se recalcula la acumulación de horas.
- La corrección anula el documento original y crea un reemplazo aprobado con los datos corregidos, después de validar y recalcular sus efectos.
- Se conserva el responsable, el motivo, el documento original, el reemplazo cuando existe y la información anterior y posterior al ajuste.

Estas operaciones utilizan `aprobaciones` y `descuentos_por_periodo`. No requieren tablas separadas de ajustes o reintegros.

Si alguna validación falla, la transacción se revierte para evitar cambios parciales.

### Históricos

El módulo permite registrar los saldos y minutos sobrantes anteriores al uso del sistema, a partir de información revisada por Talento Humano.

La apertura incluye los períodos, los días asignados, utilizados y disponibles, los minutos sobrantes, la fecha de corte, la referencia de la fuente y el responsable.

Primero se envían los datos a `/revision`. Si la revisión permite continuar, se confirma en `/apertura` incluyendo la `huella_revision` devuelta. Si los datos o el estado de la base cambian, puede ser necesario realizar una nueva revisión.

La apertura está pensada para empleados sin actividad previa registrada en el sistema. No es una importación general de solicitudes antiguas ni permite sobrescribir libremente una apertura existente.

Los datos de control se conservan en `saldos.apertura_historica`, sin crear otra tabla.

La conciliación compara la apertura y los movimientos posteriores con los saldos actuales. Informa diferencias; no las corrige automáticamente.

## Responsables e integración con Core

La tabla `vacaciones.responsables_talento_humano` controla la habilitación local para las operaciones de Talento Humano.

Esta habilitación no autentica a quien realiza la petición. La integración de identidad, sesión, roles y permisos corresponde a Core.

La API registra la aprobación final de Talento Humano. El circuito de firmas previas no está implementado como un flujo de tres aprobadores dentro de esta versión.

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