# Edición y retiro de trámites pendientes

## Contratos comparados

Los prefijos son `/api/v1/vacaciones` en el ZIP de Git y `/api/v2/vacaciones` en este paquete. Cada operación nueva devuelve HTTP 200 al confirmarse la transacción.

| Git v1 | Bloque 5 v2 | Actor y respuesta en v2 |
| --- | --- | --- |
| `PUT /solicitudes/detalle/{id_solicitud}` | `PUT /solicitudes/{id_solicitud}` | Titular o su TH asignado. Devuelve `SolicitudEditada`. |
| `PATCH /solicitudes/detalle/{id_solicitud}/cancelar` | `PATCH /solicitudes/{id_solicitud}/cancelar` | TH asignado. Devuelve `ResultadoSolicitud` con el detalle por tramo y fuente. |
| `PUT /permisos/detalle/{id_permiso}` | `PUT /permisos/{permiso}` | Titular o su TH asignado. Devuelve `PermisoEditado`. |
| `PATCH /permisos/detalle/{id_permiso}/cancelar` | `PATCH /permisos/{permiso}/cancelar` | TH asignado. Devuelve `Permiso` con la decisión y el efecto. |

Git recibía fechas, motivo y días opcionales para editar vacaciones. Para permisos recibía fecha, horas de inicio y fin, y motivo. Sus controladores de edición carecían de dependencia de identidad. Para cancelar exigía `id_solicitante`, `id_responsable`, motivo y referencia. Su servicio impedía resolver el documento propio y distinguía entre TH y Vicerrectorado Financiero según el rol del trabajador.

En v2 la identidad proviene de la dependencia existente. El titular se obtiene del expediente y TH de la asignación `responsables(solicitante, rol='TH', empleado)`. Para cancelar, TH registra una petición documentada del titular e identifica la autoridad de cada documento. La base verifica el paso `AUTORIZACION` de la ruta que quedó fijada al crear ese documento. El titular no puede autorizar ni registrar su propio retiro. La referencia deja constancia de la autorización revisada por TH. Esta operación no recoge una firma electrónica adicional.

## Entradas y salidas

- **Editar vacaciones.** `fecha_inicio`, `fecha_fin`, `motivo` y `documentos` son obligatorios. `permite_anticipo` vale `false` por defecto. `justificacion_plazo` y `cupo_redondeado_th` son opcionales. El último requiere TH asignado. En `documentos` se envía un formulario por clase calculada, con claves `VACACIONES` y/o `ANTICIPADAS`. Cada formulario declara `inicio`, `fin`, `dias`, `sha256` y, si corresponden, `fraccion_inicio` y `fraccion_fin` (por defecto 0 y 1). La respuesta incluye `sustituye`, el nuevo `id_solicitud`, las fechas por tramo, días, documentos, versiones, referencias de PDF y reservas por fuente.
- **Editar permiso.** `desde`, `hasta`, `motivo` y `sha256_formulario` son obligatorios. El permiso conserva empleado, modalidad y variante documental. La respuesta contiene `sustituye`, el nuevo `id_permiso`, documento, horario, minutos y estado del nuevo expediente. Un respaldo del expediente anterior sigue vinculado a la ausencia para la que se presentó.
- **Cancelar vacaciones o permiso.** El mismo modelo exige `id_solicitante`, `motivo`, `referencia` y `autorizaciones`, una lista con una entrada por documento, cada una con `id_documento` e `id_autoridad`. Estos IDs se consultan en el detalle y en los pasos del documento. El motivo, la referencia, el actor y la autoridad quedan en la resolución. La respuesta recupera el expediente cancelado. En vacaciones muestra los días liberados por fuente y en permisos los minutos originales, cero minutos pendientes y ningún cargo.
- **Errores.** 401 por falta de identidad, 403 por falta de atribución, 404 por ID inexistente o de otra clase, 409 por intervención, resolución, cierre o conflicto de reservas, autorización documental o formularios y 422 por entrada inválida, jornada inválida, PDF ausente o cruce entre vacaciones y permiso. El conflicto entre dos permisos usa el 409 del alta. Se conserva el 503 de v2 para dependencias indisponibles.

## Cuándo se admite la operación

Todos los documentos del expediente deben tener versión y figurar en `estado_documentos` con `decision_documental IS NULL` y `efecto='PENDIENTE'`. Se comprueban las intervenciones de **todas** sus versiones y los cierres del permiso. Una observación inicia el circuito documental de corrección existente. Una decisión en un solo tramo impide editar o retirar toda la petición, incluso si queda saldo reservado en el otro tramo.

Una edición registra `SUSTITUIDA` en cada documento anterior, libera sus reservas y crea la nueva petición enlazada mediante `solicitudes.sustituye`. El cliente utiliza el ID devuelto para la gestión posterior. El ID anterior conserva sus documentos, versiones y movimientos. Un retiro registra `CANCELADA` y `LIBERADO` por documento. Los movimientos históricos preservan período o crédito y fecha de goce. La liberación de reserva no genera un reintegro contable.

## Instalación de SQL 15

En una base con el Bloque 4 instalado, ejecutar **sql/15_v3_tramites_pendientes.sql** y desplegar esta versión del backend antes de habilitar las nuevas operaciones. En una base nueva, ejecutar el consolidado y luego SQL 15. Con un rol técnico distinto del propietario, concederle la ejecución de la operación nueva. Sustituir `rol_backend` por el rol real.

```sql
GRANT EXECUTE ON FUNCTION vacaciones_v3.retirar_pendiente(
    bigint, vacaciones_v3.clase, bigint, bigint, text, text, jsonb
) TO rol_backend;
```

SQL 15 amplía los resultados documentales con `SUSTITUIDA`, almacena `referencia_peticion` en `resoluciones` y comprueba al confirmar que cada edición tiene exactamente una sucesora de la misma clase y titular. La función comparte el bloqueo por empleado del alta y las decisiones documentales. El rol de aplicación opera sin permisos de escritura directa sobre efectos o resoluciones. Los triggers existentes del alta ejecutan el calendario, el reparto y la validación de PDFs iniciales por tramo. La aplicación comprueba los bytes de los PDFs y su desglose antes de confirmar. Un fallo restaura el estado anterior en la misma transacción. SQL 15 no modifica las funciones de alta ni reescribe saldos o resoluciones existentes.

## Reproducción de las pruebas

Desde la raíz del ZIP, instalar `requirements-dev.txt` y asignar `VACACIONES_TEST_DATABASE_URL` a una conexión `postgresql+asyncpg` de pruebas. El usuario de pruebas necesita crear bases y roles temporales.

```text
python -m pytest -q tests/test_pendientes_v3.py tests/test_postgresql_vacaciones_v3.py tests/test_provision_v3.py tests/test_calendario_v3.py tests/test_diagnostico.py tests/test_reglas_v2.py
```

Los ocho módulos históricos de pruebas de v1 importan `Base` desde el Core antiguo y fallan en la recolección global de pytest, también en el ZIP del Bloque 4.
