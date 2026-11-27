"""Comprobar fórmulas comerciales conocidas en LOCAL; --apply confirma con respaldo."""
import argparse
import asyncio
import json
from pathlib import Path
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app import models
from app.config import get_settings
from app.demo_analytics import refresh_demo
from app.routers.metrics_commercial import commercial_summary, plans, registrations
from app.security import now_utc


async def run(apply=False):
    settings = get_settings()
    if settings.environment != 'dev':
        raise ValueError('Solo se permite comprobar el entorno local de desarrollo.')
    # Dirección local fija: nunca usa ADMIN_DATABASE_URL ni el perfil de Neon.
    engine = create_async_engine('postgresql+asyncpg://agecare:agecare@localhost:5432/agecare_admin', hide_parameters=True)
    original = settings.commercial_demo_refresh_enabled
    settings.commercial_demo_refresh_enabled = True
    now = now_utc()
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            before = {}
            for model in (models.MetricsDailyUsers, models.MetricsPlanSnapshot, models.MetricsHourlyUsers):
                before[model.__tablename__] = [dict(row) for row in (await db.execute(select(model.__table__))).mappings()]
            result = await refresh_demo(db, now, force=True)
            if result['status'] != 'updated':
                raise ValueError('No se ha confirmado el conjunto comercial conocido: ' + result['status'])
            await db.flush()
            latest = await db.scalar(select(func.max(models.MetricsPlanSnapshot.as_of)))
            daily = await db.get(models.MetricsDailyUsers, latest)
            cuts = (await db.scalars(select(models.MetricsPlanSnapshot).where(models.MetricsPlanSnapshot.as_of == latest))).all()
            if daily.mrr_clp_eod != sum(row.mrr_clp for row in cuts) or daily.active_users_eod != sum(row.users for row in cuts):
                raise ValueError('Los totales comerciales todavía no coinciden.')
            start = datetime.combine(latest, time.min, tzinfo=ZoneInfo('America/Santiago'))
            hourly = (await db.execute(select(func.sum(models.MetricsHourlyUsers.signups),
                func.sum(models.MetricsHourlyUsers.cancellations)).where(
                    models.MetricsHourlyUsers.ts_hour >= start,
                    models.MetricsHourlyUsers.ts_hour < now))).one()
            if latest == now.astimezone(ZoneInfo('America/Santiago')).date() and tuple(hourly) != (daily.signups, daily.cancellations):
                raise ValueError('El gráfico horario no coincide con las altas y bajas diarias.')
            summary = await commercial_summary(db, 'current_month')
            plan_view = await plans(db)
            chart = await registrations(db, 'current_month')
            if (summary.as_of != plan_view.as_of or summary.mrr_clp != plan_view.totals.mrr_clp
                    or summary.active_users != plan_view.totals.users):
                raise ValueError('Las respuestas de la API no presentan el mismo corte y totales.')
            if summary.new_users is not None and (sum(chart.signups) != summary.new_users or sum(chart.cancellations) != summary.churned_users):
                raise ValueError('El resumen y el gráfico mensual no coinciden.')
            result.update(mrr_clp=summary.mrr_clp, accounts=summary.active_users, paying=summary.paying_users)
            if apply:
                backup = Path('backups') / ('commercial-consistency-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_text(json.dumps(before, default=str, ensure_ascii=False), encoding='utf-8')
                await db.commit()
                result['backup'] = str(backup)
            else:
                await db.rollback()
            print(json.dumps({'applied': apply, **result}, ensure_ascii=False))
    finally:
        settings.commercial_demo_refresh_enabled = original
        await engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    try:
        asyncio.run(run(parser.parse_args().apply))
    except Exception as error:
        print('Comprobación detenida:', type(error).__name__)
        raise SystemExit(1) from None
