# Lectura móvil de los catálogos publicados

El 19nov2026 se autorizó conectar juegos, productos y contenido con Flutter sin añadir rutas. Este acuerdo amplía el alcance anterior que excluía toda integración móvil; no conecta identidad, salud, medicación, pagos ni servicios clínicos.

GET /api/v1/admin/games-apps/active conserva su consulta pública, sin nombres/UUID del personal creador y con Cache-Control no-store. GET /api/v1/admin/marketplace/products permite lectura anónima solo de published: el filtro se aplica antes de contar/paginar, independientemente de los parámetros enviados. Pedir otro estado sin sesión devuelve403. Con sesión válida conserva su listado y permisos anteriores.

GET /api/v1/admin/content/feed permite lectura anónima publicada, no eliminada y editorial_ready. La proyección pública incluye texto, créditos/licencia/cambios y dirección de audio vigente; excluye versiones de aprobación, responsables, motivos internos, provenance sin filtrar y diagnósticos. Con sesión autorizada conserva la proyección administrativa. has_more informa si hay más registros de la consulta base, incluso ante una página filtrada vacía.

GET /api/v1/admin/content/items/{id}/audio permite lectura anónima solo mientras el elemento siga publicado, no eliminado y aprobado con procedencia vigente. Retirado/no aprobado devuelve404 y no entrega el archivo. Admin/editor conservan su comprobación de audio de borradores.

catalog_reader comprueba cualquier Authorization presente con las reglas administrativas existentes. Credenciales inválidas devuelven401; rol insuficiente403. No convierte una sesión inválida en pública. Las mutaciones y los demás listados administrativos conservan sus dependencias. Ningún consumidor móvil necesita tokens administrativos.

No hay migraciones, seeds ni copia de bases para este cambio. Las pruebas deben ejecutarse sobre datos aislados, sin consumir Gemini. La reproducción real y los tres recorridos en dispositivo requieren comprobación separada. Configuración móvil y guion: app_movil/APP_movil/agecare_app/docs/catalogos-consola.md en el workspace.
