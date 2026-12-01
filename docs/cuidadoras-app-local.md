# Postulación de cuidadoras desde la app local

Implementado el 30 de noviembre de 2026 para demostrar la integración de app, API y consola. La cuenta de acceso y el perfil profesional son registros distintos: enviar o aprobar una postulación no crea otra cuenta, una suscripción ni un vínculo clínico con un adulto mayor.

## Recorrido para la presentación

1. Registrarse desde la app local o entrar con una cuenta creada en ese recorrido. El acceso de ejemplo precargado no representa una cuenta persistida y no permite postular.
2. Abrir **Más → Mi perfil de cuidadora**. Nombre y correo proceden de la cuenta autenticada; no se admiten identificadores de otra persona ni se enlazan perfiles anteriores por coincidencia de correo.
3. Indicar zona, especialidades e idiomas. Adjuntar entre uno y tres certificados PDF, PNG o JPG, de hasta 1 MB por archivo. Los textos con varias opciones se separan con comas.
4. Confirmar y pulsar **Enviar postulación**. Se conserva una solicitud por cuenta y queda **Pendiente de revisión**. Repetir el mismo envío no duplica el perfil ni los archivos; cambiarlo después de presentar devuelve un conflicto. Edición y nueva presentación de documentos quedan pendientes para una ampliación.
5. En la consola local abrir **Catálogos marketplace → Cuidadoras** y seleccionar la solicitud. Administrador y Editor pueden descargar los documentos privados. Moderador mantiene su consulta del perfil pero no recibe estos archivos ni puede verificarlos.
6. Descargar y revisar cada documento. Pulsar **Verificar documento**, escribir el resultado (5–500 caracteres), confirmar que se revisó y guardar. Quedan responsable, fecha, versión y motivo. Una revisión con versión anterior se rechaza y obliga a actualizar.
7. Solo después de verificar todos los certificados se habilita la aprobación. Pulsar **Aprobar → Confirmar aprobación**. La verificación y la aprobación son operaciones separadas.
8. En la app pulsar **Actualizar estado**: aparece **Perfil aprobado**. En Marketplace, **Actualizar catálogo** muestra el perfil público. Si se suspende con motivo en la consola, desaparece de la consulta pública y la app informa la suspensión y el motivo al titular; su cuenta de acceso se conserva.

La verificación es una revisión manual registrada; no consulta a la institución emisora ni garantiza automáticamente autenticidad o vigencia. Para la presentación se pueden usar documentos ficticios claramente identificados. Adjuntar un archivo no lo marca como verificado.

## Persistencia y protección

0026 agrega dos columnas opcionales a marketplace_caregivers: app_account_id (FK única a app_accounts) y application_hash para reconocer reintentos. Los perfiles precargados conservan valores, estado y verificación, sin asociarse a cuentas automáticamente. caregiver_certificates guarda el archivo cifrado con la clave estable existente, nombre, tipo, tamaño y revisión. La clave no se regenera. No hay archivos en carpetas públicas ni rutas de disco construidas con nombres del usuario.

La API valida cantidad, tamaño, nombre y firma básica del formato. Los documentos se descargan como adjuntos, con no-store/nosniff y autorización en cada solicitud; no se incluyen en el catálogo público, en respuestas de terceros o en auditoría. El titular consulta solo nombres y estados de sus propios documentos. Auditoría conserva postulación, revisión y descarga sensible, con UUID y metadatos mínimos.

GET/POST `/api/v1/app-preview/caregiver-profile` heredan las restricciones de dev, flag, Host/Origin local y sesión propia. La consulta administrativa de certificados utiliza GET `/api/v1/admin/marketplace/caregivers/{id}/certificates`; certificate_id selecciona la descarga. La revisión reutiliza PATCH del perfil, exige confirmación, motivo y versión; bloquea cambios de verificación en perfiles aprobados hasta que se suspendan. Escrituras serializadas por perfil y envíos locales por locks del escenario; perfil, documentos y auditoría se confirman juntos.

La aprobación profesional no cambia automáticamente los roles del círculo de cuidado ni crea pacientes. La cuenta y sus planes previos permanecen independientes. No se añadieron contacto, reseñas, cobros, correos o integración de certificadores externos.

## Evidencia de comprobación

- 53 pruebas backend dirigidas correctas: postulación propia/idempotencia, validación sin creación parcial, permisos, privacidad, revisión con versión, aprobación/suspensión y regresión de cuentas/catálogos.
- 13 pruebas Flutter correctas, incluido selector de archivo ficticio, envío y consulta de estados. Análisis dirigido sin errores, solo deprecaciones informativas existentes; build web correcto.
- Consola React:15pruebas dirigidas de permisos, perfiles y certificados correctas; build TypeScript/Vite y lint de los archivos modificados correctos. La revisión exige nueva confirmación tras recargar una versión en conflicto y conserva la nota. Modal bloquea cierre durante revisión/descarga.
- PostgreSQL temporal: migración conserva un perfil previo; dos solicitudes simultáneas crean una postulación y un certificado. Base de prueba retirada.
- Local actualizado a0026 con respaldo cifrado `backups/caregiver-before-20261130T034639Z.enc`; comparación de las filas previas de cuentas, adultos mayores, vínculos, suscripciones, cobros y cuidadoras sin diferencias. API200 y catálogo/CORS8080 correctos. No se crearon postulaciones ni archivos en la base habitual durante las pruebas automáticas.
- Modelo DBML regenerado:50tablas/496columnas/26FK.

Neon continúa en0025. Esta tarea no aplica0026 a Neon ni despliega Render/Vercel. Si se publica el backend actualizado, aplicar0026 y los permisos limitados correspondientes antes de arrancarlo; no habilitar el recorrido local en producción. Las pruebas de archivos usan documentos ficticios y no envían correos.
