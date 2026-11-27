# Suscripciones y cobros persistidos

Decisión posterior25nov2026: [escenario único](analitica-unificada.md) para toda la analítica y Pagos. Cuentas sin suscripción incluidas sin crearles planes, todas las poblaciones unificadas y consulta frontend soloGET. Esto supera la inicialización automática al consultar vacío y las separaciones de población históricas descritas más abajo.

25nov2026, actualización posterior: la conversión pendiente del embudo ya tiene un conjunto vinculado de las mismas32cuentas, con alta/actividad de demostración explícitas y pagos leídos de los cobros guardados. No crea suscripciones ni modifica cobros. Ver [embudo vinculado](embudo-vinculado.md); supera únicamente la limitación de falta de vínculo de las notas siguientes. Los importes/tarifas y reglas financieras se mantienen.

## Fuente financiera unificada — 25 de noviembre de 2026

El usuario elige conservar las32suscripciones existentes y recalcular los indicadores financieros de Uso comercial desde ellas, en lugar de crear miles de cuentas ficticias. Esto sustituye la independencia de tarifas/indicadores descrita en las notas históricas de17nov siguientes.

`app/payment_metrics.py` comparte lectura y reglas entre `/payments`, `/metrics/commercial/summary` y `/metrics/commercial/plans`. Solo aportan al MRR las suscripciones de estado `active`, iniciadas y sin vencer en el corte común. La cancelación excluye renovación/MRR y conserva fin/cobros; extender una vencida puede hacerla vigente; extender una morosa no la convierte en pagada; reembolsar modifica ingreso neto y conserva suscripción/MRR. No hay renovación automática ni se crean cobros al pasar la fecha. La interfaz distingue Período vencido sin alterar estados históricos ni acceso móvil.

El corte financiero usa la última fecha disponible del saldo comercial (y la hora actual si es hoy); Pagos devuelve `summary` y `financialActive`, que la interfaz utiliza para evitar recalcular con otra fecha. Actualizar registros permite recargar precios/versiones. Los contadores de resumen no se limitan a filtros/página.

`plan_prices` es la tarifa vigente de renovación. Inicialización de datos vacíos usa esas tarifas; una tarifa cero no genera cobros inválidos de importe cero. Cambiar Configuración actualiza precios de renovación en la misma transacción, incrementa versiones y registra `payments.reprice` con antes/después/motivo/actor. Los importes, estados, fechas e historial de cobros existentes se conservan. La conciliación local inicial usa `scripts.reconcile_payments`: vista previa por defecto, `--apply` con respaldo. No crea ni modifica identidades.

La reconstrucción de un corte anterior deshace las operaciones posteriores registradas en auditoría (precio, estado y fin del período). No aplica retrospectivamente la tarifa actual a cobros ni cálculos históricos. Las nuevas operaciones financieras tienen fecha de auditoría con la misma precisión que su movimiento, para ordenar extensiones/cancelaciones sucesivas. Locks compartidos de lectura/exclusivos de modificación usan724019/1, con locks de fila/versiones existentes.

Planes muestra el resto de cuentas como Sin suscripción recurrente; no afirma que cancelar una renovación quite inmediatamente el acceso ya concedido. La tasa de bajas por plan observa las suscripciones recurrentes del inicio de mes que dejaron de cumplir las condiciones en el corte; sin base inicial devuelve null. Las tasas no se suman. Saldo comercial, altas/bajas y actividad mantienen sus fuentes de demostración. Los campos financieros del generador anterior en metrics_daily_users/metrics_plan_snapshot quedan como legado y no son la fuente del MRR expuesto cuando hay suscripciones guardadas.

Las cohortes sintéticas de adquisición no están vinculadas a los UUID del directorio y sus suscripciones. Mientras falte ese vínculo, la etapa de conversión a pago se muestra sin cálculo (`unlinked_billing_accounts`), conservando las cuentas/actividad conocidas y las descargas. No mezclar conversiones ficticias de otro conjunto ni inventar asociaciones por nombre.

