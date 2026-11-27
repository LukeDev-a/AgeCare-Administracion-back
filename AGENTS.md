# Backend — guía para agentes

- Ampliación27nov2026: invitación local a ficha existente ya implementada en0025. Habilitar acceso crea cuenta independiente solo al aceptar enlace48h; mantiene paciente y Familiar/owner, sin plan heredado ni cobro. Worker exclusivo app_preview_invitations, correo general apagado. Preservar cifrado, token solo hash, validación de propietario, uso único y límites de reenvío. No enlazar correos existentes ni exponer este recorrido en producción. Ver guía backend/docs/cuentas-app-local.md; supera notas anteriores de invitaciones pendientes.

Lee [docs/CONTEXTO-TECNICO.md](docs/CONTEXTO-TECNICO.md) y [docs/invitaciones-mfa.md](docs/invitaciones-mfa.md). Si tienes el workspace completo, lee también el `AGENTS.md` de su raíz.

## Reglas de implementación

- Ampliación26nov2026: app-preview/patients permite a la cuenta local crear una ficha sin login para adulto mayor y su vínculo Familiar/owner. Reusar AppPatient/AppMembership, no crear otra cuenta/suscripción ni capturar parentesco o clínica. Mantener filtrado por sesión, idempotencia request_id, transacción con auditoría y no asociar círculos ajenos por nombres coincidentes. Invitaciones pendientes; sin migración adicional a0024. Ver docs/cuentas-app-local.md.

- Recorrido local autorizado26nov2026: registro y elección de plan desde Flutter, guía docs/cuentas-app-local.md.0024 añade acceso de presentación separado, nunca credenciales admin ni asignación de contraseña a directorio anterior. Rutas app-preview solo dev/flag/Hostlocal, tokenopaco hasheado y tarifas/versiones del backend. Reutilizar AppAccount/PaymentSubscription/PaymentCharge y locks unificados; no duplicar cobros en reintentos ni inventar beneficios de planes. Cuentas manuales no reciben actividad sintética futura; preservar observaciones reconocidas por preview_activity.session_id. No activar en producción ni alterar RF18revocación por este flujo.

- Nueva decisión25nov2026: altas diarias autorizadas26nov–24dic,20cuentas/4planes por día cerrado. Requiere flag daily_account_growth_enabled y marker preparado explícitamente; comparte transacción/locks del escenario unificado. Las32cuentas son la base inicial, no un límite: no restaurar ese número al crecer. Preservar operaciones e importes históricos, no generar días futuros, no enviar correos ni crear credenciales. Ver docs/altas-diarias.md.

- Decisión posterior25nov2026: todos los indicadores de cuentas, planes, cohortes, actividad y funcionalidades usan el escenario único unified_analytics (32cuentas). No resolver discrepancias con poblaciones diferentes ni restaurar fuentes masivas legadas en rutas públicas. Cuentas sin suscripción no reciben plan automáticamente; conservar importes/historiales y metadata de procedencia interna. Ver docs/analitica-unificada.md, que supera las separaciones de población anteriores.

- Embudo25nov2026: el usuario autoriza alta/actividad de demostración vinculadas por UUID a las32cuentas de Pagos. Preparadorlocal con respaldo/huellas, prefijo/marker propios, sin nuevas identidades/suscripciones/cobros; no mezclar ejemplos masivos previos ni presentar actividad como telemetría móvil. Lectura financiera histórica directa y refresco hasta24dic; mantener lockcohortes antes de financiero. Ver docs/embudo-vinculado.md.

- Desde25nov2026 Pagos y Uso comercial comparten financial_book de app/payment_metrics.py cuando existen suscripciones guardadas. Mantener32identidades y64cobros existentes; precios de renovación actuales desde plan_prices, importes históricos intactos. ConfigPUT sincroniza tarifas/versiones/auditoría en transacción. No volver a usar cantidades/MRR sintéticos anteriores como fuente financiera ni inventar conversión a pago sin vinculación de cohortes. Ver docs/pagos-simulados.md.

