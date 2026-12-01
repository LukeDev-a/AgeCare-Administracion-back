# Perfil médico y vínculo con un adulto mayor

Implementado para la presentación local el 30 de noviembre de 2026. Médico es un perfil de la aplicación y un rol por círculo; no es un rol del personal de la consola.

## Recorrido

1. Crear una cuenta desde la app o entrar con una cuenta del recorrido local. Abrir **Más → Mi perfil de médico**.
2. Completar número de registro profesional, zona, especialidades e idiomas. Adjuntar uno a tres documentos PDF, PNG o JPG de hasta 1 MB y confirmar el envío. El nombre y correo proceden de la cuenta autenticada. La solicitud queda pendiente y todavía no crea vínculos.
3. En la consola, entrar como Administrador y abrir **Catálogos marketplace → Médicos**. Abrir el perfil, revisar su registro y descargar sus documentos privados.
4. Verificar cada documento con confirmación y motivo. La aprobación se confirma por separado cuando todos estén verificados. Se puede **Rechazar postulación** con motivo de 10–1000 caracteres antes de aprobar. La decisión requiere la versión vigente. Ante conflicto, cancelar la revisión, pulsar **Actualizar perfil** y revisar antes de confirmar otra vez. El motivo de rechazo/suspensión es visible al titular; las notas internas no.
5. En la app actualizar el estado. Solo los perfiles aprobados y verificados de cuentas habilitadas aparecen en **Marketplace de cuidado → Médicos**.
6. Desde el familiar responsable seleccionar **Solicitar vínculo médico**, elegir una ficha propia, escribir un mensaje y confirmar. Solo se comparten el nombre del adulto mayor y el mensaje; evitar información clínica innecesaria. En **Más → Solicitudes de cuidado**, el médico destinatario acepta o rechaza con confirmación y versión.
7. Aceptar crea una membresía `doctor`, sin propiedad, en la misma ficha. Conserva al familiar y sus demás fichas. El vínculo se muestra en Inicio/círculo y en las consultas existentes de **Cuentas y adultos mayores** de la consola. Rechazar la solicitud conserva el historial y no añade vínculo.

Una misma persona puede ser médico de una ficha y familiar de otra. No se reemplaza automáticamente un rol previo en la misma ficha: si ya existe, la solicitud se rechaza sin sobrescribirlo.

## Reutilización y protección

No se añadieron rutas HTTP: se reutilizan `/app-preview/caregiver-profile`, `/app-preview/care-requests` y `/admin/marketplace/caregivers`, sus documentos y PATCH existentes. `profession=doctor` separa el catálogo; sin este filtro se mantienen las cuidadoras. El detalle por UUID conserva ambas clases de perfil. `profession` se añade a la respuesta pública y a solicitudes; el número de registro, archivos, motivos, notas y versiones administrativas no forman parte del catálogo público.

La tabla histórica `marketplace_caregivers` se reutiliza como almacenamiento de perfiles profesionales. La migración aditiva **0028** agrega profesión (`caregiver` para todas las filas previas), registro profesional opcional único y versión. Documentos cifrados y solicitudes conservan sus tablas y relaciones. No se renombran tablas ni se crean cuentas, fichas, planes o cobros al postular/aprobar/aceptar. Un perfil profesional por cuenta; cambiar de profesión o volver a postular tras rechazo requiere una ampliación explícita, sin sustituir la solicitud existente.

La revisión médica está reservada al **Administrador**, incluyendo descarga/verificación. Los permisos de Admin/Editor sobre cuidadoras se conservan. Las rutas de app mantienen sus restricciones de desarrollo, origen local y sesión propia. El servidor verifica responsabilidad del familiar, destinatario, cuentas habilitadas, perfil aprobado y ausencia de otro vínculo. Los reintentos no duplican solicitud ni membresía. Solicitud, vínculo, actualización analítica y auditoría comparten transacción. La auditoría distingue Aplicación AgeCare y Consola de administración y conserva al responsable.

La revisión es manual; no valida automáticamente contra una institución o registro profesional externo. No se añadieron agenda, consulta médica, prescripciones, historia clínica ni pagos profesionales. Los vitales de ejemplo siguen identificados como simulados. Suspender un perfil lo oculta e impide nuevas aceptaciones, pero no elimina los vínculos ya aceptados; finalizar vínculos no forma parte de este cambio. No se envían correos ni notificaciones por postulación o solicitud médica.

## Validación y entrega local

- Backend: pruebas de postulación, registro requerido/único, aprobación con documentos, confirmación/versión, permisos, rechazo conservador, aislamiento, vínculo doctor visible en consola y auditoría; regresiones de cuidadoras/catálogos/cuentas/invitaciones/auditoría.
- PostgreSQL temporal: migración conserva un perfil previo y dos envíos/aceptaciones simultáneos generan una sola solicitud y membresía médica. Base temporal retirada.
- React: 16 pruebas dirigidas de marketplace/permisos correctas, incluyendo rechazo médico y versión. Flutter: nueve pruebas existentes y dos nuevas correctas. Análisis dirigido sin errores ni advertencias; conserva avisos informativos de deprecación del SDK.
- Local migrado **0027 → 0028** con respaldo cifrado `backups/medical-profiles-before-20261130T160726Z.enc`. Todas las filas previas de las ocho tablas de negocio comparadas y conservadas. API y catálogo médico HTTP200, CORS8080 correcto. No se crearon postulaciones o vínculos en la base habitual durante las pruebas.
- DBML actualizado: **51 tablas, 508 columnas, 29 claves foráneas**.

Neon permanece en0025: aplicar0026,0027 y0028 por separado antes de publicar el backend actualizado. Este cambio no despliega Render/Vercel ni habilita el recorrido local en producción. Se conserva la clave de cifrado existente.
