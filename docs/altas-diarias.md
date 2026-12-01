# Altas diarias del escenario local

## Corrección de colisión de correo — 27nov2026

La aceptación de invitación fallaba con500 GROWTH_EXISTING_BATCH_CONFLICT al refrescar analítica: un correo del primer lote diario ya pertenecía a otra cuenta. Flutter mostraba error genérico de Internet. El generador conserva el registro previo y el nombre de la nueva identidad, pero desambigua su correo con fecha/posición/intento; conflictos de UUID siguen rechazándose con rollback. El cliente local ahora indica fallo de comunicación con la API sin atribuirlo a Internet.30backend y10Flutter correctos. API local actualizada; cursor avanzó al27nov, lote26nov recuperado20cuentas/4planes/4cobros. Respaldo elder-access-before-20261127T035038Z.json; comparación de TODAS las filas previas en cinco tablas confirma que quedaron intactas. Invitación enviada conserva accepted_at vacío para reintento por usuario; no se manejó su contraseña/token ni se envió otro correo. Sin migración nueva ni Neon.

Implementado por petición del usuario el25nov2026. Sustituye la tarea previamente pospuesta, sin sustituir las32cuentas existentes. Es generación de ejemplos persistidos; no registra usuarios autenticados de la app ni ejecuta cargos en una pasarela.

## Calendario y funcionamiento

- Del26nov al24dic2026 inclusive:29lotes,20cuentas nuevas por lote y4suscripciones de pago(20%). Máximo580altas nuevas y116suscripciones/cobros iniciales nuevos. Si no hay otras altas o bajas, el directorio terminaría con612cuentas registradas.
- Se procesa el día anterior en America/Santiago. Primer lote:26nov, disponible desde27nov con la API encendida. El lote24dic se consolida desde25dic. No se crean cuentas fechadas después del24dic.
- Los workers existentes consultan cada60segundos. Si el computador/API están apagados, no trabajan. Al volver, recuperan los días cerrados pendientes hasta el límite; no necesitan crear un proceso del sistema ni una ruta nueva.
- Hoy25nov sigue habiendo32cuentas,32suscripciones guardadas y64cobros. No se anticipan los ejemplos del calendario.

Cada día incluye cuatro círculos de cuidado independientes, con cinco cuentas por círculo: dos familiares, una cuidadora, un médico y un adulto mayor. El perfil del adulto mayor coincide con la persona cuidada, y los otros roles corresponden a sus vínculos. No se alteran los círculos previos. Los nombres tienen forma de personas y los correos corresponden al nombre; siguen siendo identidades ficticias sin credenciales. Estos correos no autorizan envíos y conservan las protecciones existentes de encuestas.

Las cuatro suscripciones se distribuyen de manera rotativa entre los planes con precio positivo. Se registra un cobro inicial aprobado y un período de30días por suscripción. No se inventan suscripciones para las otras16cuentas. Si no hay ninguna tarifa positiva, se rechaza el lote completo.

## Una fuente para todos los módulos

Directorio, membresías, suscripciones y cobros se guardan en sus tablas existentes. El mismo UUID alimenta analytics_accounts y analytics_usage_accounts; las mismas sesiones alimentan actividad por perfil, funcionalidades y la etapa activa del embudo. En las altas nuevas, la primera actividad ocurre después del registro y antes del cobro; las cuatro cuentas de pago tienen actividad. El resto sigue el criterio determinista de actividad/no actividad del escenario.

Uso comercial lee esas cuentas y el libro financiero compartido con Pagos. Los4planes nuevos diarios no garantizan que el total de suscripciones vigentes suba exactamente4: otras pueden vencer o tener su renovación cancelada. Registradas, activas por uso, vigentes y cobros históricos conservan sus significados propios.

Al recuperar días pendientes se reconstruye la tarifa de la fecha del cobro desde settings.update/plan_prices. El importe histórico permanece; el precio de renovación utiliza la tarifa vigente y, cuando difiere, se conserva payments.reprice para reconstruir cortes históricos. Cambiar precios posteriormente no modifica cobros previos.

## Controles

`ADMIN_DAILY_ACCOUNT_GROWTH_ENABLED` es false por defecto. Además exige entorno dev, directorio ficticio habilitado, escenario unified_analytics preparado y marker daily_account_growth. El override docker-compose.web-preview.yml lo habilita localmente. No cambia `.env`, Neon ni Render.

Preparación local reproducible desde el backend:

```powershell
python -m scripts.prepare_daily_growth
python -m scripts.prepare_daily_growth --apply
docker compose -f docker-compose.yml -f docker-compose.web-preview.yml up -d --build --no-deps api
```

El primer comando revierte la preparación; el segundo guarda respaldo y calendario, sin adelantar cuentas. No usar seed para esta tarea. Para suspender futuras altas, deshabilitar la bandera y recrear solo la API conservando los demás ajustes.

IDs deterministas, cursor por día y transacción única impiden duplicados. El lock unificado precede a cohortes, finanzas y uso. Directorio, pagos, sesiones, agregados y avance del calendario se confirman juntos. Ante colisiones de identidad o datos ajenos, el lote se revierte; no sobrescribe registros. Un día procesado no se repone ni se reinicia después de cancelaciones, reembolsos, desactivaciones o ediciones. Auditoría registra metrics.growth_prepare y metrics.growth_batch; las altas automáticas no se atribuyen a una cuenta del personal.

## Evidencia local

- 38 pruebas dirigidas de altas, vínculos, unificación, pagos, refresco y actividad aprobadas; las 5 de altas se repitieron con comprobación de vistas públicas del cierre final.
- Verificados580nombres/correos únicos,116suscripciones/cobros, límite24dic, corte local, no generación futura, recuperación, flags/entorno, colisión con rollback y conservación de operaciones.
- Resumen/planes/cohortes concilian580cuentas nuevas en el escenario aislado; MRR coincide con las suscripciones y los denominadores de adopción coinciden con activos por perfil para7/30/90días.
- PostgreSQL temporal: dos refrescos simultáneos producen un lote único; recuperación simultánea de tres días sin duplicados y cuenta previa conservada. Base temporal retirada al terminar. Script tests/check_daily_growth_postgres.py rechaza la base habitual.
- Preparación aplicada localmente con respaldo backups/daily-growth-20261126T012825681834Z.json. Huellas de las cinco tablas de negocio idénticas al respaldo después del arranque;32/32/64conservados, cero lotes procesados hoy. API y app web HTTP200; flags analíticos activos, correo/Gemini apagados. Head0023 sin migración nueva.

No se aplicaron fechas futuras sobre la base habitual ni se actualizaron documentos de entrega/RF. La comprobación futura se hizo solo con bases aisladas.
