# Encuestas de atención de soporte

## Misma encuesta en la app — 1 de diciembre de 2026

El solicitante con sesión local puede responder en Ayuda y soporte → detalle de su ticket → Responder encuesta. Usa la misma fila support_ticket_surveys, las mismas preguntas (satisfacción1–5, resolución Sí/Parcialmente/No y comentario opcional hasta1000) y el mismo plazo de14días que el enlace de correo. No exige entrega de correo exitosa: al resolver se prepara el registro y la disponibilidad móvil es independiente del estado de envío.

GET del detalle existente incorpora una proyección `survey` exclusiva del solicitante: estado available/answered/expired/unavailable, vencimiento y, si respondió, su propia valoración/resolución/comentario/fecha. No incluye token/hash/enlace, destinatario, payload ni estado de entrega del personal. El listado y las notas privadas conservan su separación.

POST `/api/v1/admin/support/tickets/{ticket_id}/survey` conserva la solicitud/reintento de correo del personal sin cuerpo. Con sesión de la app permite responder solo su propio ticket usando score/resolution/comment/expires_at; el vencimiento vincula la respuesta a la emisión leída y rechaza formularios anteriores a una reapertura/reemisión. Personal no puede responder por la persona y la app no puede solicitar correos. Se reutiliza la ruta, sin migración ni credenciales administrativas en Flutter.

App y correo usan la misma escritura condicional y orden de bloqueo ticket→encuesta. Responder desde un canal bloquea el otro, actualiza el mismo CSAT de consola/indicadores y elimina el material de envío pendiente. Reabrir invalida una encuesta pendiente; una respuesta existente se conserva. Flutter refresca el estado, confirma antes de enviar, conserva el formulario ante fallo y muestra el resultado también cuando se respondió por correo.

Conversación de la consola ofrece ahora solo Respuesta pública y Nota interna. Se retiró el selector Correo recibido; los mensajes históricos ya registrados por ese medio y su autor/registrador se conservan. El envío explícito de respuestas públicas por correo sigue disponible.

Validación:67 pruebas backend de encuestas/soporte/correo/roles,227 React completas y58 Flutter con las banderas locales correctas. PostgreSQL temporal comprobó concurrencia app/correo y app/app: un éxito y un rechazo, una fila y un evento de respuesta; base retirada. Transporte simulado, sin correos ni Gemini reales. Build React y lint de TicketDetail correctos. La ejecución habitual del backend no se reinicia como parte de estas pruebas: reconstruir en la copia usada para incorporar el cambio.

Ampliación autorizada el 24 de noviembre de 2026. Reincorpora satisfacción del ticket, anteriormente excluida. No sustituye las respuestas públicas ni las notas internas del personal.

## Corrección de destinatarios y envío selectivo — 30nov2026

app_accounts ahora contiene tanto ejemplos precargados como cuentas creadas/activadas desde la app. La protección consulta AppPreviewAccess: una cuenta sin acceso propio sigue bloqueada como demo_recipient; una cuenta con acceso puede recibir la encuesta si está activa y su correo coincide con el del ticket. Cuenta desactivada o correo diferente produce recipient_unavailable. Se valida al preparar y nuevamente antes de enviar; no se enlazan personas por coincidencia de nombre/correo. Las sesiones pueden estar cerradas o vencidas: la existencia del acceso acredita el recorrido de registro, no exige que el usuario esté conectado para recibir correo.

El botón Enviar encuesta permite recuperar estados demo_recipient/recipient_unavailable y encuestas pendientes, sin modificar los tickets previos. POST survey confirma cola/auditoría antes de realizar un intento selectivo con ticket_id y destinatario exactos; devuelve el estado actualizado. No activa el worker general ni consume otras encuestas en cola. Repetir sobre una encuesta enviada no duplica el correo. La resolución automática conserva la preparación; con worker apagado el envío lo inicia el personal con ese botón. Se conserva el límite de reintentos/espera y sent solo acredita aceptación del proveedor.

49pruebas backend de encuestas/soporte y16React dirigidas correctas, incluidos recuperación del bloqueo, identidad precargada protegida, comprobación antes del envío, solo ticket elegido y respuesta única. Transporte simulado en todas las pruebas; no se enviaron correos reales. API local actualizada sin migración ni modificación de encuestas bloqueadas; el personal reintenta desde la consola. No Neon ni cambios de variables/clave de cifrado.

Las reglas de esta sección sustituyen las referencias históricas inferiores que consideraban ficticia cualquier app_account y que exigían habilitar el worker general para un envío puntual.

## Flujo

Al pasar un ticket a Resuelto se prepara una encuesta y un correo para su solicitante, en la misma transacción. Resolver no espera al proveedor de correo. El enlace lleva a `/encuesta-soporte#token=…`, sin inicio de sesión administrativo. El formulario retira el fragmento de la barra de dirección; el token solo se mantiene en memoria y se envía en el cuerpo de peticiones POST.

| Pregunta | Validación |
|---|---|
| ¿Qué tan satisfecho quedaste con la atención? | Entero obligatorio de 1 a 5, de Muy insatisfecho a Muy satisfecho. |
| ¿Se resolvió tu solicitud? | Obligatorio: Sí, Parcialmente o No. |
| ¿Qué podríamos mejorar? | Opcional, máximo 1.000 caracteres; texto plano. |

