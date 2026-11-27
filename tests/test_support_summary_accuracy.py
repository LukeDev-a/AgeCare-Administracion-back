from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.database import Base
from app.models import Ticket
from app.routers import support


@pytest.mark.asyncio
async def test_support_distinguishes_missing_answers_zero_and_adjacent_periods(monkeypatch):
    now = datetime(2026, 11, 25, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(support, 'now_utc', lambda: now)
    engine = create_async_engine('sqlite+aiosqlite://')
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine)() as db:
            empty = await support.support_summary(db)
            assert empty.first_response_hours_avg is None
            assert empty.deltas.open_wow is None
            for number, created in enumerate((now - timedelta(days=30), now - timedelta(days=40)), 1):
                db.add(Ticket(number=number, subject='Caso aislado', description='Sin envío',
                    requester_name='Persona', requester_email='persona@example.test', category='other',
                    priority='medium', status='resolved', channel='console', created_at=created,
                    first_response_at=created, resolved_at=created))
            await db.flush()
            result = await support.support_summary(db)
            assert result.first_response_hours_avg == 0
            assert result.deltas.first_response_mom_hours == 0
            assert result.resolved_30d == 1
            assert result.deltas.resolved_mom_pct == 0  # El límite pertenece solo al período actual.
    finally:
        await engine.dispose()
