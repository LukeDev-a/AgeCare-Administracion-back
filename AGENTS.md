# Backend — guía para agentes

- Encuesta app1dic2026: POST /support/tickets/{id}/survey reutilizado para responder con sesión del solicitante y expires_at de la emisión; personal conserva solicitar/reintentar sin cuerpo. GETdetalle solo devuelve encuesta/resultado propios, sin token/entrega/notas. Escritura común con correo y lockticket→survey evita duplicados; reapertura invalida pendiente, resultado previo se conserva. Ver docs/encuestas-soporte.md. Sin migración; no activar proveedores ni publicar sesiones locales. UIretira Correo recibido sin borrar historial/contrato previo.

- Cuidado30nov2026: solicitudes locales implementadas (0027), ver docs/solicitudes-cuidado-local.md del backend. Solo Familiar responsable envía, solo titular del perfil acepta/rechaza; aceptación añade caregiver/noowner a misma ficha y conserva roles previos. No sobrescribir membresías, inferir vínculos por correo ni entregar datos de invitación a no propietarios. Clasificación analítica mutable solo en identidades manuales sin actividad sintética. Neon sigue0025, no desplegar sin migraciones separadas.

- Cuidadoras30nov2026: flujo local de postulación/archivos y revisión manual implementado, ver backend/docs/cuidadoras-app-local.md.0026, documentos cifrados/privados solo Admin-Editor, verificación por archivo con versión/motivo/confirmación y aprobación separada. No volver a afirmar verificación solo externa. No enlazar perfiles precargados por correo ni crear cuenta/plan/paciente al postular. Neon sigue0025; migrar por separado antes de publicar. Mantener clave estable, permisos y archivos fuera del catálogo/auditoría.

- Cuidadoras29nov2026: GET marketplace/caregivers admite lectura pública solo approved con CaregiverPublicOut, sin correo/notas/motivos/revisor; Authorization presente conserva permisos. Detalle reutiliza filtro caregiver_id, especialidad antes de paginación. Flutter CONNECT_ADMIN_CATALOGS usa datos de consola, revalida al actualizar, sin contacto/reseñas simuladas. Creación de cuentas/postulación sigue pendiente; sin nueva migración. Ver docs/catalogos-moviles.md del backend.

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

- Médicos30nov2026: flujo local en0028 reutiliza perfiles/documentos/solicitudes con profession=doctor y membresía doctor por ficha. Revisión médica solo Admin; preservar Admin/Editor de cuidadoras. Ver docs/medicos-app-local.md del backend. Mantener número de registro/documentos privados, aprobación manual separada, confirmación/versiones y origen de auditoría. Local0028; Neon0025. Un perfil profesional por cuenta; no convertir cuidadoras existentes ni enlazar por correo.

- Soporte app30nov2026: cinco accesos existentes tickets/lista/detalle/conversación admiten sesión opaca solo local/dev y proyección propia; ver docs/soporte-app-local.md. POST replies admite respuesta pública del solicitante con DTO estricto/UUID idempotente y lock; no extender a resúmenes/agentes/PATCH/notas internas. Reabrir waiting_user/resolved a in_progress al responder, revocar encuesta pendiente y no contar mensaje de usuario como primera respuesta del personal. CanalApp/identidad/prioridad impuestos; numeraciónPG serializada y creación idempotente. Correo es registro manual, sin lectura/envío automático; no asociar por coincidencia de email al consultar. Privacidad de notas/conteos y MFA/permisos del personal intactos. Sin migración, local0028; no publicar recorrido de desarrollo como autenticación real.

- Encuestas30nov2026: no tratar toda AppAccount como ficticia. AppPreviewAccess distingue registro/activación del recorrido local; sin acceso se mantiene demo_recipient. Con acceso exige cuenta activa/correo coincidente al encolar y entregar. Enviar encuesta intenta solo el ticket/destinatario solicitados, sin activar mailworker general ni consumir otras colas. Ver docs/encuestas-soporte.md; pruebas con transporte simulado, no envíos reales por agente ni migraciones.

- Correo tickets30nov2026: ver docs/tickets-correo-local.md.0029 conserva mensajes históricos legacy/not_requested y añade origen/registrador/entrega cifrada. Guardar con envío o registrar correo recibido requiere UUID/confirmación; reintento existente POSTreplies separado, solo Admin/Soporte. Nunca enviar notas, mensajes app o transcripciones entrantes. Reclamar sending antes de transporte y no repetir automáticamente un estado incierto. Sin worker nuevo/lectura de buzón ni envíos retroactivos. Local0029 con doce tablas previas intactas; Neon0025. Mantener guardia de ejemplos y comprobación de cuenta/correo antes de enviar. No registrar payload/cuerpo/secretos en auditoría ni mostrar estado interno de entrega al móvil.
