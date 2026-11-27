# Embudo vinculado a suscripciones — 25 de noviembre de 2026

Decisión posterior del mismo día: el usuario exige un escenario único para todos los indicadores, sin avisos de demostración en UI. Ver [analítica unificada](analitica-unificada.md). Se incluyen también cuentas sin suscripción, el embudo usa las mismas sesiones de perfiles/funcionalidades y dejan de utilizarse las poblaciones masivas anteriores. Las notas siguientes describen la primera vinculación.

El usuario autoriza resolver la conversión pendiente con las mismas cuentas de Pagos, preparando actividad ficticia coherente para la presentación local. No se enlazan personas por nombre/correo ni se afirma que exista telemetría móvil real.

## Identidad y fechas

`app/linked_cohorts.py` utiliza el UUID de `app_accounts` y su suscripción. Crea una representación en `analytics_accounts` con ese mismo UUID y prefijo `billing-cohort-demo-v1-`; es una asociación validada en la aplicación, sin nueva ForeignKey ni nuevas identidades de aplicación. No crea AppAccount, pacientes, membresías, suscripciones o cobros.

En los32ejemplos locales el directorio se cargó después del inicio de suscripción. La fecha de alta **del ejemplo analítico** es la menor de ambas fechas; no se altera `AppAccount.created_at`, `PaymentSubscription.started_at` ni las fechas de cobros. Esto conserva la cronología del seguimiento ficticio y no pretende reconstruir una fecha de registro móvil real que no tenemos.

La actividad se prepara un día después del alta del ejemplo, solo cuando esa fecha ya transcurrió. Un criterio estable basado en UUID deja algunas cuentas sin actividad; no se vuelve a sortear cada día ni se fuerza una conversión para toda cuenta que tenga suscripción. El perfil técnico de actividad usa un vínculo disponible (o family para el ejemplo sin vínculos); no define permisos ni un rol global de la cuenta.

## Conversión

Las etapas reutilizan `calculate()` y su ventana de30días: cuenta creada, actividad válida dentro de ventana y anterior al primer pago exitoso, primer pago dentro de la misma ventana con suscripción activa en ese momento. Los pagos se proyectan directamente desde `payment_charges` y el libro histórico de suscripciones; no se copian importes a analytics_payments ni se inventan cobros.

Un cobro reembolsado acredita que hubo un pago anterior; no se borra retrospectivamente esa conversión. Los cobros pendientes/fallidos no cuentan como pagos exitosos. Una cancelación posterior no elimina una conversión ya ocurrida: el estado anterior se reconstruye desde auditoría. Un primer pago fuera de30días no cuenta en esa ventana.

La cantidad de conversiones de una cohorte no equivale a las suscripciones vigentes actuales: son fecha/población/criterios diferentes.

## Preparación y actualización

`python -m scripts.prepare_linked_cohorts` realiza vista previa con rollback. `--apply` guarda respaldo de las representaciones analíticas/marker previos y huellas de las tablas protegidas; confirma solo si directorio, pacientes, vínculos, suscripciones y cobros permanecen idénticos. Conexión local fija; no usa el perfil de Neon. El modo de demostración se habilita solo dentro del proceso explícito, sin editar `.env`.

Marker `billing_cohort_demo` y prefijo propio seleccionan únicamente el conjunto vinculado; los ejemplos masivos anteriores se conservan físicamente sin mezclarse en el gráfico. La ruta existente `/metrics/commercial/funnel` devuelve `cohort_source=linked_directory_demo`, y la interfaz identifica alta/actividad como demostración y cobros como guardados.

El proceso comercial periódico actualiza/valida el conjunto preparado. Puede representar una suscripción que ya exista, pero no crea suscripciones ni cuentas de aplicación. No inserta eventos futuros, no sobrescribe ejemplos editados/desconocidos y conserva el límite24dic2026. La cobertura y advertencia de antigüedad se mantienen si el proceso estuvo pausado. Sin marker no prepara datos automáticamente y conserva el resultado sin vínculo previo.

Lock de preparación exclusivo y lectura compartida7240062701; después se toma lectura financiera724019/1. Se mantiene este orden para evitar bloqueos cruzados. La preparación explícita con registros nuevos audita `metrics.linked_cohort_prepare`; el refresco periódico no genera eventos de navegación.

## Evidencia local

Aplicado con respaldo `backups/linked-cohorts-20261125T204701174765Z.json`:32representaciones analíticas y23actividades ficticias, sin cambiar las tablas protegidas. Septiembre:18cuentas,13activas,9conversiones; agosto:14cuentas. Ambas cohortes completaron sus30días al corte. Segunda comprobación sin guardar:0cuentas/0actividades nuevas y mismos resultados. Pagos sigue con32suscripciones/64cobros,25vigentes y134.000CLP de MRR.

51pruebas dirigidas de vínculo/pagos/cohortes y38de refresco/métricas/auditoría correctas;6de vínculo repetidas tras comprobar la ruta pública administrativa existente.26pruebas frontend dirigidas correctas (incluye grupos pequeños y cero válido); build/lint correctos. API local reconstruida. Sin migraciones, rutas nuevas, Neon, envíos, Gemini o cambios de acceso móvil. La validación del gráfico fue de componente/datos; no una auditoría visual automatizada en navegador.
