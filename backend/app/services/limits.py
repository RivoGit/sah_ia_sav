"""Limites d'essais partagées par tous les processus (connexion, inscription, e-mails)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RateLimit


async def hit(session: AsyncSession, key: str, limit: int, seconds: int) -> bool:
    """Compte un essai ; faux quand la limite de la période est dépassée. Enregistré tout de suite."""
    now = datetime.now(UTC)
    until = now + timedelta(seconds=seconds)
    insert = (postgresql if session.get_bind().dialect.name == "postgresql" else sqlite).insert
    over = RateLimit.expires_at <= now
    count = await session.scalar(
        insert(RateLimit).values(key=key[:200], count=1, expires_at=until)
        .on_conflict_do_update(
            index_elements=[RateLimit.key],
            set_={"count": case((over, 1), else_=RateLimit.count + 1),
                  "expires_at": case((over, until), else_=RateLimit.expires_at)},
        )
        .returning(RateLimit.count)
    )
    await session.commit()
    return count <= limit


async def forgive(session: AsyncSession, keys: list[str]) -> None:
    """Essai réussi : il ne compte pas."""
    await session.execute(
        update(RateLimit).where(RateLimit.key.in_([k[:200] for k in keys]), RateLimit.count > 0)
        .values(count=RateLimit.count - 1).execution_options(synchronize_session=False)
    )


async def purge(session: AsyncSession) -> None:
    await session.execute(delete(RateLimit).where(RateLimit.expires_at <= datetime.now(UTC))
                          .execution_options(synchronize_session=False))
    await session.commit()
