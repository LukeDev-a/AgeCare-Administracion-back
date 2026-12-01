# Solicitudes de cuidado y vínculo visible en consola

Implementado el 30 de noviembre de 2026 por autorización del usuario. El familiar responsable solicita la participación de una cuidadora; solo la cuenta asociada al perfil destinatario puede aceptar o rechazar. La aceptación registra un vínculo en las tablas compartidas, no una contratación laboral, agenda, pago ni acceso a datos clínicos reales.

## Recorrido de presentación

1. Tener una cuenta de familiar con una ficha creada desde la app y una cuenta de cuidadora con su perfil profesional aprobado desde la consola. Los perfiles precargados sin cuenta asociada siguen visibles, pero indican que todavía no reciben solicitudes. No se enlazan a cuentas por coincidencia de nombre o correo.
2. En la cuenta del familiar, abrir **Más → Marketplace de cuidado → Cuidadoras → perfil → Solicitar cuidado**.
3. Elegir una ficha en la que sea **Familiar responsable**, escribir un mensaje de 5–1000 caracteres y confirmar el envío. La confirmación explica que se comparte el nombre del adulto mayor y el mensaje. Evitar información médica o personal innecesaria.
4. Abrir **Más → Solicitudes de cuidado** para consultar el envío pendiente. No se crea aún ningún vínculo.
5. Cerrar sesión y entrar con la cuenta de la cuidadora. En **Más → Solicitudes de cuidado** se ve la solicitud recibida, el familiar, la persona cuidada y el mensaje. El perfil profesional aprobado también ofrece acceso a estas solicitudes.
6. Pulsar **Aceptar** o **Rechazar** y confirmar. Al aceptar se añade AppMembership con role=caregiver e is_owner=false para la misma AppPatient. El vínculo del familiar permanece. Rechazar conserva el historial sin añadir membresía.
7. En Inicio, actualizar el círculo: la cuidadora ve solo sus fichas vinculadas, con su relación Cuidadora. El familiar ve a la cuidadora en el círculo de la ficha seleccionada, sin vincularla a sus otros adultos mayores. La actualización no requiere registrar otra cuenta ni volver a crear la ficha.
8. En la consola, abrir **Cuentas y adultos mayores**, actualizar y consultar tanto la cuenta de la cuidadora como el detalle del adulto mayor. Se utilizan las consultas administrativas existentes: muestran el mismo vínculo, el rol Cuidadora y el familiar conservado. La consola no recibe una nueva cola de solicitudes para decidirlas; la decisión corresponde a la cuidadora.

Para una demostración secuencial se puede cerrar sesión entre los pasos. No hay envío de correo ni notificaciones push: las solicitudes y sus resultados se consultan y actualizan dentro de la app.

## Persistencia y autorización

Migración0027 aditiva: care_requests contiene UUID, paciente, perfil destinatario, cuenta solicitante, mensaje, estado, versión y fechas. GET/POST `/api/v1/app-preview/care-requests` y PATCH `/{request_id}` heredan las restricciones locales del recorrido y sesión propia. La consulta solo devuelve solicitudes enviadas por esa cuenta o dirigidas al perfil asociado a ella. No incluye correos, certificados ni notas administrativas.

El servidor verifica que quien envía sea Familiar/owner de esa ficha, que ambas cuentas estén habilitadas y que el perfil esté aprobado y verificado. No admite solicitudes a sí mismo, a perfiles sin cuenta, duplicados pendientes ni suplantación del solicitante. UUID de solicitud por cuenta hace idempotentes los reintentos; cambiar el contenido con el mismo identificador se rechaza. Después de un rechazo se puede iniciar otra solicitud desde un formulario nuevo.

La aceptación vuelve a comprobar titular del perfil, estado aprobado, confirmación, versión y responsabilidad del familiar. No sustituye un rol existente: si ya hay membresía con otro rol, rechaza la operación. Reintentos de una decisión ya registrada con el mismo resultado no duplican vínculos; intentar cambiar una decisión final devuelve conflicto. Solicitud, membresía y auditoría forman una transacción. Los locks del escenario serializan envíos y decisiones en PostgreSQL.

GET patients entrega integrantes de los círculos a los que pertenece la cuenta, con nombre y rol. Solo el Familiar responsable recibe los datos de invitación de acceso de su ficha; una cuidadora no recibe el correo o destino de esas invitaciones y no puede habilitar el acceso del adulto. Los datos clínicos de ejemplo continúan marcados como simulados; no se conectaron servicios clínicos.

Una cuidadora aceptada conserva cuenta, certificados y planes anteriores. No se generan pacientes, cuentas, pagos, beneficios ni actividades ficticias. La clasificación analítica puede pasar de Familiar a Cuidadora para cuentas registradas desde la app, preservando UUID y observaciones técnicas de acceso. Las guardias sobre fuentes precargadas, fechas y sesiones sintéticas se mantienen; el cambio se revierte si falla la aceptación.

Suspender el perfil impide nuevas aceptaciones y lo oculta del marketplace; este flujo no elimina vínculos previamente aceptados. Cancelar una solicitud, finalizar un vínculo o reemplazar roles requiere una ampliación explícita.

## Evidencia

- 46 pruebas backend correctas: autorización, aislamiento entre fichas/cuentas, confirmación, versión, reintentos, rechazo sin vínculo, suspensión y conflictos de rol. Incluyen las rutas reales de consulta administrativa de cuenta y paciente, coherencia analítica y rollback si falla la auditoría.
- 19 pruebas Flutter correctas: selección de ficha propia, confirmación de envío/decisión, estados e integración previa de certificados/catálogos/vitales. Análisis dirigido sin errores ni advertencias, solo avisos informativos existentes. Build web correcto.
- PostgreSQL temporal: migración y dos envíos/aceptaciones simultáneas con una sola solicitud y membresía; fichas conservadas. Base temporal retirada.
- Local migrado0026→0027 con respaldo cifrado `backups/care-requests-before-20261130T140112Z.enc`. Filas previas de siete tablas (cuentas, fichas, vínculos, suscripciones, cobros, cuidadoras y certificados) conservadas. API200, catálogo/CORS8080 correctos y consultas sin sesión401.
- DBML regenerado:51tablas/505columnas/29FK.

Las pruebas funcionales usaron datos ficticios en SQLite y PostgreSQL aislados; no enviaron solicitudes con las cuentas del usuario ni añadieron vínculos a la base habitual. Neon permanece en0025: aplicar0026/0027 por separado antes de publicar el backend actualizado. No se desplegó Render/Vercel ni se modificaron claves.
