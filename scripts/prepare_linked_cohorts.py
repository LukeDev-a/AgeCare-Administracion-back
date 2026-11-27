"""Preparar SOLO el seguimiento local autorizado. Vista previa por defecto; --apply confirma."""
import argparse
import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import models
from app.analytics_models import AnalyticsAccount, AnalyticsActivity, AnalyticsSource
from app.audit import audit
from app.config import get_settings
from app.linked_cohorts import refresh_linked, PREFIX, MARKER
from app.commercial_analytics import cohort_funnel
from app.security import now_utc


async def protected_hashes(db):
    result = {}
    for model in (models.AppAccount, models.AppPatient, models.AppMembership, models.PaymentSubscription, models.PaymentCharge):
        rows = [dict(row) for row in (await db.execute(select(model.__table__).order_by(model.id))).mappings()]
        result[model.__tablename__] = hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()
    return result


async def run(apply=False):
    settings = get_settings()
    if settings.environment != 'dev':
        raise ValueError('LOCAL_DEV_ONLY')
    original = settings.end_users_demo_enabled
    settings.end_users_demo_enabled = True  # Solo este proceso local y explícito.
    engine = create_async_engine('postgresql+asyncpg://agecare:agecare@localhost:5432/agecare_admin', hide_parameters=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            before = await protected_hashes(db)
            backup = {'protected_hashes': before}
            for model in (AnalyticsAccount, AnalyticsActivity):
                backup[model.__tablename__] = [dict(row) for row in (await db.execute(select(model.__table__).where(
                    model.external_id.startswith(PREFIX)))).mappings()]
            marker = await db.get(AnalyticsSource, (MARKER, 'demo'))
            backup['marker'] = None if marker is None else dict(name=marker.name, available_through=marker.available_through,
                updated_at=marker.updated_at, revision=marker.revision)
            result = await refresh_linked(db, prepare=True)
            if result['status'] not in ('updated', 'current'):
                raise ValueError('LINKED_COHORT_NOT_PREPARED')
            view = await cohort_funnel(db)
            if view.cohort_source != 'linked_directory_demo':
                raise ValueError('LINKED_COHORT_NOT_SELECTED')
            if before != await protected_hashes(db):
                raise ValueError('PROTECTED_DATA_CHANGED')
            report = dict(applied=apply, **result, selected_month=view.cohort_month,
                stages=[dict(stage=row.stage, accounts=row.users) for row in view.stages],
                cohorts=[row.model_dump() for row in view.cohorts])
            if apply:
                target = Path('backups')/('linked-cohorts-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(backup, default=str, ensure_ascii=False), encoding='utf-8')
                if result['status'] == 'updated':
                    request = Request({'type':'http','method':'POST','path':'/local/linked-cohorts','headers':[],
                        'client':('127.0.0.1',0)})
                    await audit(db, request, 'metrics.linked_cohort_prepare', 'analytics_cohort_dataset',
                        after={'name':'Seguimiento de cuentas y suscripciones', 'accounts':result['accounts'],
                            'data_origin':'demo', 'note':'Actividad de demostración autorizada; cobros históricos conservados.'})
                await db.commit()
                report['backup'] = str(target)
            else:
                await db.rollback()
            print(json.dumps(report, ensure_ascii=False))
    finally:
        settings.end_users_demo_enabled = original
        await engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    try:
        asyncio.run(run(parser.parse_args().apply))
    except Exception as error:
        print('Preparación detenida:', type(error).__name__)
        raise SystemExit(1) from None
