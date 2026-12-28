"""Suppression de son propre compte.

- Seul dans son organisation : elle est effacée avec le compte (bons, images, boutiques, crédits, historique),
  et l'abonnement Stripe est arrêté tout de suite.
- Un autre propriétaire reste : seul le compte part. Le travail fait reste, sans son nom.
- D'autres utilisateurs, mais aucun autre propriétaire, ou dernier administrateur de la plateforme : refusé.
"""

import asyncio
import shutil
import uuid
from dataclasses import dataclass, field

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import stripe
from app.core.config import get_settings
from app.models import (
    AuditLog,
    CheckoutSession,
    CheckoutStatus,
    ImportBatch,
    ImportStatus,
    Membership,
    Role,
    Shop,
    Subscription,
    SubscriptionStatus,
    Tenant,
    User,
)
from app.services import audit
from app.services.queue import now

LAST_ADMIN = ("Vous êtes le seul administrateur de la plateforme : votre compte ne peut pas être supprimé, "
              "sinon plus personne ne pourrait la gérer.")
ONLY_OWNER = ("Vous êtes le seul propriétaire de « {name} », utilisée par d'autres personnes : demandez à l'équipe "
              "SAH-IA de nommer un autre propriétaire avant de supprimer votre compte.")
SHARED = ("« {name} » porte l'abonnement de « {other} », encore utilisée par d'autres personnes : demandez à l'équipe "
          "SAH-IA de nommer un autre propriétaire avant de supprimer votre compte.")
BUSY = "Un bon de « {name} » est en cours de traitement : attendez la fin avant de supprimer votre compte."


class DeletionRefused(Exception):
    pass


@dataclass
class Closing:
    """Une organisation effacée avec le compte."""

    tenant: Tenant
    imports: int
    shops: int
    paid: bool
    # Comptes désactivés qui n'existent que dans cette organisation : effacés aussi.
    accounts: list[uuid.UUID]


@dataclass
class Plan:
    blockers: list[str] = field(default_factory=list)
    closing: list[Closing] = field(default_factory=list)
    leaving: list[Tenant] = field(default_factory=list)


async def _count(session: AsyncSession, model, *conditions) -> int:
    return await session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


async def prepare(session: AsyncSession, user: User, *, lock: bool = False) -> Plan:
    """Ce que la suppression ferait. `lock` : fige propriétaires et administrateurs jusqu'à la fin."""
    plan = Plan()
    if user.is_superadmin:
        others = select(User.id).where(User.is_superadmin, User.is_active).order_by(User.id)
        if set(await session.scalars(others.with_for_update() if lock else others)) <= {user.id}:
            plan.blockers.append(LAST_ADMIN)

    mine = select(Tenant).join(Membership).where(Membership.user_id == user.id).order_by(Tenant.id)
    for tenant in list(await session.scalars(mine.with_for_update(of=Tenant) if lock else mine)):
        members = (await session.execute(
            select(Membership.user_id, Membership.role, Membership.is_active, User.is_active)
            .join(User, User.id == Membership.user_id).where(Membership.tenant_id == tenant.id)
        )).all()
        owner = any(uid == user.id and role == Role.owner and active for uid, role, active, _ in members)
        others = [role for uid, role, active, enabled in members if uid != user.id and active and enabled]
        if not owner or Role.owner in others:
            plan.leaving.append(tenant)
        elif others:
            plan.blockers.append(ONLY_OWNER.format(name=tenant.name))
        elif await _count(session, ImportBatch, ImportBatch.tenant_id == tenant.id, or_(
            ImportBatch.status == ImportStatus.processing, ImportBatch.busy_until > now()
        )):
            plan.blockers.append(BUSY.format(name=tenant.name))
        else:
            elsewhere = select(Membership.user_id).where(Membership.tenant_id != tenant.id)
            accounts = await session.scalars(select(User.id).join(Membership).where(
                Membership.tenant_id == tenant.id, User.id != user.id,
                User.is_superadmin.is_(False), User.id.not_in(elsewhere),
            ))
            plan.closing.append(Closing(
                tenant=tenant,
                imports=await _count(session, ImportBatch, ImportBatch.tenant_id == tenant.id),
                shops=await _count(session, Shop, Shop.tenant_id == tenant.id),
                paid=await _stripe_subscription(session, tenant.id) is not None,
                accounts=list(accounts),
            ))
    # Une organisation qui reste ne doit pas perdre l'abonnement et les crédits qu'elle utilise.
    names = {c.tenant.id: c.tenant.name for c in plan.closing}
    for other in await session.scalars(
        select(Tenant).where(Tenant.parent_id.in_(names), Tenant.id.not_in(names)).order_by(Tenant.id)
    ):
        plan.blockers.append(SHARED.format(name=names[other.parent_id], other=other.name))
    return plan


