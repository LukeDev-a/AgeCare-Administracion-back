# Cuenta y plan desde la app local

## Corrección de colisión de correo — 27nov2026

La aceptación de invitación fallaba con500 GROWTH_EXISTING_BATCH_CONFLICT al refrescar analítica: un correo del primer lote diario ya pertenecía a otra cuenta. Flutter mostraba error genérico de Internet. El generador conserva el registro previo y el nombre de la nueva identidad, pero desambigua su correo con fecha/posición/intento; conflictos de UUID siguen rechazándose con rollback. El cliente local ahora indica fallo de comunicación con la API sin atribuirlo a Internet.30backend y10Flutter correctos. API local actualizada; cursor avanzó al27nov, lote26nov recuperado20cuentas/4planes/4cobros. Respaldo elder-access-before-20261127T035038Z.json; comparación de TODAS las filas previas en cinco tablas confirma que quedaron intactas. Invitación enviada conserva accepted_at vacío para reintento por usuario; no se manejó su contraseña/token ni se envió otro correo. Sin migración nueva ni Neon.

## Acceso del adulto mayor mediante invitación — 27 de noviembre de 2026

El familiar responsable abre Inicio y pulsa **Habilitar acceso** en una ficha existente. Introduce un correo diferente del suyo y confirma el envío. El mensaje contiene un enlace de un solo uso que vence a las 48 horas. En esta presentación local se debe abrir en el mismo computador donde funciona AgeCare, con la API y la app encendidas.

Al abrir el enlace, el destinatario establece y confirma su contraseña. Solo entonces se crean su cuenta independiente y el vínculo Adulto mayor a la misma ficha. El vínculo Familiar y su responsabilidad se conservan. No se duplica el adulto mayor, no se hereda el plan del familiar y no se crea una suscripción ni un cobro. La pantalla de inicio del adulto muestra su ficha, noticias y juegos; no presenta datos clínicos de ejemplo como si fueran suyos. Después de activar se inicia sesión expresamente con el correo del adulto, sin reemplazar automáticamente la sesión del familiar.

La ficha informa si la invitación está en cola, enviada, vencida o si el acceso ya está habilitado. Una nueva invitación invalida la anterior; se aplican límites de reenvío. Los correos ya asociados a otra cuenta se rechazan: este flujo no enlaza cuentas existentes ni las toma por conocer su correo.

La migración aditiva0025 incorpora app_preview_invitations. Guarda hash del token, vigencia y cola cifrada; limpia el contenido de envío al completarse y nunca devuelve el enlace en la respuesta al familiar. La clave de cifrado existente debe conservarse. Un trabajador exclusivo procesa esta tabla; los trabajadores generales de correo y Gemini permanecen apagados. Las rutas POST patients/{id}/access, invitations/inspect e invitations/accept están limitadas al recorrido local app-preview. La autorización del familiar, confirmación, expiración, uso único, transacción e idempotencia se comprueban en backend. El token se retira de la dirección del navegador tras leerlo.

Validación:29 pruebas backend dirigidas y10Flutter correctas, análisis sin errores y web compilada. PostgreSQL aislado comprobó solicitudes simultáneas con una sola cuenta nueva para la misma ficha y dos vínculos conservados; base temporal retirada. Local migrado a0025, con respaldo elder-access-before-20261127T025943Z.json; las huellas de las cinco tablas de directorio y pagos permanecieron iguales. Configuración de envío comprobada sin enviar mensajes. La recepción real del correo queda para la prueba iniciada por el usuario con un destinatario elegido; no se ha enviado correo de prueba ni se ha tocado Neon.

Esta ampliación sustituye las notas anteriores que dejaban las invitaciones pendientes. No constituye autenticación móvil de producción ni autoriza activar el recorrido local fuera del entorno de presentación.

## Adulto mayor sin cuenta: flujo incorporado el 26 de noviembre

Desde una cuenta creada en el recorrido local, **Inicio → Agregar adulto mayor** permite guardar solo el nombre de la persona cuidada. La relación está fijada en **Familiar**; no se solicitan parentesco, correo, contraseña, nacimiento ni datos clínicos. Se crea una fila en `app_patients` y otra en `app_memberships` con `role=family` e `is_owner=true`, asociada a la cuenta que inició sesión. No se crea un `app_account`, acceso, suscripción ni cobro para el adulto mayor.

