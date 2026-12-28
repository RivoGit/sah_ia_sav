"""Crédits : 1 crédit = 1 page lue par l'IA.

Un crédit est débité juste avant la lecture d'une page et rendu si elle échoue.
Les lots qui expirent le plus tôt (crédits mensuels) sont consommés en premier.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import Plan
from app.models import (
    CreditBucket,
    CreditMovement,
    CreditSource,
    ImportBatch,
    ImportPage,
    Membership,
    MovementKind,
    PageStatus,
    PlanCode,
    Role,
    Shop,
    Subscription,
    SubscriptionStatus,
    Tenant,
    User,
)
from app.services import platform

# Marque les pages lues par l'organisation de l'administrateur de la plateforme : comptées, jamais décomptées.
UNLIMITED = "Crédits illimités (administrateur de la plateforme)"
NO_CREDIT = "Crédits épuisés : rechargez votre compte (Abonnement) puis relancez l'import."


class InsufficientCredits(Exception):
    def __init__(self, needed: int, available: int) -> None:
        self.needed, self.available = needed, available
        super().__init__(
            f"Crédits insuffisants : il faut {needed} crédit(s) (1 par page) et il en reste {available}. "
            "Rechargez votre compte dans « Abonnement »."
        )


def now() -> datetime:
    return datetime.now(UTC)


def aware(value: datetime | None) -> datetime | None:
    # SQLite (tests) relit les dates sans fuseau.
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _usable(at: datetime):
    return or_(CreditBucket.expires_at.is_(None), CreditBucket.expires_at > at)


async def account_of(session: AsyncSession, tenant_id: uuid.UUID) -> uuid.UUID:
    """Organisation qui porte l'abonnement et les crédits : celle-ci, ou celle à laquelle elle est rattachée."""
    return await session.scalar(select(Tenant.parent_id).where(Tenant.id == tenant_id)) or tenant_id


def group_of(account_id: uuid.UUID):
    """Toutes les organisations qui partagent cet abonnement."""
    return select(Tenant.id).where(or_(Tenant.id == account_id, Tenant.parent_id == account_id))


PLATFORM_OWNER = (Membership.role == Role.owner, Membership.is_active, User.is_superadmin, User.is_active)


async def is_unlimited(session: AsyncSession, tenant_id: uuid.UUID) -> bool:
    """Vrai pour une organisation dont le propriétaire est administrateur de la plateforme."""
    tenant_id = await account_of(session, tenant_id)
    return bool(await session.scalar(select(exists().where(
        Membership.tenant_id == tenant_id, User.id == Membership.user_id, *PLATFORM_OWNER
    ))))


async def balance(session: AsyncSession, tenant_id: uuid.UUID) -> int:
    tenant_id = await account_of(session, tenant_id)
    total = await session.scalar(
        select(func.coalesce(func.sum(CreditBucket.remaining), 0)).where(
            CreditBucket.tenant_id == tenant_id, CreditBucket.remaining > 0, _usable(now())
        )
    )
    return int(total or 0)


async def usable_buckets(session: AsyncSession, tenant_id: uuid.UUID) -> list[CreditBucket]:
    tenant_id = await account_of(session, tenant_id)
    rows = await session.scalars(
        select(CreditBucket)
        .where(CreditBucket.tenant_id == tenant_id, CreditBucket.remaining > 0, _usable(now()))
        .order_by(CreditBucket.expires_at.is_(None), CreditBucket.expires_at, CreditBucket.created_at)
    )
    return list(rows)


async def ensure_available(session: AsyncSession, tenant_id: uuid.UUID, needed: int) -> None:
    available = await balance(session, tenant_id)
    if needed > available and not await is_unlimited(session, tenant_id):
        raise InsufficientCredits(needed, available)


async def grant(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    amount: int,
    source: CreditSource,
    *,
    expires_at: datetime | None = None,
    reference: str | None = None,
    note: str | None = None,
    user_id: uuid.UUID | None = None,
) -> CreditBucket | None:
    """Ajoute un lot. Avec une référence déjà utilisée, ne fait rien (renvoie None)."""
    if amount <= 0:
        return None
    if reference and await session.scalar(select(CreditBucket.id).where(CreditBucket.reference == reference)):
        return None
    tenant_id = await account_of(session, tenant_id)
    bucket = CreditBucket(
        tenant_id=tenant_id, source=source, granted=amount, remaining=amount,
        expires_at=expires_at, reference=reference, note=note, created_by=user_id,
    )
    session.add(bucket)
    await session.flush()
    session.add(CreditMovement(
        tenant_id=tenant_id, bucket_id=bucket.id, kind=MovementKind.grant, amount=amount,
        user_id=user_id, note=note,
    ))
    return bucket


