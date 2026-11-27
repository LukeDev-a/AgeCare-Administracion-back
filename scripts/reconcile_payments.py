"""Conciliar precios de renovación locales; histórico de cobros intacto. Vista previa por defecto."""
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
from app.payment_metrics import synchronize_prices, prices
from app.routers.payments import result
from app.routers.metrics_commercial import commercial_summary, plans


async def run(apply=False):
    if get_settings().environment != 'dev':
        raise ValueError('LOCAL_DEV_ONLY')
    engine = create_async_engine('postgresql+asyncpg://agecare:agecare@localhost:5432/agecare_admin', hide_parameters=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            backup = {}
            for model in (models.PaymentSubscription, models.PaymentCharge):
                backup[model.__tablename__] = [dict(row) for row in (await db.execute(select(model.__table__).order_by(model.id))).mappings()]
            request = Request({'type': 'http', 'method': 'POST', 'path': '/local/reconcile-payments',
                'headers': [], 'client': ('127.0.0.1', 0)})
            changed = await synchronize_prices(db, request,
                reason='Conciliación autorizada de tarifas de renovación con Configuración; cobros históricos conservados.')
            actual_charges = [dict(row) for row in (await db.execute(select(models.PaymentCharge.__table__).order_by(models.PaymentCharge.id))).mappings()]
            if actual_charges != backup['payment_charges']:
                raise ValueError('CHARGE_HISTORY_CHANGED')
            data = await result(db)
            summary = await commercial_summary(db, 'current_month')
            plan_view = await plans(db)
            if (summary.mrr_clp != data['summary']['mrr'] or plan_view.totals.mrr_clp != data['summary']['mrr']
                    or summary.paying_users != data['summary']['active']
                    or sum(row.users for row in plan_view.plans if row.plan_code != 'free') != summary.paying_users):
                raise ValueError('FINANCIAL_VIEWS_DISAGREE')
            report = dict(applied=apply, repriced=changed, subscriptions=len(data['subscriptions']),
                charges=len(data['charges']), prices=await prices(db), summary=data['summary'])
            if apply:
                target = Path('backups') / ('payment-consistency-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(backup, default=str, ensure_ascii=False), encoding='utf-8')
                await db.commit()
                report['backup'] = str(target)
            else:
                await db.rollback()
            print(json.dumps(report, ensure_ascii=False))
    finally:
        await engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    try:
        asyncio.run(run(parser.parse_args().apply))
    except Exception as error:
        print('Conciliación detenida:', type(error).__name__)
        raise SystemExit(1) from None
