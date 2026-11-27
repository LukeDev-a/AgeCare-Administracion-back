# Escenario único de analítica — 25 de noviembre de 2026

El usuario rechaza resolver incoherencias mediante nombres de subconjuntos o avisos de demostración. Solicita que todos los indicadores de cuentas, adquisición, planes, suscripciones, actividad y funcionalidades representen el mismo escenario. Esto sustituye las separaciones de población descritas en las revisiones anteriores de25nov.

## Fuente y significado

`app/unified_analytics.py` y el marker `unified_analytics` activan el escenario único. Todas las cuentas del directorio se representan con su UUID en AnalyticsAccount y UsageAccount. Se incluyen las cuentas sin suscripción; no se crean identidades, planes ni cobros para aumentar contadores. Se conservan pacientes, vínculos y operaciones existentes.

Se mantienen las fechas de alta del seguimiento ya preparado: la menor entre fecha del registro administrativo e inicio de suscripción cuando existe. No se cambian fechas del directorio, suscripciones o cobros. La fecha administrativa posterior corresponde a la carga del directorio de estos ejemplos, y no se utiliza como un segundo registro del mismo usuario.

Para este escenario hay una descarga por alta. Altas y descargas se calculan desde los mismos registros, sin el contador masivo independiente anterior. Las bajas proceden de desactivaciones del directorio; si un ejemplo inicial inactivo carece de fecha de desactivación se utiliza su fecha de carga, conservando el registro original. Cuentas registradas incluye todas las altas; habilitadas excluye las desactivadas; ambas se muestran por separado. Los planes distribuyen todas las registradas, por lo que suman el mismo total que las cohortes. Una cuenta desactivada conserva su historial; su estado administrativo no cancela por sí solo una suscripción ni revoca acceso móvil.

El MRR y las cuentas con suscripción vigente siguen saliendo del libro de Pagos, con los precios actuales de renovación y los cobros históricos intactos. El porcentaje de suscripciones usa las cuentas registradas como denominador. Las cuentas sin renovación vigente quedan en Sin suscripción recurrente; no se cambia su estado para cuadrar un número.

## Actividad y funcionalidades

Sesiones con IDs deterministas y los mismos UUID del directorio alimentan simultáneamente el embudo, actividad por perfil, actividad semanal, sesiones/semana, duración, retención y adopción por función. El perfil utilizado es un contexto primario disponible en los vínculos; cuando no hay vínculo se usa family para el escenario, sin crear membresías ni cambiar autorizaciones. No equivale a un rol administrativo ni a autenticación móvil real.

Se conserva el criterio estable de cuentas sin actividad del seguimiento inicial. Las sesiones comienzan después del alta, se generan solo para días cerrados y terminan al desactivarse la cuenta. Solo incluyen funciones aplicables a su perfil. Los agregados reciben explícitamente el conjunto de UUID y no mezclan las sesiones masivas anteriores, aunque esas filas sigan conservadas físicamente.

Los numeradores de adopción nunca superan al número de usuarios activos de ese perfil/ventana. Comparación, ranking y alertas reutilizan esos mismos agregados. Un perfil sin actividad puede mostrar cero o no calculable según el indicador; no se inventan personas para completar las cuatro categorías.

## Actualización y presentación

Los procesos periódicos comercial y de actividad detectan el marker y delegan en el mismo refresco. Las altas/bajas/stock se consultan del directorio; las sesiones se consolidan al cerrar el día anterior. El libro financiero conserva el mismo corte para resumen y Pagos. Por decisión posterior25nov2026 se activa además el calendario explícito26nov–24dic de20cuentas/4planes por día cerrado; ver [altas diarias](altas-diarias.md). Sin su bandera y marker, el refresco conserva el comportamiento anterior de no crear personas ni planes.

Los ejemplos anteriores de miles de usuarios se preservan, pero dejan de alimentar estas rutas cuando el marker está activo. Los agregados visibles se recalculan con el conjunto único. La consulta frontend de Pagos ya no invoca automáticamente initialize si encuentra una lista vacía.

Por solicitud del usuario se retira el aviso visible de actividad de demostración del embudo. Se conserva `data_origin=demo` y la documentación interna: este escenario no acredita una integración de telemetría móvil ni una pasarela de dinero real. La integración móvil continúa limitada a los catálogos autorizados.

## Aplicación y evidencia

`python -m scripts.unify_analytics` verifica con rollback; `--apply` guarda respaldo de los agregados previos y huellas de las tablas protegidas. Solo usa la base local fija. No ejecuta seed, no cambia `.env` y no utiliza Neon. El proceso explícito audita `metrics.unified_prepare`.

Aplicado con respaldo `backups/unified-analytics-20261125T211717244749Z.json`. Resultado inicial:

| Comprobación | Resultado |
|---|---:|
| Cuentas registradas / suma de planes / suma de cohortes |32|
| Habilitadas + desactivadas |31+1|
| Altas acumuladas / descargas acumuladas |32/32|
| Altas de noviembre |0|
| Suscripciones vigentes / MRR |25 /134.000CLP|
| Actividad30d: familiares/cuidadoras/adultos mayores/médicos |15/3/5/0|
| Sesiones del conjunto preparadas hasta24nov |970|
| Suscripciones y cobros conservados |32 /64|

Pruebas dirigidas cubren conservación de tablas de negocio, fuentes antiguas excluidas, tres ventanas de actividad/adopción, saldo de altas y bajas, totales de planes/cohortes/descargas, horas del día, cuentas nuevas sin plan y escenario sin cobros. También se verifican los dos workers sin crear personas o suscripciones.60pruebas dirigidas iniciales,61de regresión posterior y9del vínculo/unificación repetidas correctas;39frontend dirigidas y17repetidas/build/lint correctos. No constituyen una nueva suite completa ni una revisión visual automatizada del navegador. API local reconstruida, sin nueva migración.