El enlace dura 14 días desde su emisión y admite una respuesta por ticket. Una reapertura invalida la encuesta pendiente y cancela su correo; una nueva resolución emite un enlace nuevo si no hay respuesta. Cerrar un ticket resuelto conserva el enlace vigente. Las respuestas recibidas se conservan al reabrir y no se reemplazan ni se vuelven a solicitar. Los enlaces vencidos/inválidos no muestran datos del solicitante ni la conversación.

## Consulta en la consola

Tickets de soporte → Ver detalle → Encuesta. Admin y Soporte pueden preparar el envío cuando no se solicitó, no se configuró, falló, se canceló o venció. Los roles con lectura del ticket, incluido Analista, pueden consultar nota, resolución declarada, comentario y fecha; no editar ni borrar la respuesta. Actualizar encuesta consulta el estado conservando cambios de gestión pendientes. El indicador CSAT existente usa `support_tickets.csat_score`; la respuesta nueva se incorpora a los tickets resueltos en los últimos 30 días según el criterio existente. Las valoraciones históricas se conservan y no se inventan su fecha ni resolución declarada.

## Correo y datos ficticios

Se reutilizan `ADMIN_FRONTEND_URL`, la configuración SMTP/Brevo, `ADMIN_ENCRYPTION_KEY` estable y `ADMIN_MAIL_WORKER_ENABLED`. No se necesita otra clave ni proveedor. Cola con cinco intentos y espera progresiva. `sent` significa aceptación por el proveedor, no lectura ni entrega garantizada. Un fallo de configuración conserva el ticket resuelto y permite reintentar desde Encuesta. Abrir o inspeccionar un enlace no consume la respuesta; las vistas previas del correo tampoco la envían.

Los destinatarios vinculados a `app_accounts` pertenecen al directorio ficticio del proyecto y no autorizan correos: se registra `demo_recipient` sin encolar un mensaje. Para probar correo con una persona real, usar un ticket con un correo autorizado que no sea una identidad ficticia. No se envían invitaciones retroactivas a tickets ni valoraciones existentes por aplicar la migración.

La API local conserva el modo de comprobación anterior: worker de correo apagado, igual que Gemini y los procesos sintéticos. Por tanto, un correo nuevo autorizado queda en cola hasta habilitar deliberadamente el worker. Las pruebas usaron transporte simulado; no se enviaron mensajes reales ni se cambió Neon.

El 25 de noviembre se autorizó y envió puntualmente la encuesta del ticket #1485 a la dirección proporcionada por el usuario. Brevo aceptó el mensaje (`sent`); no se ha acreditado lectura ni respuesta. La otra encuesta (#1458) permanece en cola. El worker general sigue apagado. Para una prueba autorizada sin liberar otras colas existe `python -m scripts.send_ticket_survey --ticket-number NUMERO --recipient CORREO`: comprueba coincidencia sin enviar; `--send` entrega únicamente esa encuesta. La entrega también vuelve a comprobar que no sea una identidad ficticia.20 pruebas dirigidas de encuestas correctas, incluida entrega selectiva y destinatario diferente sin envío. No poner enlaces ni tokens en salidas/documentación.

## Contratos y persistencia

- `POST /api/v1/admin/support/surveys/inspect`: token público en cuerpo; devuelve solo correlativo, vencimiento y si ya fue respondida.
- `POST /api/v1/admin/support/surveys/answer`: token, score, resolution y comment. Valida en servidor; guardado atómico. Dos respuestas simultáneas: una se guarda y la otra recibe 409.
- `POST /api/v1/admin/support/tickets/{id}/survey`: admin/support; prepara o reintenta. No devuelve el enlace ni el token y no duplica una invitación vigente en cola/enviada.
- El detalle existente del ticket incorpora `survey` y amplía `csat` con fecha/resolución. No hay ruta de edición de la respuesta.

Migración **0023** añade `support_ticket_surveys`, una fila única por ticket, hash único del token, vencimiento, revocación, fecha de respuesta, resolución declarada y estado/cola cifrada del correo. Nota/comentario se guardan en los campos CSAT existentes. Solo se conserva el hash del token fuera del payload cifrado; este se elimina al enviar, cancelar, agotar intentos o recibir la respuesta. No registrar enlaces, payloads ni comentarios en logs.

Auditoría: `ticket.survey_request` registra la preparación y el estado de envío; `ticket.survey_answer` registra nota, resolución y fecha, sin comentario ni token. Una respuesta pública no tiene actor administrativo autenticado y no debe atribuirse al agente que cerró el ticket.

## Validación y despliegue

Pruebas HTTP aisladas: permisos, respuesta única, límites, invalidez/vencimiento, reapertura, reintentos, correo no configurado, identidades ficticias, privacidad y conservación de valoraciones anteriores. PostgreSQL temporal comprobó 0022→0023 con un registro histórico conservado y dos respuestas simultáneas 200/409. La base temporal se cerró al finalizar. La cadena histórica completa desde base vacía presenta un conflicto previo en 0017 (0001 importa metadata actual); no se modificó ese historial. La validación de 0023 partió de una estructura 0022 equivalente, sin alterar bases existentes.

0023 aplicada a la base local por el arranque habitual seguro, sin seed; API health 200. En Neon sigue pendiente aplicar 0023 como propietario y otorgar permisos de la nueva tabla al usuario runtime antes del despliegue del backend. No publicar frontend y backend contra esquemas diferentes. Configurar `ADMIN_FRONTEND_URL` con la dirección accesible por quien responderá; localhost solo funciona en ese computador.