El inicio muestra el círculo propio con las fichas y la relación Familiar. El menú de estas cuentas queda en Inicio, Mi plan y Más; conserva juegos/noticias/productos y evita presentar pantallas clínicas de ejemplo como si fueran mediciones de la persona recién agregada. El acceso mock anterior conserva sus vistas.

Para comprobarlo:

1. Entrar con la cuenta creada desde la app y abrir **Inicio**.
2. Pulsar **Agregar adulto mayor**, escribir su nombre y guardar.
3. Volver al círculo: aparece su ficha con **Tu relación: Familiar** y **Ficha sin cuenta de acceso**.
4. En la consola, actualizar Adultos mayores para ver la ficha; en la cuenta del familiar, consultar sus vínculos y roles.
5. Cerrar sesión y volver a entrar: la ficha y el vínculo se conservan.

GET/POST `/api/v1/app-preview/patients` heredan las restricciones locales y exigen la sesión propia. GET filtra por membresía del solicitante; POST no admite rol, usuario, correo, credenciales ni identificador de una persona existente. Nombre compartido entre cuentas no genera una asociación automática. Asociarse a una ficha existente queda para un flujo posterior de invitaciones.

El formulario conserva un identificador de solicitud entre reintentos. El backend crea ficha/vínculo/auditoría juntos y devuelve la misma ficha al repetir esa solicitud; si cambia el nombre con el mismo identificador, rechaza el conflicto. También rechaza un nombre que ya figure en el círculo propio, sin buscar coincidencias en círculos ajenos. Auditoría: `app_preview.patient_create`, sin atribuir la acción a personal administrativo.

Se reutilizan las tablas existentes: **sin migración nueva, head0024 y DBML48/468/21 conservados**. Validación de esta ampliación:18pruebas backend de recorrido/embudo,56de directorio/permisos/calendario y8Flutter correctas; análisis dirigido sin errores y buildweb correcto. PostgreSQL temporal comprobó dos creaciones concurrentes con una sola ficha y un vínculo Familiar; la base se retiró. Navegador local verificado con una sesión existente: inicio del círculo propio, tres pestañas y formulario con solo nombre/relación Familiar, dejado sin completar para el usuario. No se crearon personas en la base habitual para estas pruebas, ni se modificaron cuentas/pagos previos, Neon, correo o Gemini.

Implementado el 26 de noviembre de 2026 para presentar el recorrido entre Flutter y la consola. El usuario autorizó ambos pasos: crear cuenta y elegir un plan, sin ejecutar un pago real. La integración anterior de juegos, noticias y productos se conserva.

## Cómo probarlo

1. Abrir la app en `http://localhost:8080` y cerrar la sesión de ejemplo si está abierta.
2. Pulsar **Crear cuenta**. Introducir nombre, un correo nuevo y una contraseña de 8–128 caracteres con letras y números. El registro directo no envía correo de confirmación. El acceso de un adulto a una ficha existente utiliza la invitación descrita arriba.
3. En la consola local, abrir **Cuentas de la aplicación** y buscar ese correo. La cuenta ya está en `app_accounts` con su UUID; no se crea automáticamente un adulto mayor ni un vínculo de cuidado.
4. En la app, abrir **Más → Mi plan** o pulsar **Ver mi plan** en la bienvenida. Se leen Dorado, Platino y Proveedor con las tarifas actuales de `plan_prices`.
5. Elegir un plan y confirmar. El aviso aclara que en esta presentación no se realiza un cobro real. Se guarda una suscripción de 30 días y un cobro inicial aprobado de ejemplo, ambos asociados al mismo UUID.
6. Actualizar **Pagos y suscripciones** en la consola. Revisar cuenta, plan, importe y movimiento. Uso comercial y planes utilizan estos mismos registros financieros.
7. Recargar la app o cerrar sesión y volver a entrar con las credenciales recién creadas. **Mi plan** conserva precio, estado, fecha de término y referencia. El botón Actualizar vuelve a consultar el estado, incluidas las operaciones administrativas posteriores.

El acceso precargado `demo@agecare.app` se conserva en memoria y no recibe credenciales de directorio. En Mi plan pide crear una cuenta. Las cuentas ficticias anteriores tampoco reciben contraseña automáticamente. Usar un correo ya registrado devuelve conflicto; nunca se toma el control de una identidad solo por conocer su dirección.

## Alcance y persistencia

