# Reseñas de cuidadoras y moderación

La demostración se centra en reseñas de cuidadoras: publicar en la app, reportar desde otra cuenta y decidir en la consola. Aprobar conserva la reseña visible y rechazar la oculta sin borrar el texto ni la decisión.

## Calificación y cantidad — 1 de diciembre de 2026

Las respuestas del catálogo, tanto públicas como administrativas, calculan `reviews_count` y `rating_avg` desde `caregiver_reviews`, considerando únicamente `hidden=false`. Incluyen todas las reseñas visibles, aunque la consulta de comentarios muestre solo las 50 más recientes. Sin reseñas visibles devuelven cero y null, respectivamente.

Los valores históricos precargados en las columnas del perfil se conservan, pero dejan de utilizarse como calificación de las cuidadoras: sin comentarios que los respalden ya no se muestran cifras ficticias. Los perfiles médicos conservan su comportamiento anterior.

No se mantienen contadores paralelos ni se escribe en la base al consultar. Esto corrige también las reseñas existentes y evita que operaciones simultáneas desajusten el contador. No requiere una migración adicional a 0030, necesaria para la integración de reseñas original.

La app actualiza el detalle y el listado al publicar o pulsar Actualizar reseñas. Después de una decisión en otra pantalla, pulsa ese botón o vuelve a consultar el perfil; no hay actualización automática entre dispositivos.

Pruebas de integración: cero reseñas frente a cifras precargadas; publicación; promedio de dos puntuaciones; reporte pendiente; aprobación; rechazo de una y de todas; conservación del contenido; respuestas públicas y administrativas; exclusión de ocultas y de otros perfiles; resumen de más de 50 reseñas.

Fotos, mensajes y reportes de perfiles no se amplían con este cambio. El registro en auditoría de publicar/reportar desde la app permanece pendiente; las decisiones administrativas ya se auditan.


## Reseña propia oculta

Ocultar una reseña no elimina el registro ni libera la restricción de una reseña por cuenta y perfil. GET de reseñas incluye own_review_status (visible/hidden/null) únicamente para la identidad autenticada solicitante; sin autenticación no informa estados privados. Las reseñas ocultas no exponen texto, calificación, autor ni motivo en la respuesta pública. Intentar publicar otra sobre una propia oculta devuelve REVIEW_HIDDEN con una explicación, sin sobrescribir ni restaurar contenido moderado.

La app muestra el aviso correspondiente y ofrece Dejar reseña solo si la cuenta no tiene una previa. El estado propio se consulta con su sesión y la caché cambia al cambiar de usuario. La revisión local confirmó dos reseñas guardadas en María Torres, ambas ocultas y cero visibles. No se borraron ni restablecieron datos para repetir la demostración.30 pruebas dirigidas de API y tres de interfaz aprobadas. Sin migración.
