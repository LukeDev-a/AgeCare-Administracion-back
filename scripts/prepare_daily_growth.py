"""Activar el calendario local de altas; vista previa por defecto, sin crear días futuros."""
import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import models
from app.config import get_settings
from app.daily_account_growth import prepare_growth, START, END, MARKER
from app.analytics_models import AnalyticsSource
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
            before = await protected_hashes(db)
            backup = {'protected_hashes':before}
            for model in (models.AppAccount,models.AppPatient,models.AppMembership,models.PaymentSubscription,models.PaymentCharge):
                backup[model.__tablename__] = [dict(row) for row in (await db.execute(select(model.__table__))).mappings()]
            existing = await db.get(AnalyticsSource,(MARKER,'demo'))
            await prepare_growth(db)
            if before != await protected_hashes(db):
                raise ValueError('GROWTH_PREPARATION_CHANGED_BUSINESS_DATA')
            report = dict(applied=apply,start=str(START),end=str(END),accounts_per_day=20,paid_per_day=4,
                          scheduled_days=(END-START).days+1,already_prepared=existing is not None)
            if apply:
                target = Path('backups')/('daily-growth-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(json.dumps(backup,default=str,ensure_ascii=False),encoding='utf-8')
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
        print('Preparación detenida:',type(error).__name__)
        if isinstance(error,ValueError) and str(error).isupper():
            print(str(error))
        raise SystemExit(1) from None