El contrato mínimo está aislado bajo `/api/v1/app-preview`: POST register/login/logout, GET me/plans, POST subscription y GET/POST patients. No se quitaron permisos a las rutas administrativas ni se reutilizan tokens del personal. La preferencia anterior de reutilizar rutas se mantiene para los catálogos; el registro y la elección de planes requerían operaciones que la API no tenía.

Estas rutas requieren entorno dev, `ADMIN_APP_PREVIEW_ENABLED=true`, directorio local habilitado y Host local. En navegador se valida además el Origin local autorizado. La bandera es false por defecto y se activa únicamente en `docker-compose.web-preview.yml`. Flutter usa `CONNECT_LOCAL_ACCOUNTS=true` junto a USE_MOCKS, sin cambiar los otros repositorios a una API clínica inexistente. El lanzador web incluye esa opción.

La migración **0024** añade `app_preview_access`, relacionada uno a uno con `app_accounts`. Guarda hash Argon2id de contraseña y hash SHA-256 de una sesión opaca de siete días. No guarda contraseña ni token en claro. Un nuevo login reemplaza la sesión anterior; logout la revoca. Cinco contraseñas incorrectas bloquean nuevos intentos durante diez minutos. La cuenta administrativa y su MFA no intervienen.

Este acceso de presentación no es la integración canónica de identidades de la plataforma móvil ni añade recuperación por correo. La desactivación del directorio conserva el alcance documentado en RF18: no se convierte aquí en revocación de sesiones móviles.

## Coherencia de datos

Las altas manuales son adicionales a las 20 cuentas/4 planes del calendario diario. No se borra ni sustituye el lote para mantener un porcentaje global del 20%; ese porcentaje corresponde a cada lote generado.

Registro y suscripción comparten los locks del escenario unificado. Cada cuenta puede tener una sola suscripción guardada; repetir la confirmación del mismo plan devuelve la existente sin otro cobro. Elegir otro plan cuando ya hay suscripción se rechaza en esta versión básica. Se valida confirmación, código de plan, precio positivo y versión vigente de tarifas antes de guardar.

Las nuevas cuentas conservan la fecha real del registro local. El embudo usa sus mismos UUID, la observación de acceso y el cobro guardado. Se registra una observación técnica mínima de acceso (1 segundo, sin atribuir uso de funcionalidades ni afirmar medición de duración de sesión). No se les generan sesiones sintéticas futuras ni pacientes del ejemplo anterior. Actividad por perfil y adopción siguen consolidándose por días cerrados; no se presentan como telemetría completa de la app.

El plan se muestra como estado de la cuenta; **no se inventaron beneficios ni se implementaron restricciones de acceso a funcionalidades de pago**. Tampoco se conectó Google Play, App Store, una pasarela o una renovación automática con cobro. Futuras ampliaciones requieren definir los beneficios y el flujo de pago.

Registro y elección se auditan como `app_preview.register` y `app_preview.subscribe`, sin contraseñas/tokens y sin atribuirlos a un administrador inexistente. Un fallo revierte la transacción; no se confirma un registro solo en memoria.

## Validación y estado local

- 52 pruebas backend dirigidas correctas antes del último ajuste para excluir actividad sintética de cuentas manuales; tras ese ajuste, 20 pruebas de registro, embudo y crecimiento repetidas correctas.
- 7 pruebas Flutter correctas: contrato local, confirmación/recarga del plan y catálogos existentes. Análisis dirigido sin errores; avisos de deprecaciones previas conservados. Build web correcto.
- PostgreSQL temporal verificó migración aditiva, conservación de una cuenta previa, registro concurrente único y dos confirmaciones con una sola suscripción/cobro. Base temporal retirada después.
- Migración local 0023→0024 aplicada con respaldo `backups/app-preview-before-20261127T004848561475Z.json`. Las cinco tablas de directorio/finanzas conservaron sus huellas: 32 cuentas, 32 suscripciones y 64 cobros. `app_preview_access` quedó vacía para que el usuario cree su propia cuenta.
- API y app web HTTP200; CORS localhost8080 autorizado; planes sin sesión devuelve401. Navegador comprobó Más→Mi plan→Crear cuenta y el formulario con ojo de contraseña. No se introdujeron contraseñas ni se crearon cuentas en la base habitual durante esa comprobación visual.

No se migró Neon, no hubo despliegue, envío de correo ni consumo de Gemini. Para publicar este código en otro entorno se debe aplicar 0024 primero; habilitar la presentación local no autoriza exponer sus operaciones en producción.