- Encuestas reincorporadas24nov2026: ver docs/encuestas-soporte.md.0023 añade support_ticket_surveys, token14d/unarespuesta y cola cifrada. Preservar CSAT histórico y guardia AppAccount ficticia (no envíos), permisos existentes y formulario público sin datos del solicitante. Local migrado con correo/Gemini pausados; no reactivarlos como efecto de una revisión.

- Mantén routers, schemas, modelos y dependencias de seguridad en sus capas existentes.
- Usa `CurrentAdmin` para autenticación y `require(modulo, write=True)` para modificaciones protegidas. Consulta la matriz `READ`/`WRITE` de `app/enums.py`.
- La dependencia `get_db` hace commit al éxito y rollback ante excepciones. Un commit explícito, como el de intentos fallidos de MFA, debe ser deliberado.
- Añade migraciones Alembic para cambios de esquema. No alteres una base real ni ejecutes el seed como parte de una revisión.
- No regeneres claves de cifrado ni reveles tokens, QR, secretos MFA, contraseñas, códigos de recuperación o payloads SMTP.
- Conserva las comprobaciones de cuenta propia, último admin activo y bloqueo de registros en cambios de cuentas.
- Errores de verificación adicional no deben usar 401 para una sesión válida. La gestión MFA usa 422/423; 401 es para autenticación no válida y 403 para falta de permiso.
- Integra mutaciones de negocio con `app/audit.py`, con campos sensibles protegidos. No restaures captura de clics ni eventos HTTP genéricos.
- Fase 17 autoriza también logins correctos/fallidos y GET de conversaciones por página, mediante llamadas explícitas. Lee docs/auditoria-administrativa.md: 0011 y scripts.run_api protegen permisos PostgreSQL; no quitar el trigger ni ejecutar la API como propietario para eludirlos. Conservación mínima de dos años sin purga automática.
- Fase18 conserva datos ficticios autorizados, solo dev+ADMIN_END_USERS_DEMO_ENABLED. Tablas app_accounts/app_patients/app_memberships y modelos AppAccount/AppPatient/AppMembership desde0017; conservar0012 como historial. Nombres de personas/correos Gmail del seed no son credenciales ni autorizan envíos.0017 renombra sin borrar, preserva UUID/vínculos/estados y solo reemplaza nombres y correos originales sin editar. Mantener banderas/etiquetas de procedencia, sin revocación móvil ni integración real. Lee docs/usuarios-pacientes-demo.md.
- 0020 corrige únicamente ejemplos originales del directorio:7 cuentas propias con rol elder y Elvira sin cuenta con familiar Elena. Seed vacío32/8/19; no reejecutarlo sobre registros existentes. Conservar0017 congelada, personalizaciones y pagos; no asociar identidades reales solo por compartir nombre. Ver docs/usuarios-pacientes-demo.md para salvaguardas y evidencia local.

## Verificación

Para contenido de fase 10 lee [contenido-editorial.md](docs/contenido-editorial.md). Worker apagado por defecto; no habilitar ni consumir Gemini real como efecto lateral de pruebas. Migración 0004 y volumen content_audio conservan datos; no sustituir modelos elegidos ni afirmar gratuidad sin proyecto gratuito. Desde19nov2026 el usuario autoriza lectura pública de feed/audio publicados y productos publicados reutilizando rutas existentes; no entregar credenciales admin al móvil ni exponer borradores/diagnósticos. Authorization presente conserva sesión y permisos, sin fallback anónimo. Ver docs/catalogos-moviles.md.

Desde esta carpeta, en PowerShell y con dependencias disponibles:

```powershell
$env:ADMIN_ALLOWS_ORIGINS='http://localhost:3000'
$env:PYTHONDONTWRITEBYTECODE='1'
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short
```

Los tests usan SQLite en memoria y configuración de prueba. No prueban automáticamente migraciones ni concurrencia sobre PostgreSQL de producción. No uses las claves de prueba fuera de los tests.

No es necesario levantar Docker para ejecutar esas pruebas. Para cambios de seguridad prueba permisos, invalidez de tokens, expiración y operaciones rechazadas, además del caso exitoso.
