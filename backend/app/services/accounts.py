"""Création d'une organisation en libre-service et confirmation de l'adresse e-mail."""

import re
import unicodedata
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.i18n import current_lang
from app.core.security import create_email_token, hash_password_async
from app.models import CreditSource, Membership, PlanCode, Role, Subscription, SubscriptionStatus, Tenant, User
from app.services import credits, limits, mailer, platform


async def signup_allowed(session: AsyncSession, ip: str | None, per_hour: int) -> bool:
    """Limite des inscriptions par adresse IP."""
    return await limits.hit(session, f"signup:{ip or '?'}", per_hour, 3600)


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60] or "organisation"


async def unique_slug(session: AsyncSession, name: str) -> str:
    base = slugify(name)
    slug, n = base, 1
    while await session.scalar(select(Tenant.id).where(Tenant.slug == slug)):
        n += 1
        slug = f"{base}-{n}"
    return slug


async def create_organisation(
    session: AsyncSession, *, company: str, full_name: str, email: str, password: str
) -> tuple[Tenant, User]:
    tenant = Tenant(name=company.strip(), slug=await unique_slug(session, company))
    user = User(email=email.lower(), full_name=full_name.strip(), password_hash=await hash_password_async(password))
    session.add_all([tenant, user])
    await session.flush()
    session.add(Membership(tenant_id=tenant.id, user_id=user.id, role=Role.owner))
    session.add(Subscription(tenant_id=tenant.id, plan=PlanCode.trial, status=SubscriptionStatus.trialing))
    settings = get_settings()
    # En développement, de quoi tester longtemps ; sinon les pages d'essai réglées par l'administrateur.
    pages = (settings.dev_trial_credits if settings.is_dev
             else (await platform.load(session)).plans[PlanCode.trial].signup_pages)
    await credits.grant(
        session, tenant.id, pages, CreditSource.trial,
        reference=f"trial:{tenant.id}", note="Crédits d'essai offerts à l'inscription", user_id=user.id,
    )
    return tenant, user


def verify_url(user_id: uuid.UUID, email: str) -> str:
    token = create_email_token(user_id, email)
    return f"{get_settings().frontend_url.rstrip('/')}/verifier-email?token={token}"


async def send_verification(user: User) -> str | None:
    """Envoie le lien ; renvoie ce lien s'il n'a pas pu partir et qu'on est en développement."""
    url = verify_url(user.id, user.email)
    if current_lang.get() == "en":
        subject = "Confirm your email address"
        body = (
            f"Hello {user.full_name or ''},\n\n"
            "Confirm your email address to start using SAH-IA Refund Service:\n"
            f"{url}\n\nThis link is valid for 3 days.\n"
        )
    else:
        subject = "Confirmez votre adresse e-mail"
        body = (
            f"Bonjour {user.full_name or ''},\n\n"
            "Confirmez votre adresse e-mail pour commencer à utiliser SAH-IA SAV Remboursement :\n"
            f"{url}\n\nCe lien est valable 3 jours.\n"
        )
    sent = await mailer.send(user.email, subject, body)
    return None if sent or not get_settings().is_dev else url