Aplicado local con respaldo `backups/payment-consistency-20261125T193554754147Z.json`:32suscripciones conservadas,64cobros idénticos,32precios de renovación conciliados;25vigentes y$134.000MRR en los tres bloques para25nov2026. Tarifas1000/10000/5000. Segunda ejecución en vista previa:0cambios y mismas cifras. No migración de esquema, pasarela, correos, seed, Neon ni cambios de acceso móvil. 628pruebas backend completas,220frontend completas y build/lint dirigidos correctos; pagos/embudo repetidos tras ajustes finales. Comprobación local de precios y respuestas repetida sin cambios (idempotente).

17nov2026. Usuario autoriza persistencia del módulo visual de pagos. Sigue siendo una simulación para presentación, sin pasarela, tarjetas, dinero real, correo ni efectos sobre acceso móvil. No implica integración de facturación externa. Identidades del directorio ficticio autorizado, tarifas ilustrativas independientes de plan_prices.

## Almacenamiento y permisos

Migración0019 posterior a0018 añade payment_subscriptions (11 columnas) y payment_charges (9), PK UUID, códigos únicos, FK al directorio/suscripción, versión, origen demo e historial JSON. Restricciones de importes/estados/versiones. FK sin borrado en cascada; no hay endpoint de eliminación. Modelos y DBML actualizados:43 tablas/432 columnas/18 FK.

Rutas bajo /api/v1/admin/payments, solo admin a través de require(staff) READ/WRITE. Exige la misma habilitación dev+end_users_demo_enabled del directorio. No funciona como servicio real al cambiar entorno. Mantener data_origin demo y no añadir secretos financieros. Runtime limitado obtiene permisos mediante scripts.run_api; no retirar protecciones de auditoría.

- GET vacío devuelve listas vacías; no genera datos.
- POST /initialize crea una suscripción y dos cobros por cuenta solo si ambas tablas están completamente vacías. Advisory lock PostgreSQL y transacción evitan cargas competidoras. Conserva instalaciones con registros, UUID, fechas, versiones y movimientos; no rellena automáticamente nuevas cuentas ni huecos. Un fallo revierte toda la carga. Se generan precios ilustrativos3990/6990/9990, no se consumen tarifas configuradas.
- POST /{subscriptions|charges}/{UUID}/operate recibe action, version, reason5–500, confirmed booleano estricto y days1–90 entero estricto solo en extend. Actor real de sesión. SELECT FOR UPDATE y versión impiden cambios concurrentes silenciosos. Respuestas completas del estado canónico; commit/rollback de get_db.
- Cancelar detiene renovación conservando fin/cuenta/cobros. Extender suma días sin cobrar/resolver mora, solo no canceladas. Reembolso completo solo aprobado, una vez; conserva suscripción. Nunca actuar sobre registros de origen distinto de demo.

Consulta une nombre/correo/estado actual de app_accounts; homónimos se distinguen por UUID. Los roles por vínculo siguen siendo del directorio y no se convierten en tipos de suscripción. GET registra payments.read sin copiar nombres/correos; initialize/cancel/extend/refund auditan cambios y motivo. Historial persistido guarda actor/fecha/operación/motivo. Nada se envía a direcciones de ejemplo.

## Validación y despliegue

546 pruebas backend y204 frontend aprobadas; nuevas pruebas cubren persistencia entre consultas, idempotencia, conservación de cuentas, versiones, permisos, validación, reembolso repetido, rollback ante fallo de auditoría y migración sobre SQLite. Build/lint frontend dirigidos aprobados. No acreditar pruebas de concurrencia real con estos tests SQLite; la serialización de runtime usa locks PostgreSQL.

Docker local reconstruido sin tocar volúmenes:0018→0019,32 cuentas conservadas,0 suscripciones/0 cobros antes de la primera visita, health200 y GET protegido401 sin sesión. Verificado runtime con SELECT/INSERT/UPDATE en tablas nuevas y sin UPDATE de audit_log. Respaldo de directorio y versión (no base completa) en backups/payment-storage-local-20261117/before.sql, ignorado por Git/Docker, SHA2561864B7A7022097C49B73F97AB2F454C83B9A76CED1584EE97D0A60C47C7DF58E.

No se ejecutó en Neon ni se hizo push/deploy. Antes del próximo despliegue hay que aplicar migraciones pendientes hasta0019 con propietario y preparar permisos del rol runtime en las tablas nuevas. Conservar la clave de cifrado y las restricciones de auditoría. Las operaciones antiguas solo en memoria no se pueden recuperar tras haberse perdido al salir.
