"""File d'attente des bons, tenue par la base : plusieurs processus se partagent le travail.

Un bon pris porte une échéance (`busy_until`) repoussée tant que le processus travaille. S'il s'arrête
brutalement, l'échéance passe et un autre reprend le bon là où il en était : les pages déjà lues ne sont
ni relues ni débitées deux fois.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import ImportBatch, ImportStatus

LEASE = timedelta(minutes=2)
RENEW_EVERY = 30  # secondes
MAX_ATTEMPTS = 3
APPLY_LEASE = timedelta(minutes=5)


def now() -> datetime:
    return datetime.now(UTC)


def _taken() -> dict:
    at = now()
    return {"status": ImportStatus.processing, "busy_until": at + LEASE, "attempts": ImportBatch.attempts + 1,
            "error": None, "started_at": at, "finished_at": None}


async def _take(session: AsyncSession, *conditions) -> int | None:
    attempt = await session.scalar(
        update(ImportBatch).where(*conditions).values(**_taken()).returning(ImportBatch.attempts)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return attempt


async def claim(session: AsyncSession, import_id: uuid.UUID) -> int | None:
    """Prend ce bon s'il attend ; renvoie le numéro de l'essai, ou None s'il est déjà pris."""
    return await _take(session, ImportBatch.id == import_id, ImportBatch.status == ImportStatus.queued)


async def claim_next(session: AsyncSession) -> tuple[uuid.UUID, int] | None:
    """Prend le prochain bon, en servant d'abord les organisations qui en ont le moins en cours."""
    at = now()
    active = [ImportStatus.queued, ImportStatus.processing]
    other = aliased(ImportBatch)
    running = (
        select(other.tenant_id, func.count().label("n"))
        .where(other.status == ImportStatus.processing, other.busy_until > at)
        .group_by(other.tenant_id).subquery()
    )
    free = or_(
        ImportBatch.status == ImportStatus.queued,
        and_(ImportBatch.status == ImportStatus.processing,
             or_(ImportBatch.busy_until.is_(None), ImportBatch.busy_until <= at)),
    )
    import_id = await session.scalar(
        select(ImportBatch.id)
        .outerjoin(running, running.c.tenant_id == ImportBatch.tenant_id)
        .where(ImportBatch.status.in_(active), free)
        .order_by(func.coalesce(running.c.n, 0), ImportBatch.queued_at)
        .limit(1)
        .with_for_update(of=ImportBatch, skip_locked=True)
    )
    if import_id is None:
        await session.rollback()
        return None
    attempt = await _take(session, ImportBatch.id == import_id)
    return import_id, attempt or 1


async def renew(session: AsyncSession, import_id: uuid.UUID, attempt: int) -> bool:
    """Repousse l'échéance ; faux si le bon a été repris par un autre processus."""
    done = await session.execute(
        update(ImportBatch)
        .where(ImportBatch.id == import_id, ImportBatch.attempts == attempt,
               ImportBatch.status == ImportStatus.processing)
        .values(busy_until=now() + LEASE).execution_options(synchronize_session=False)
    )
    await session.commit()
    return done.rowcount == 1


async def give_back(session: AsyncSession, import_id: uuid.UUID, attempt: int) -> None:
    """Arrêt normal du processus : le bon retourne dans la file, l'essai ne compte pas."""
    await session.execute(
        update(ImportBatch)
        .where(ImportBatch.id == import_id, ImportBatch.attempts == attempt,
               ImportBatch.status == ImportStatus.processing)
        .values(status=ImportStatus.queued, busy_until=None, attempts=attempt - 1)
        .execution_options(synchronize_session=False)
    )
    await session.commit()


# --- Envoi des statuts à la boutique : un seul à la fois par bon ---------------------------------


async def hold(session: AsyncSession, import_id: uuid.UUID) -> bool:
    """Réserve le bon pour l'envoi des statuts ; faux si un autre envoi est en cours."""
    done = await session.execute(
        update(ImportBatch)
        .where(ImportBatch.id == import_id, or_(ImportBatch.busy_until.is_(None), ImportBatch.busy_until <= now()))
        .values(busy_until=now() + APPLY_LEASE).execution_options(synchronize_session=False)
    )
    await session.commit()
    return done.rowcount == 1


async def release(session: AsyncSession, import_id: uuid.UUID) -> None:
    await session.execute(
        update(ImportBatch).where(ImportBatch.id == import_id)
        .values(busy_until=None).execution_options(synchronize_session=False)
    )
    await session.commit()
