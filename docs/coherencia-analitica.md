# Coherencia de analítica — 25 de noviembre de 2026

Estado vigente posterior: [escenario único de analítica](analitica-unificada.md). El usuario rechazó las poblaciones separadas: todos los indicadores de cuentas/adquisición/planes/actividad/funciones usan las mismas32cuentas. Las revisiones siguientes quedan como historia de decisiones anteriores.

## Actualización posterior: suscripciones guardadas

El usuario posteriormente autoriza unificar Pagos con Uso comercial y elige usar las32suscripciones existentes. Esto sustituye la separación financiera y las cifras de MRR de la primera revisión relatada abajo. Fuente financiera: app/payment_metrics.py, tarifas actuales de renovación en Configuración e importes históricos de cobros intactos. Lectura local verificada:25suscripciones vigentes con renovación activa y$134.000MRR en Pagos, resumen y planes;32registros/64cobros conservados. No se multiplican identidades para alcanzar las cifras antiguas. Ver docs/pagos-simulados.md para reglas, respaldo y pruebas. El embudo deja sin cálculo la conversión a pago de cuentas no vinculadas, en vez de mezclar los ejemplos anteriores. Las métricas de actividad y el saldo comercial no cambian de fuente.

## Primera revisión, anterior a la unificación financiera

El usuario solicitó corregir las cifras para la presentación local. En esta primera revisión no se modificó Neon, Pagos y suscripciones, el directorio de cuentas ni la identidad móvil.

## Uso comercial

- `active_users_eod` representa el saldo de cuentas habilitadas: saldo anterior + altas − bajas. La interfaz lo llama **Cuentas habilitadas**, diferenciándolo de usuarios con sesiones recientes.
- Los usuarios de todos los planes suman ese saldo. Los planes distintos de gratuito suman las cuentas de pago.
- El ingreso mensual recurrente se obtiene de cantidades por plan × precios guardados. El resumen y la tabla de planes coinciden cuando muestran la misma fecha; un período histórico puede tener otro corte.
- Se conservan precios e ingresos históricos de cada corte de planes. Entre cortes, el resumen utiliza los últimos precios registrados. Cambiar Configuración afecta los cortes nuevos.
- Las bajas son acumuladas desde el inicio del mes y se dividen por el saldo al iniciarlo. El conjunto ficticio reparte proporcionalmente esta tasa entre planes, por eso sus porcentajes pueden coincidir. No son predicciones ni conteos individuales de bajas por plan. El primer tramo del generador empieza el29 de agosto; su tasa inicial cubre solamente ese tramo.
- El lote ficticio de cuentas se crea a las09h de Santiago y su resumen se consolida al completar esa hora, desde las10h. Antes se conserva el corte anterior. El gráfico horario usa ese mismo lote: no genera altas/bajas mediante una segunda fórmula. Los intervalos futuros o incompletos no se muestran.
- Los registros diarios futuros que existían precargados se conservan físicamente, pero las consultas limitan el corte a la fecha procesada de la fuente. El generador termina el24 de diciembre de2026.
- El historial anterior al29ago2026 tenía un saldo inicial distinto (salto de1.428cuentas al cambiar de conjunto). Se conserva, pero no se mezcla con saldos ni comparaciones del conjunto comercial preparado. Un período que necesite ese historial muestra ausencia de datos comparables. Las descargas acumuladas siguen siendo una referencia histórica independiente.

La reparación reconoce las fórmulas anteriores (`cuentas_pago ×3680` y bajas de un solo día), valida los demás campos contra el conjunto conocido y corrige únicamente esas fórmulas y la serie horaria conocida. Rechaza datos ajenos o personalizados en lugar de sobrescribirlos. No se requiere migración de esquema.

`python -m scripts.reconcile_commercial_demo` comprueba la reparación local y revierte la transacción. `--apply` guarda primero un respaldo JSON de las tablas agregadas en `backups/` y confirma. Usa una conexión local fija; nunca el perfil de Neon. Los precios originales permanecen intactos.

## Actividad y funcionalidades

Actividad por perfil y adopción siguen usando las mismas sesiones y ventanas7/30/90días. El numerador de una función no debe superar a los usuarios activos de ese perfil. Se verificaron cero celdas inválidas en la base local.

Este conjunto de sesiones es distinto del saldo comercial, del directorio y de los32ejemplos de pagos. No se deben sumar ni presentar como poblaciones idénticas. La integración móvil autorizada sigue limitada a los catálogos públicos de juegos, noticias y productos. No se afirma que estas sesiones sean telemetría del móvil.

Se procesa el día anterior completo y se recuperan días pendientes, con límite24dic2026. `docker-compose.web-preview.yml` reactiva únicamente los procesos de analítica. Correo y Gemini permanecen pausados; seed/bootstrap deshabilitados.

## Soporte

Sin primeras respuestas se devuelve `null` y se muestra **Sin datos**. Un promedio redondeado a cero continúa siendo cero válido. Las comparaciones admiten cero y usan períodos adyacentes sin solapar el día límite. Se excluyen fechas futuras. La variación semanal de abiertos queda `null`: antes devolvía siempre seis sin una instantánea histórica que lo justificara.

## Estado operativo

No cambia el alcance acordado: API, base de datos y autenticación tienen mediciones reales; otros servicios conservan sus valores anteriores y su procedencia visible. El contador general continúa incluyendo los servicios que el usuario pidió contar. No convertir esos valores almacenados en mediciones reales.

## Evidencia local

Antes de la corrección: resumen MRR$9.369.280 frente a planes$8.147.000 para el mismo25nov2026. Después:30.148cuentas habilitadas,2.546de pago y$8.147.000 en ambos bloques; tasa mensual0,0147(1,47%). Respaldo local `backups/commercial-consistency-20261125T185336467096Z.json`. Las cifras variarán al procesarse nuevos días.

Corrección horaria respaldada en `backups/commercial-consistency-20261125T190314836870Z.json`, incluyendo tablas diaria, planes y horas. Verificación SQL posterior:155altas y11bajas tanto en el día como en sus horas. La comprobación transaccional de los routers confirma mismo corte/MRR/cuentas y mismos totales mensuales.99pruebas backend dirigidas y24frontend correctas; build y lint dirigidos correctos. API local reconstruida, health200, esquema0023; sin migración nueva. No se realizó una auditoría visual automatizada de la pantalla en este cambio.
