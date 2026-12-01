"""Origen e identidad sin alterar registros inmutables ni confundir cuentas app/admin."""
from uuid import UUID
from sqlalchemy import select,or_,func
from app import models

ORIGINS={'console':'Consola de administración','application':'Aplicación AgeCare',
         'system':'Proceso automático','unknown':'Origen no registrado'}
AUTOMATIC={'metrics.growth_prepare','metrics.growth_batch','metrics.unified_prepare',
    'metrics.linked_cohort_prepare','payments.initialize','payments.reprice'}

def uuid(value):
    try:return UUID(str(value))
    except (ValueError,TypeError,AttributeError):return None

def app_reference_filter(account_ids,string_ids):
    return or_(
        models.AuditLog.action.in_(['app_preview.register','app_preview.accept_invite']) & models.AuditLog.entity_id.in_(account_ids),
        models.AuditLog.action.in_(['app_preview.invite','app_preview.patient_create']) & func.replace(models.AuditLog.after['account_id'].as_string(),'-','').in_(string_ids),
        (models.AuditLog.action=='app_preview.subscribe') & models.AuditLog.entity_id.in_(select(models.PaymentSubscription.id).where(models.PaymentSubscription.user_id.in_(account_ids))),
        (models.AuditLog.action=='app_preview.caregiver_apply') & models.AuditLog.entity_id.in_(select(models.CaregiverProfile.id).where(models.CaregiverProfile.app_account_id.in_(account_ids))),
        (models.AuditLog.action=='app_preview.care_request') & models.AuditLog.entity_id.in_(select(models.CareRequest.id).where(models.CareRequest.requester_id.in_(account_ids))),
        (models.AuditLog.action=='app_preview.care_decide') & models.AuditLog.entity_id.in_(select(models.CareRequest.id).join(models.CaregiverProfile,
            models.CaregiverProfile.id==models.CareRequest.caregiver_id).where(models.CaregiverProfile.app_account_id.in_(account_ids))))

def identity(row,recovered=None):
    metadata=row.event_metadata or {}
    if row.actor_id is not None:
        origin='console';name=row.actor_name;role=row.actor_role;app_id=None
    elif metadata.get('origin')=='application' or row.action.startswith('app_preview.'):
        origin='application'
        name=metadata.get('app_account_name')
        app_id=uuid(metadata.get('app_account_id'))
        if not name and recovered:
            app_id,name=recovered
        role='app_user'
    elif metadata.get('origin')=='console' or row.action in ('auth.login','auth.login_failed'):
        origin='console';name=row.actor_name;role=row.actor_role;app_id=None
    elif row.action in AUTOMATIC:
        origin='system';name='Sistema';role='system';app_id=None
    else:
        origin='unknown';name=row.actor_name;role=row.actor_role;app_id=None
    responsible=name or {'application':'Cuenta de la aplicación sin identificar','console':'Cuenta de administración sin nombre' if row.actor_id else 'Sin autenticación',
        'system':'Sistema','unknown':'Sin identidad registrada'}[origin]
    return dict(origin=origin,origin_label=ORIGINS[origin],responsible_label=responsible,
        actor={'admin_id':str(row.actor_id) if row.actor_id else None,'name':name,'role':role,
               'app_account_id':str(app_id) if app_id else None,'identity_recovered':bool(recovered and not metadata.get('app_account_name'))})

async def historical_identities(db,rows):
    """Solo referencias explícitas de cada acción, en consultas por lotes. No inferir por nombre/email."""
    old=[r for r in rows if r.actor_id is None and r.action.startswith('app_preview.')
        and not (r.event_metadata or {}).get('app_account_name')]
    def ids(action):return [r.entity_id for r in old if r.action==action and r.entity_id]
    payments={r.id:r.user_id for r in (await db.scalars(select(models.PaymentSubscription).where(
        models.PaymentSubscription.id.in_(ids('app_preview.subscribe'))))).all()} if ids('app_preview.subscribe') else {}
    request_ids=ids('app_preview.care_request')+ids('app_preview.care_decide')
    requests={r.id:r for r in (await db.scalars(select(models.CareRequest).where(models.CareRequest.id.in_(request_ids)))).all()} if request_ids else {}
    profile_ids=ids('app_preview.caregiver_apply')+[r.caregiver_id for r in requests.values()]
    profiles={r.id:r.app_account_id for r in (await db.scalars(select(models.CaregiverProfile).where(
        models.CaregiverProfile.id.in_(profile_ids)))).all()} if profile_ids else {}
    accounts={}
    for row in old:
        account=None
        if row.action in ('app_preview.register','app_preview.accept_invite'):account=row.entity_id
        elif row.action in ('app_preview.patient_create','app_preview.invite'):account=uuid((row.after or {}).get('account_id'))
        elif row.action=='app_preview.subscribe':account=payments.get(row.entity_id)
        elif row.action=='app_preview.caregiver_apply':account=profiles.get(row.entity_id)
        elif row.entity_id in requests:
            request=requests[row.entity_id]
            account=request.requester_id if row.action=='app_preview.care_request' else profiles.get(request.caregiver_id)
        if account:accounts[row.id]=account
    people={r.id:r.full_name for r in (await db.scalars(select(models.AppAccount).where(models.AppAccount.id.in_(set(accounts.values()))))).all()} if accounts else {}
    return {key:(account,people[account]) for key,account in accounts.items() if account in people}