async def debit_page(session: AsyncSession, batch: ImportBatch, page: ImportPage) -> bool:
    """Débite un crédit pour lire cette page. Faux si le solde est épuisé."""
    if page.charged:
        return True
    if await is_unlimited(session, batch.tenant_id):
        page.charged = True
        session.add(CreditMovement(
            tenant_id=batch.tenant_id, kind=MovementKind.debit, amount=-1, note=UNLIMITED,
            import_id=batch.id, page_number=page.page_number, user_id=batch.created_by,
        ))
        return True
    account_id = await account_of(session, batch.tenant_id)
    bucket = None
    for _ in range(5):
        bucket = await session.scalar(
            select(CreditBucket)
            .where(CreditBucket.tenant_id == account_id, CreditBucket.remaining > 0, _usable(now()))
            .order_by(CreditBucket.expires_at.is_(None), CreditBucket.expires_at, CreditBucket.created_at)
            .limit(1)
            .with_for_update()  # deux imports en parallèle ne dépensent pas le même crédit
            .execution_options(populate_existing=True)
        )
        # Lot vidé par un autre import pendant l'attente : un autre lot peut rester.
        if bucket is not None or await balance(session, account_id) == 0:
            break
    if bucket is None:
        return False
    bucket.remaining -= 1
    page.charged = True
    session.add(CreditMovement(
        tenant_id=batch.tenant_id, bucket_id=bucket.id, kind=MovementKind.debit, amount=-1,
        import_id=batch.id, page_number=page.page_number, user_id=batch.created_by,
    ))
    return True


async def refund_page(session: AsyncSession, batch: ImportBatch, page: ImportPage, note: str) -> None:
    """Rend le crédit d'une page qui n'a pas pu être lue, dans le lot d'où il venait."""
    if not page.charged:
        return
    page.charged = False
    debit = await session.scalar(
        select(CreditMovement)
        .where(
            CreditMovement.import_id == batch.id,
            CreditMovement.page_number == page.page_number,
            CreditMovement.kind == MovementKind.debit,
        )
        .order_by(CreditMovement.created_at.desc())
        .limit(1)
    )
    if debit and debit.note == UNLIMITED:  # rien n'avait été décompté
        session.add(CreditMovement(
            tenant_id=batch.tenant_id, kind=MovementKind.refund, amount=1,
            import_id=batch.id, page_number=page.page_number, note=note[:300],
        ))
        return
    bucket = (
        # Relu et verrouillé : un autre import a pu dépenser dans ce lot depuis.
        await session.get(CreditBucket, debit.bucket_id, with_for_update=True, populate_existing=True)
        if debit and debit.bucket_id else None
    )
    if bucket is None or (bucket.expires_at and aware(bucket.expires_at) <= now()):
        # Lot supprimé ou expiré entre-temps : le crédit rendu reste utilisable 30 jours.
        bucket = CreditBucket(
            tenant_id=await account_of(session, batch.tenant_id), source=CreditSource.refund, granted=0, remaining=0,
            expires_at=now() + timedelta(days=30), note="Crédits rendus",
        )
        session.add(bucket)
        await session.flush()
    bucket.remaining += 1
    session.add(CreditMovement(
        tenant_id=batch.tenant_id, bucket_id=bucket.id, kind=MovementKind.refund, amount=1,
        import_id=batch.id, page_number=page.page_number, note=note[:300],
    ))


async def refund_unfinished(session: AsyncSession, batch: ImportBatch, note: str) -> int:
    """Rend les crédits des pages débitées mais pas lues (arrêt du serveur, erreur)."""
    count = 0
    for page in batch.pages:
        if page.charged and page.status != PageStatus.extracted:
            await refund_page(session, batch, page, note)
            count += 1
    return count


