# Tickets por correo: recepción manual y envío desde la consola

Actualización1dic2026: se retira Correo recibido del selector visible de conversación por petición del usuario. Permanecen Respuesta pública y Nota interna y el envío opcional de respuestas por correo. El historial de transcripciones ya guardadas se conserva; los contratos anteriores no se eliminan como efecto de retirar el control. Encuesta compartida app/correo descrita en [encuestas-soporte.md](encuestas-soporte.md).

Implementado en local el 30 de noviembre de 2026. El correo recibido se registra por el personal; no existe lectura automática del buzón ni integración de Gmail/IMAP.

## Recorrido

1. El usuario escribe al buzón de soporte que atiende el equipo. El personal revisa el correo y crea el ticket con canal **Correo** y el correo de quien solicita ayuda. Si existe una cuenta del directorio, queda vinculada; no volver a crear el ticket si ya existe.
2. En **Tickets de soporte → detalle → Conversación**, seleccionar **Respuesta pública**, escribir y revisar el destinatario mostrado. **Enviar también por correo** aparece marcado inicialmente para un ticket cuyo canal es Correo; en otros canales se puede seleccionar expresamente. El botón **Guardar y enviar por correo** identifica la acción. Desmarcarlo guarda solo en el ticket.
3. El servidor guarda la respuesta y su auditoría antes de intentar la entrega. Cada mensaje muestra su estado: pendiente, enviado al proveedor, fallido, sin configuración o bloqueado. Sent significa aceptación por el proveedor, no recepción ni lectura garantizadas. Un fallo no elimina la respuesta ni requiere guardarla nuevamente.
4. Para un fallo o bloqueo corregible, pulsar **Reintentar correo**, comprobar el buzón y destinatario y confirmar. Se reutiliza el mismo mensaje; no se crea otra respuesta. Si el envío está confirmado, no se repite. Un resultado incierto tras una caída se muestra como en curso/pendiente de comprobación y no se repite automáticamente.
5. Cuando el usuario contesta por email, el personal abre ese mismo ticket y selecciona **Correo recibido**. Copia solo el texto necesario, sin firmas o datos innecesarios, y pulsa **Registrar correo recibido**. La acción confirma que el texto fue recibido del solicitante. No envía ningún mensaje.
6. La conversación muestra al solicitante como autor del texto y al agente como quien lo registró. Si el ticket estaba esperando información o resuelto, pasa a En atención y cancela una encuesta pendiente. No altera primera respuesta del equipo. Un ticket cerrado conserva lectura pero no admite nuevos mensajes.
7. Si está vinculado a una cuenta, el usuario puede consultar también estos mensajes en **Ayuda y soporte** de la app. Las notas internas no se entregan por email ni a la app. Después de resolver, la encuesta conserva su envío separado.

La dirección Reply-To utiliza el remitente de soporte ya configurado. El asunto conserva el número del ticket para identificar las respuestas recibidas. El agrupamiento en el cliente de correo no sustituye el registro manual en el ticket. El proveedor Brevo admite Reply-To mediante `replyTo`, según su [documentación oficial](https://developers.brevo.com/reference/send-transac-email); el transporte compartido lo preserva sin modificar los correos anteriores que no lo usan.

## Persistencia y autorización

La migración aditiva **0029** agrega siete columnas a support_ticket_replies: source, recorded_by_name, mail_delivery_status, mail_payload_encrypted, mail_attempts, mail_message_id y mail_attempted_at. Los mensajes previos reciben source=legacy y mail_delivery_status=not_requested, sin atribuirles retrospectivamente un envío u origen que no se registró. Conserva UUID, autores, cuerpos y fechas.

Se reutiliza POST `/api/v1/admin/support/tickets/{id}/replies` para guardar o reintentar y GET de conversación para consultar el estado. No se añaden rutas, buzones, credenciales ni trabajadores de correo. Admin/Soporte autorizados pueden registrar y enviar; Analista/Editor/Moderador y sesiones de app no pueden solicitar esos envíos ni registrar correos como personal.

Una sesión móvil continúa usando su DTO estricto de mensaje propio. En la proyección móvil no se exponen la carga cifrada, intentos de entrega, ID del proveedor ni responsable de la transcripción. El origen email y el autor solicitante se conservan como datos de conversación pública; la consola distingue al agente registrador.

Para enviar o registrar correo recibido, el cuerpo administrativo exige request_id y confirmación, además del texto y tipo. El UUID de cuenta administrativa/ticket/intento hace idempotente el guardado. Cambiar el contenido de un intento ya guardado se rechaza. El reintento exige mensaje del mismo ticket y confirmación separada. Solo se envían mensajes públicos de autor administrativo/origen consola; nunca notas internas, mensajes del usuario o transcripciones entrantes.

La preparación y la entrega reutilizan las protecciones de destinatarios de encuestas: ejemplos precargados sin AppPreviewAccess bloqueados; cuentas registradas deben estar habilitadas y conservar el correo del ticket; destinatarios externos deben provenir del ticket creado expresamente por el personal. Se vuelve a comprobar antes de enviar. El payload temporal está cifrado con la clave estable existente y se elimina al confirmar el envío o cancelar; un fallo conserva el mensaje y permite reintento explícito. No hay envíos retroactivos, worker nuevo ni liberación de otras colas.

La entrega reclama el mensaje y confirma el estado sending antes de comunicarse con el proveedor. Un reinicio después de esa marca requiere comprobar el resultado; no garantiza entrega exactamente una vez ante fallos externos ambiguos. El reintento de un fallo muestra advertencia para revisar el buzón antes de repetir. No se incluyen notas internas, descripción original del ticket ni conversación anterior en el correo: solo esa respuesta pública y su referencia de ticket.

Auditoría registra creación/transcripción, reintento y resultado sin cuerpo, destinatario, carga cifrada o secretos. Transcribir un correo es una acción de la consola, aunque el autor del mensaje sea el solicitante. Las respuestas originales recibidas en el buzón son responsabilidad del personal; el sistema no verifica automáticamente al remitente de la transcripción.

## Evidencia y entorno

- Pruebas backend dirigidas de envío simulado, bloqueo de notas, permisos, reintentos sin duplicados, privacidad móvil, identidad del registrador y transporte Reply-To correctas. Regresiones de app, encuestas, auditoría y transporte Brevo correctas (59 pruebas en el último conjunto).
- React:18pruebas dirigidas correctas, incluidas transcripción sin envío y reintento confirmado; build/lint correctos.
- PostgreSQL temporal:0029 preserva un mensaje previo; dos guardados simultáneos crean una sola respuesta y un solo correo simulado. Transcripción manual conserva autor y responsable. Base temporal retirada.
- Local **0028→0029** con respaldo cifrado `backups/ticket-mail-before-20261130T214120Z.enc`. Comparación de todas las filas anteriores de doce tablas, incluidos tickets, mensajes, encuestas y auditoría, sin diferencias. API responde200 y correo general permanece apagado.
- DBML actualizado:51tablas,515columnas,29FK.

No se enviaron correos reales durante las pruebas ni se accedió al buzón. No se crearon mensajes de ejemplo en la base habitual. Neon permanece en0025; aplicar0026–0029 por separado antes de publicar el backend. Esta entrega no despliega Render/Vercel ni cambia la configuración del buzón.
