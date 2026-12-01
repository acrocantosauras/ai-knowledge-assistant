"""Per-user daily question limit, to bound AI provider cost."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models.daily_question_usage import DailyQuestionUsage


def today_utc() -> date:
    return datetime.now(UTC).date()


async def try_consume_question(
    session: AsyncSession, user_id: UUID, limit: int
) -> bool:
    """Count one question if the user is still under `limit` today.

    A single upsert does the check and the increment, so simultaneous requests
    cannot pass the limit. Commits immediately: a question whose answer later
    fails still counts, because the provider may already have charged for it.
    """
    statement = (
        insert(DailyQuestionUsage)
        .values(user_id=user_id, day=today_utc(), question_count=1)
        .on_conflict_do_update(
            index_elements=["user_id", "day"],
            set_={"question_count": DailyQuestionUsage.question_count + 1},
            where=DailyQuestionUsage.question_count < limit,
        )
        .returning(DailyQuestionUsage.question_count)
    )
    counted = (await session.execute(statement)).scalar_one_or_none()
    await session.commit()
    return counted is not None


async def enforce_daily_question_limit(session: AsyncSession, user_id: UUID) -> None:
    """Count one question, or raise 429 when today's allowance is used up."""
    limit = get_settings().daily_question_limit
    if not await try_consume_question(session, user_id, limit):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Daily question limit reached ({limit}). It resets at midnight UTC."
            ),
        )
