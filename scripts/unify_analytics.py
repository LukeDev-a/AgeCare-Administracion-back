"""Aplicar el escenario único LOCAL con respaldo; vista previa y rollback por defecto."""
import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import models
from app.config import get_settings
from app.audit import audit
from app.unified_analytics import refresh_unified
from app.routers.metrics_commercial import commercial_summary, registrations, plans, funnel
from app.routers.metrics_roles import roles_summary
from app.routers.metrics_features import adoption
from scripts.prepare_linked_cohorts import protected_hashes


async def run(apply=False):
    settings = get_settings()
    if settings.environment != 'dev':
        raise ValueError('LOCAL_DEV_ONLY')
    previous = settings.end_users_demo_enabled
    settings.end_users_demo_enabled = True
    engine = create_async_engine('postgresql+asyncpg://agecare:agecare@localhost:5432/agecare_admin', hide_parameters=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            protected = await protected_hashes(db)
            backup = {'protected_hashes':protected}
            for model in (models.RoleActivityWindow, models.RoleWeeklyActive, models.FeatureUsageWindow):
                backup[model.__tablename__] = [dict(row) for row in (await db.execute(select(model.__table__))).mappings()]
            result = await refresh_unified(db, prepare=True)
            if result['status'] not in ('updated','current'):
                raise ValueError('SCENARIO_NOT_PREPARED')
            year = await commercial_summary(db,'ytd')
            month = await commercial_summary(db,'current_month')
            chart = await registrations(db,'current_month')
            mix = await plans(db)
            cohort = await funnel(db)
            activity = await roles_summary(db,30)
            matrix = await adoption(db,30)
            if (sum(row.users for row in mix.plans) != year.registered_users
                    or sum(row.accounts for row in cohort.cohorts) != year.registered_users
                    or cohort.downloads != year.downloads
                    or mix.totals.mrr_clp != year.mrr_clp
                    or year.new_users-year.churned_users != year.active_users
                    or sum(chart.signups) != month.new_users or sum(chart.cancellations) != month.churned_users
                    or sum(row.active_users for row in activity.roles) > year.registered_users):
                raise ValueError('SCENARIO_TOTALS_DISAGREE')
            denominators = {row.role:row.active_users for row in activity.roles}
            if any(cell.active_users != denominators[cell.role] or not 0 <= cell.users <= cell.active_users
                    for row in matrix.features for cell in row.calculation_details if cell.applicable):
                raise ValueError('SCENARIO_ADOPTION_DISAGREES')
            if protected != await protected_hashes(db):
                raise ValueError('BUSINESS_DATA_CHANGED')
            report = dict(applied=apply, **result, registered=year.registered_users, enabled=year.active_users,
                year_signups=year.new_users, year_departures=year.churned_users, downloads=year.downloads,
                month_signups=month.new_users, paying=year.paying_users, mrr=year.mrr_clp,
                active_profiles={row.role.value:row.active_users for row in activity.roles},
                cohorts=[row.model_dump() for row in cohort.cohorts])
            if apply:
                target = Path('backups')/('unified-analytics-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(backup, default=str, ensure_ascii=False),encoding='utf-8')
                if result['status'] == 'updated':
                    request = Request({'type':'http','method':'POST','path':'/local/unify-analytics',
                        'headers':[],'client':('127.0.0.1',0)})
                    await audit(db,request,'metrics.unified_prepare','analytics_cohort_dataset',
                        after={'name':'Escenario unificado de analítica','accounts':year.registered_users,
                            'note':'Mismas cuentas, suscripciones y sesiones; datos históricos conservados.'})
                await db.commit()
                report['backup'] = str(target)
            else:
                await db.rollback()
            print(json.dumps(report,ensure_ascii=False))
    finally:
        settings.end_users_demo_enabled = previous
        await engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    try:
        asyncio.run(run(parser.parse_args().apply))
    except Exception as error:
        print('Unificación detenida:',type(error).__name__)
        if type(error) is ValueError and str(error).isupper():
            print(str(error))
        raise SystemExit(1) from None