async def _stripe_subscription(session: AsyncSession, tenant_id: uuid.UUID) -> str | None:
    found = await session.scalar(select(Subscription.provider_subscription_id).where(
        Subscription.tenant_id == tenant_id, Subscription.status != SubscriptionStatus.canceled
    ))
    return found if found and not found.startswith("sim_") else None


async def _stop_payments(subscriptions: list[str], checkouts: list[str]) -> None:
    if not subscriptions and not checkouts:
        return
    async with stripe.client() as api:
        for checkout in checkouts:  # page de paiement encore ouverte : plus personne ne doit pouvoir la régler
            await api.expire_checkout(checkout)
        for subscription in subscriptions:
            await api.cancel_subscription(subscription)


async def delete_account(session: AsyncSession, user: User) -> None:
    """Efface le compte, enregistre, puis supprime les fichiers. Rien n'est effacé si une étape échoue."""
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SET LOCAL statement_timeout = '10min'"))  # une grosse organisation prend du temps
    plan = await prepare(session, user, lock=True)
    if plan.blockers:
        raise DeletionRefused(plan.blockers[0])

    user_id, tenants = user.id, [c.tenant.id for c in plan.closing]
    keep = {"synchronize_session": False}
    subscriptions, checkouts = [], []
    for closing in plan.closing:
        tenant_id = closing.tenant.id
        # Les bons en attente d'abord : aucun lecteur ne peut plus les prendre.
        await session.execute(delete(ImportBatch).where(
            ImportBatch.tenant_id == tenant_id, ImportBatch.status == ImportStatus.queued), execution_options=keep)
        if await _count(session, ImportBatch, ImportBatch.tenant_id == tenant_id,
                        ImportBatch.status == ImportStatus.processing):
            raise DeletionRefused(BUSY.format(name=closing.tenant.name))
        if subscription := await _stripe_subscription(session, tenant_id):
            subscriptions.append(subscription)
        checkouts += [c for c in await session.scalars(select(CheckoutSession.provider_session_id).where(
            CheckoutSession.tenant_id == tenant_id, CheckoutSession.provider == "stripe",
            CheckoutSession.status == CheckoutStatus.open)) if c]
        await session.execute(delete(AuditLog).where(AuditLog.tenant_id == tenant_id), execution_options=keep)
        await session.execute(delete(Tenant).where(Tenant.id == tenant_id), execution_options=keep)

    gone = [user_id, *(account for c in plan.closing for account in c.accounts)]
    # Le journal des autres organisations reste, sans ce qui désigne la personne.
    await session.execute(update(AuditLog).where(AuditLog.user_id.in_(gone)).values(ip_address=None),
                          execution_options=keep)
    await session.execute(update(AuditLog).where(
        AuditLog.entity_type == "user", AuditLog.entity_id.in_([str(i) for i in gone])
    ).values(data=None), execution_options=keep)
    for tenant in plan.leaving:
        audit.record(session, "account.deleted", tenant_id=tenant.id)
    if not plan.leaving:
        audit.record(session, "account.deleted", data={"organisations": len(tenants)})
    await session.flush()
    await session.execute(delete(User).where(User.id.in_(gone)), execution_options=keep)

    # En dernier : si Stripe refuse, tout est annulé et l'abonnement reste géré par l'application.
    await _stop_payments(subscriptions, checkouts)
    await session.commit()
    for tenant_id in tenants:
        folder = get_settings().storage_dir / "imports" / str(tenant_id)
        await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