async def pages_used_since(session: AsyncSession, tenant_id: uuid.UUID, since: datetime) -> int:
    """Pages lues avec cet abonnement, toutes ses organisations comprises."""
    account_id = await account_of(session, tenant_id)
    total = await session.scalar(
        select(func.coalesce(func.sum(CreditMovement.amount), 0)).where(
            CreditMovement.tenant_id.in_(group_of(account_id)),
            CreditMovement.kind.in_([MovementKind.debit, MovementKind.refund]),
            CreditMovement.created_at >= since,
        )
    )
    return -int(total or 0)


def month_start(at: datetime | None = None) -> datetime:
    at = at or now()
    return at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


# --- Formule et limites -------------------------------------------------------------------


@dataclass
class Limits:
    plan: Plan
    pages_per_month: int | None
    max_shops: int | None
    max_users: int | None
    # À créer en plus de la première : autant que d'utilisateurs, aucune en essai ; None = sans limite.
    max_organisations: int | None
    active: bool  # formule en cours (sinon limites de l'essai)


async def get_subscription(session: AsyncSession, tenant_id: uuid.UUID) -> Subscription:
    """Formule de l'organisation ; une organisation sans ligne est considérée en essai."""
    tenant_id = await account_of(session, tenant_id)
    sub = await session.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id))
    if sub is None:
        sub = Subscription(tenant_id=tenant_id, plan=PlanCode.trial, status=SubscriptionStatus.trialing)
        session.add(sub)
        await session.flush()
    return sub


def limits_of(sub: Subscription, plans: dict[PlanCode, Plan]) -> Limits:
    active = sub.status != SubscriptionStatus.canceled
    plan = plans[sub.plan if active else PlanCode.trial]
    max_users = sub.custom_max_users if active and sub.custom_max_users is not None else plan.max_users
    return Limits(
        plan=plan,
        pages_per_month=(sub.custom_pages_per_month if active and sub.custom_pages_per_month is not None
                         else plan.pages_per_month),
        max_shops=sub.custom_max_shops if active and sub.custom_max_shops is not None else plan.max_shops,
        max_users=max_users,
        max_organisations=max_users if plan.max_organisations != 0 else 0,
        active=active,
    )


class LimitReached(Exception):
    pass


async def shops_used(session: AsyncSession, account_id: uuid.UUID) -> int:
    return await session.scalar(
        select(func.count()).select_from(Shop).where(Shop.tenant_id.in_(group_of(account_id)))
    ) or 0


async def users_used(session: AsyncSession, account_id: uuid.UUID, *, without: uuid.UUID | None = None) -> int:
    """Personnes actives : la même dans plusieurs organisations du groupe ne compte qu'une fois."""
    return await session.scalar(
        select(func.count(Membership.user_id.distinct())).where(
            Membership.tenant_id.in_(group_of(account_id)), Membership.is_active.is_(True),
            *([Membership.user_id != without] if without else []),
        )
    ) or 0


async def organisations_used(session: AsyncSession, account_id: uuid.UUID) -> int:
    return await session.scalar(select(func.count()).select_from(Tenant).where(Tenant.parent_id == account_id)) or 0


async def check_limit(
    session: AsyncSession, tenant_id: uuid.UUID, what: str, user_id: uuid.UUID | None = None
) -> None:
    """Refuse un ajout de plus (« shops », « users » ou « organisations ») que la formule ne permet pas."""
    plans = (await platform.load(session)).plans
    account_id = await account_of(session, tenant_id)
    limits = limits_of(await get_subscription(session, account_id), plans)
    if what == "shops":
        maximum, current, label = limits.max_shops, await shops_used(session, account_id), "boutique(s)"
    elif what == "users":
        maximum, current = limits.max_users, await users_used(session, account_id, without=user_id)
        label = "utilisateur(s) actif(s)"
    else:
        maximum, current = limits.max_organisations, await organisations_used(session, account_id)
        label = "organisation(s) supplémentaire(s)"
        if maximum is not None and await is_unlimited(session, account_id):
            maximum = None
        if maximum == 0:
            raise LimitReached(
                f"Créer d'autres organisations est possible à partir de la formule {plans[PlanCode.starter].label}. "
                "Passez à une formule supérieure dans « Abonnement »."
            )
    if maximum is not None and current >= maximum:
        raise LimitReached(
            f"Votre formule {limits.plan.label} permet {maximum} {label}. "
            "Passez à une formule supérieure dans « Abonnement »."
        )
