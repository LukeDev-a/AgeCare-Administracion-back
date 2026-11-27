"""Concurrencia SOLO en una base PostgreSQL temporal vacía agecare_growth_check_*.

ADMIN_DATABASE_URL debe apuntar explícitamente a esa base; no usa la habitual.
No realiza envíos ni aplica seeds.
"""
import asyncio
from datetime import timedelta
from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import models
from app.config import get_settings
from app.database import Base
from app.daily_account_growth import prepare_growth, boundary, START
from app.unified_analytics import refresh_unified


async def main():
    settings = get_settings()
    engine = create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.database.startswith('agecare_growth_check_')
    assert engine.url.database != 'agecare_admin' and engine.url.host == 'db'
    settings.environment = 'dev'
    settings.end_users_demo_enabled = settings.daily_account_growth_enabled = True
    factory = async_sessionmaker(engine,expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            assert not await connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as db:
            db.add(models.Feature(feature_key='feature',name='Actividad',applicable_roles=['family','caregiver','elder','doctor']))
            original = models.AppAccount(full_name='Persona conservada',email='conservada@example.test',
                                         is_active=True,created_at=boundary(START)-timedelta(days=10))
            db.add(original)
            await db.flush()
            original_id = original.id
            await refresh_unified(db,boundary(START),prepare=True)
            await prepare_growth(db,boundary(START))
            await db.commit()
        async def update(at):
            async with factory() as db:
                async with db.begin():
                    return await refresh_unified(db,at)
        first = boundary(START+timedelta(days=1))
        await asyncio.wait_for(asyncio.gather(update(first),update(first)),timeout=60)
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.AppAccount)) == 21
            assert await db.scalar(select(func.count()).select_from(models.PaymentCharge)) == 4
            assert await db.scalar(select(func.count()).select_from(models.AuditLog).where(models.AuditLog.action=='metrics.growth_batch')) == 1
        catchup = boundary(START+timedelta(days=4))
        await asyncio.wait_for(asyncio.gather(update(catchup),update(catchup)),timeout=60)
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.AppAccount)) == 81
            assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription)) == 16
            assert await db.scalar(select(func.count()).select_from(models.PaymentCharge)) == 16
            assert await db.scalar(select(func.count()).select_from(models.AppMembership)) == 80
            person = await db.get(models.AppAccount,original_id)
            assert person.full_name == 'Persona conservada' and person.is_active
        print('PostgreSQL OK: dos ejecuciones simultáneas, recuperación de tres días, sin duplicados; cuenta original conservada.')
    finally:
        await engine.dispose()


if __name__ == '__main__':
    asyncio.run(main())
