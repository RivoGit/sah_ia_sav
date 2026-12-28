"""Réglages de la plateforme : valeurs d'origine, remplacées par celles enregistrées par l'administrateur."""

import uuid
from dataclasses import asdict, dataclass, fields, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import PACK, PLANS, Pack, Plan
from app.core.config import get_settings
from app.models import PlanCode, PlatformSetting

_CACHE = "platform"  # lu une seule fois par session (donc par requête)


@dataclass(frozen=True)
class General:
    signup_open: bool
    signups_per_hour: int  # par adresse IP
    contact_email: str
    low_credit_alert: int  # le solde passe en alerte sous ce nombre de pages
    max_upload_mb: int
    max_pages: int  # par import
    extraction_concurrency: int
    openai_model: str
    openai_reasoning_effort: str


@dataclass(frozen=True)
class Platform:
    plans: dict[PlanCode, Plan]
    pack: Pack
    general: General

    def plan_for_price(self, price_id: str | None) -> PlanCode | None:
        if not price_id:
            return None
        for plan in self.plans.values():
            if price_id == plan.stripe_price:
                return plan.code
        return next((p.code for p in self.plans.values() if price_id in p.old_stripe_prices), None)


def defaults() -> Platform:
    s = get_settings()
    plans = dict(PLANS)
    plans[PlanCode.trial] = replace(plans[PlanCode.trial], signup_pages=s.trial_credits)
    plans[PlanCode.starter] = replace(plans[PlanCode.starter], stripe_price=s.stripe_price_starter)
    plans[PlanCode.pro] = replace(plans[PlanCode.pro], stripe_price=s.stripe_price_pro)
    return Platform(
        plans=plans,
        pack=replace(PACK, stripe_price=s.stripe_price_pack),
        general=General(
            signup_open=s.allow_signup, signups_per_hour=10, contact_email="contact@sahaza-group.com",
            low_credit_alert=20, max_upload_mb=s.max_upload_mb, max_pages=s.max_pages,
            extraction_concurrency=s.extraction_concurrency, openai_model=s.openai_model,
            openai_reasoning_effort=s.openai_reasoning_effort,
        ),
    )


def _merge(base, stored: dict[str, Any] | None):
    """Applique les valeurs enregistrées ; un champ inconnu (ancienne version) est ignoré."""
    known = {f.name for f in fields(base)} - {"code"}
    values = {k: tuple(v) if isinstance(v, list) else v for k, v in (stored or {}).items() if k in known}
    return replace(base, **values)


async def load(session: AsyncSession) -> Platform:
    cached = session.info.get(_CACHE)
    if cached is not None:
        return cached
    rows = {row.key: row.value for row in await session.scalars(select(PlatformSetting))}
    base = defaults()
    platform = Platform(
        plans={code: _merge(plan, rows.get(f"plan.{code.value}")) for code, plan in base.plans.items()},
        pack=_merge(base.pack, rows.get("pack")),
        general=_merge(base.general, rows.get("general")),
    )
    session.info[_CACHE] = platform
    return platform


async def _save(session: AsyncSession, key: str, before, after, user_id: uuid.UUID) -> dict[str, list]:
    """Enregistre les seuls champs modifiés et renvoie {champ: [avant, après]} pour le journal."""
    old, new = asdict(before), asdict(after)
    changes = {k: [old[k], new[k]] for k in new if old[k] != new[k]}
    if changes:
        row = await session.get(PlatformSetting, key)
        if row is None:
            row = PlatformSetting(key=key, value={})
            session.add(row)
        row.value = {**row.value, **{k: v[1] for k, v in changes.items()}}
        row.updated_by = user_id
        await session.flush()
        session.info.pop(_CACHE, None)
    return changes


async def save_plan(session: AsyncSession, plan: Plan, user_id: uuid.UUID) -> dict[str, list]:
    platform = await load(session)
    before = platform.plans[plan.code]
    if before.stripe_price and before.stripe_price != plan.stripe_price:
        plan = replace(plan, old_stripe_prices=(*before.old_stripe_prices, before.stripe_price))
    changes = await _save(session, f"plan.{plan.code.value}", before, plan, user_id)
    if plan.featured:  # une seule formule mise en avant
        for other in platform.plans.values():
            if other.code != plan.code and other.featured:
                await _save(session, f"plan.{other.code.value}", other, replace(other, featured=False), user_id)
    return changes


async def save_pack(session: AsyncSession, pack: Pack, user_id: uuid.UUID) -> dict[str, list]:
    return await _save(session, "pack", (await load(session)).pack, pack, user_id)


async def save_general(session: AsyncSession, values: dict[str, Any], user_id: uuid.UUID) -> dict[str, list]:
    before = (await load(session)).general
    return await _save(session, "general", before, replace(before, **values), user_id)
