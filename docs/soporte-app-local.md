# Ayuda y soporte desde la app local

Actualización1dic2026: el detalle incluye la encuesta propia y permite responder la misma del correo por el POST survey existente, sin exponer tokens ni permisos de personal. Ver [encuestas-soporte.md](encuestas-soporte.md). Esto sustituye únicamente la exclusión anterior de encuesta móvil: las notas internas, contexto, asignación y datos de envío siguen privados.

Implementado el 30 de noviembre de 2026 para conectar las solicitudes del usuario con la consola. No requiere migración ni tablas nuevas: utiliza support_tickets, support_ticket_replies y la auditoría existentes.

## Conversación bidireccional — ampliación del 30nov2026

El usuario puede responder en el mismo ticket mediante Escribe tu respuesta → Enviar respuesta. El servidor conserva autor user/identidad propia y mensaje público. Los reintentos del mismo mensaje no duplican filas. Una respuesta en waiting_user o resolved devuelve el ticket a in_progress; al reabrir se limpia resolved_at y se revoca la encuesta pendiente sin borrar valoraciones anteriores. Closed rechaza mensajes nuevos; la app conserva el borrador ante fallo y explica que debe crearse otra solicitud. Los reintentos de un mensaje ya confirmado pueden recuperar su resultado incluso si posteriormente se cerró el ticket. Las notas internas siguen reservadas al personal.

Se amplía POST /tickets/{id}/replies existente con un DTO móvil estricto (body/request_id), autorización por solicitante y lock de ticket compartido con edición administrativa. No cambia primera respuesta de soporte al escribir el usuario. Fecha de actualización, reapertura/encuesta, mensaje y auditoría se confirman juntos. Mensajes se muestran como Tú en app y Mensaje del solicitante en consola, sin registrar su texto en auditoría. Las condiciones anteriores de solo lectura quedan sustituidas para este POST; agentes/resúmenes/PATCH y notas internas continúan exclusivamente administrativos.

Validación de esta ampliación:75pruebas backend,7Flutter y15React correctas; análisis Flutter sin errores/advertencias (deprecación informativa de Material), build/lintReact correctos. PGtemporal probó dos respuestas simultáneas con un solo mensaje, con privacidad de notas y base temporal retirada. API local actualizada sin migración; no datos de prueba en base habitual ni envíos de correo.

## Recorrido de presentación

1. Entrar en la app web local con una cuenta registrada desde ese recorrido. Abrir **Más → Ayuda y soporte → Solicitar ayuda**.
2. Completar asunto (5–160 caracteres), categoría y descripción (1–8000), revisar y confirmar. La identidad se obtiene de la sesión; no hay un campo para elegir correo ajeno. El servidor fija canal App, prioridad Media y estado Abierto. El mismo intento se puede repetir sin duplicar tickets.
3. En la consola, entrar como Administrador o Soporte y abrir **Tickets de soporte → Actualizar**. El nuevo ticket conserva el mismo número y está vinculado a la cuenta solicitante.
4. Abrirlo y guardar una **respuesta pública**. Para información del equipo se puede guardar una nota interna, que no se entrega al usuario. Cambiar el estado sigue siendo una operación administrativa separada.
5. Volver a **Ayuda y soporte** en la app, abrir el ticket y pulsar **Actualizar conversación**. Se muestran el estado vigente y las respuestas públicas. El listado y la conversación tienen paginación; el total de respuestas excluye las notas internas.

Este alcance permite crear solicitudes y continuar su conversación con el equipo. No incorpora adjuntos, push o correos automáticos de conversación. La consulta se actualiza mediante los botones visibles, sin prometer avisos en tiempo real.

## Canal de origen y correo

El formulario de consola conserva **Consola, Teléfono, Correo y Aplicación**. Estos valores indican cómo llegó la solicitud, no activan una integración externa ni envían mensajes.

Si el usuario escribió al correo de soporte, el personal registra el ticket en la consola con canal **Correo** y el correo del solicitante. Si coincide con una cuenta del directorio, el ticket queda vinculado a su UUID y esa persona también puede consultarlo desde la app. Sin cuenta coincidente se mantiene la confirmación de creación sin vínculo; ese ticket no aparece en la app ni se enlaza automáticamente si posteriormente se registra alguien con el mismo email. No se integró lectura de Gmail, IMAP ni importación automática de mensajes. No se envía ningún correo al crear el ticket.

Los tickets creados desde la app llegan automáticamente al mismo módulo; el personal no debe registrarlos otra vez manualmente.

## Rutas y privacidad

Se reutilizan GET/POST `/api/v1/admin/support/tickets`, GET `/{ticket_id}` y GET/POST `/{ticket_id}/replies`. No se añadieron rutas. La dependencia de estos cinco accesos distingue el JWT administrativo de la sesión opaca local, sin intercambiar credenciales ni conceder permisos de personal a la app. El acceso móvil solo se habilita en entorno dev, con los flags existentes de app/directorio y Host/Origin locales autorizados. Credenciales administrativas inválidas no pasan a modo público; los permisos/MFA administrativos permanecen.

Cada consulta móvil filtra por requester_user_id de la sesión y comprueba cuenta habilitada. No utiliza el correo ni el número de ticket como prueba de propiedad. Un ticket ajeno devuelve404 tanto por UUID como por número; los filtros no amplían el conjunto propio. Las respuestas móviles tienen una proyección específica sin contexto interno, asignación/UUID del personal, prioridad administrativa ni estado de encuestas/tokens. Las respuestas de conversación se filtran por internal=false antes de contar y paginar.

La app no puede cambiar identidad, canal, prioridad, estado o asignación; tampoco crear notas internas o respuestas del personal ni consultar agentes, resúmenes o datos de otras cuentas. El ID del intento de creación y la cuenta generan un UUID determinista para reintentos. PostgreSQL serializa la numeración compartida entre app y personal. La creación y su auditoría se confirman antes de responder. Los eventos conservan origen Aplicación AgeCare/Consola de administración y responsable; no duplican cuerpos del mensaje en auditoría.

Una respuesta pública del personal mantiene la medición de primera respuesta existente. Las notas internas no cuentan como primera respuesta. La encuesta de soporte y los estados administrativos conservan su funcionamiento; no se habilitan trabajadores de correo como efecto lateral de esta integración.

## Comprobación

- Pruebas backend de creación propia, rechazo de campos privilegiados, idempotencia, aislamiento entre cuentas, paginación privada, vínculo por correo manual, cuenta desactivada y flags/origen local. Regresiones de roles, soporte, encuestas, indicadores y auditoría correctas.
- PostgreSQL temporal: dos intentos simultáneos generan un solo ticket; numeración compartida con un ticket de correo; notas internas excluidas. Base temporal retirada.
- Flutter: envío confirmado con la sesión de app, navegación al detalle y actualización de respuesta/estado correctos. Regresiones de cuentas y perfiles correctas. Análisis de las fuentes modificadas sin errores/advertencias; solo avisos informativos de Material del SDK.
- API local actualizada; esquema permanece0028. Sin tickets ni respuestas de prueba en la base habitual, sin SMTP/Gemini/Gmail, sin nuevas migraciones ni cambios de Neon/Render/Vercel.

Este recorrido sigue limitado a la presentación local. No publicar esas sesiones de desarrollo como autenticación móvil de producción.
