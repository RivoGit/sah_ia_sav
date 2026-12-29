"""Console de l'administrateur de la plateforme SAH-IA (toutes les organisations)."""

import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import aliased, selectinload

from app.api.deps import SessionDep, SuperadminCtx
from app.api.routes.billing import billing_overview
from app.api.routes.members import get_membership, owner_count, to_out
from app.billing import service
from app.billing.plans import Pack, Plan
from app.core.config import get_settings
from app.db.base import contains
from app.extraction import models as ai
from app.models import (
    CreditBucket,
    CreditMovement,
    CreditSource,
    ImportBatch,
    Membership,
    MovementKind,
    PlanCode,
    Role,
    Shop,
    Subscription,
    SubscriptionStatus,
    Tenant,
    User,
)
from app.schemas.billing import BillingOut
from app.schemas.common import MemberOut
from app.services import ai_prices, audit, credits, platform

router = APIRouter(prefix="/admin", tags=["plateforme"])


class TenantAdminOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    is_active: bool
    created_at: datetime
    plan: PlanCode
    plan_name: str
    status: SubscriptionStatus
    provider: str | None
    balance: int
    unlimited: bool
    used_this_month: int
    users: int
    shops: int
    imports: int
    parent_name: str | None  # organisation dont elle utilise l'abonnement
    unverified: int = 0  # members whose email address is not confirmed yet (the admin can approve them)


class TenantsPage(BaseModel):
    items: list[TenantAdminOut]
    total: int
    page: int
    page_size: int
    used_this_month: int  # pages lues, toutes organisations


class GrantIn(BaseModel):
    amount: int = Field(ge=1, le=1_000_000)
    note: str = Field(default="", max_length=200)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class TenantAdminUpdate(BaseModel):
    is_active: bool | None = None
    plan: PlanCode | None = None
    status: SubscriptionStatus | None = None
    custom_pages_per_month: int | None = Field(default=None, ge=0)
    custom_max_shops: int | None = Field(default=None, ge=0)
    custom_max_users: int | None = Field(default=None, ge=0)
    clear_custom: bool = False


async def _by_tenant(session, value, column, ids: list[uuid.UUID], *conditions) -> dict[uuid.UUID, int]:
    rows = await session.execute(select(column, value).where(column.in_(ids), *conditions).group_by(column))
    return {tenant_id: int(n or 0) for tenant_id, n in rows}


@router.get("/tenants", response_model=TenantsPage)
async def list_tenants(
    ctx: SuperadminCtx,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> TenantsPage:
    filters = []
    if words := (q or "").strip():
        filters.append(contains(words, Tenant.name, Tenant.slug))
    total = await session.scalar(select(func.count()).select_from(Tenant).where(*filters)) or 0
    page = min(page, max(1, -(-total // page_size)))
    parent = aliased(Tenant)
    rows = (await session.execute(
        select(Tenant, Subscription, parent.name)
        .outerjoin(parent, parent.id == Tenant.parent_id)
        .outerjoin(Subscription, Subscription.tenant_id == func.coalesce(Tenant.parent_id, Tenant.id))
        .where(*filters)
        .order_by(Tenant.created_at.desc(), Tenant.id).offset((page - 1) * page_size).limit(page_size)
    )).all()

    # Chiffres des seules organisations affichées.
    ids = [t.id for t, *_ in rows]
    account_ids = [t.parent_id or t.id for t, *_ in rows]  # celles qui portent l'abonnement et les crédits
    since = credits.month_start()
    count = func.count()
    spent = (CreditMovement.kind.in_([MovementKind.debit, MovementKind.refund]), CreditMovement.created_at >= since)
    users = await _by_tenant(session, count, Membership.tenant_id, ids)
    shops = await _by_tenant(session, count, Shop.tenant_id, ids)
    imports = await _by_tenant(session, count, ImportBatch.tenant_id, ids)
    used = await _by_tenant(session, func.sum(CreditMovement.amount), CreditMovement.tenant_id, ids, *spent)
    balances = await _by_tenant(
        session, func.sum(CreditBucket.remaining), CreditBucket.tenant_id, account_ids, CreditBucket.remaining > 0,
        or_(CreditBucket.expires_at.is_(None), CreditBucket.expires_at > credits.now()),
    )
    unverified = dict((await session.execute(
        select(Membership.tenant_id, count).join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id.in_(ids), User.email_verified_at.is_(None))
        .group_by(Membership.tenant_id)
    )).all())
    unlimited = set(await session.scalars(
        select(Membership.tenant_id).join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id.in_(account_ids), *credits.PLATFORM_OWNER)
    ))
    plans = (await platform.load(session)).plans
    items = []
    for t, sub, parent_name in rows:
        account_id = t.parent_id or t.id
        plan = sub.plan if sub else PlanCode.trial  # sans ligne d'abonnement : en essai
        items.append(TenantAdminOut(
            id=t.id, name=t.name, slug=t.slug, is_active=t.is_active, created_at=t.created_at,
            plan=plan, plan_name=plans[plan].label, status=sub.status if sub else SubscriptionStatus.trialing,
            provider=sub.provider if sub else None, balance=balances.get(account_id, 0),
            unlimited=account_id in unlimited, parent_name=parent_name,
            used_this_month=-used.get(t.id, 0), users=users.get(t.id, 0), shops=shops.get(t.id, 0),
            imports=imports.get(t.id, 0), unverified=unverified.get(t.id, 0),
        ))
    everyone = await session.scalar(select(func.sum(CreditMovement.amount)).where(*spent))
    return TenantsPage(items=items, total=total, page=page, page_size=page_size, used_this_month=-int(everyone or 0))


async def _tenant(session, tenant_id: uuid.UUID) -> Tenant:
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organisation introuvable")
    return tenant


@router.get("/tenants/{tenant_id}/billing", response_model=BillingOut)
async def tenant_billing(tenant_id: uuid.UUID, ctx: SuperadminCtx, session: SessionDep) -> BillingOut:
    await _tenant(session, tenant_id)
    return await billing_overview(session, tenant_id, None)


@router.post("/tenants/{tenant_id}/credits", response_model=BillingOut)
async def grant_credits(tenant_id: uuid.UUID, body: GrantIn, ctx: SuperadminCtx, session: SessionDep) -> BillingOut:
    """Offre des crédits (geste commercial, essai prolongé, développement…)."""
    await _tenant(session, tenant_id)
    expires = credits.now() + timedelta(days=body.expires_in_days) if body.expires_in_days else None
    note = body.note.strip() or "Crédits offerts par SAH-IA"
    await credits.grant(session, tenant_id, body.amount, CreditSource.manual, expires_at=expires,
                        note=note, user_id=ctx.user.id)
    audit.record(session, "admin.credits_granted", tenant_id=tenant_id, user_id=ctx.user.id,
                 data={"amount": body.amount, "note": note})
    await session.commit()
    return await billing_overview(session, tenant_id, None)


@router.patch("/tenants/{tenant_id}", response_model=BillingOut)
async def update_tenant(
    tenant_id: uuid.UUID, body: TenantAdminUpdate, ctx: SuperadminCtx, session: SessionDep
) -> BillingOut:
    """Formule réglée à la main (Business sur devis…), limites sur mesure, blocage."""
    tenant = await _tenant(session, tenant_id)
    sub = await credits.get_subscription(session, tenant_id)
    data = body.model_dump(exclude_unset=True)
    if tenant.parent_id and set(data) - {"is_active"}:
        name = await session.scalar(select(Tenant.name).where(Tenant.id == tenant.parent_id))
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"L'abonnement se gère depuis l'organisation « {name} »."
        )
    if body.is_active is not None:
        if tenant_id in (ctx.tenant.id, ctx.tenant.parent_id) and not body.is_active:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Vous ne pouvez pas bloquer votre propre organisation")
        tenant.is_active = body.is_active
        # Celles qui utilisent son abonnement suivent.
        await session.execute(update(Tenant).where(Tenant.parent_id == tenant_id).values(is_active=body.is_active))
    if body.plan is not None:
        sub.plan = body.plan
        sub.provider = sub.provider if sub.provider in ("stripe",) else "manual"
        if body.status is None and body.plan != PlanCode.trial:
            sub.status = SubscriptionStatus.active
    if body.status is not None:
        sub.status = body.status
    if body.clear_custom:
        sub.custom_pages_per_month = sub.custom_max_shops = sub.custom_max_users = None
    for key in ("custom_pages_per_month", "custom_max_shops", "custom_max_users"):
        if key in data and data[key] is not None:
            setattr(sub, key, data[key])
    audit.record(session, "admin.tenant_updated", tenant_id=tenant_id, user_id=ctx.user.id,
                 data={k: (v.value if hasattr(v, "value") else v) for k, v in data.items()})
    await session.commit()
    return await billing_overview(session, tenant_id, None)


class MemberRoleIn(BaseModel):
    role: Role


@router.get("/tenants/{tenant_id}/members", response_model=list[MemberOut])
async def tenant_members(tenant_id: uuid.UUID, ctx: SuperadminCtx, session: SessionDep) -> list[MemberOut]:
    await _tenant(session, tenant_id)
    rows = await session.scalars(
        select(Membership)
        .options(selectinload(Membership.user), selectinload(Membership.shop_links))
        .where(Membership.tenant_id == tenant_id)
        .order_by(Membership.created_at)
    )
    return [to_out(m) for m in rows]


@router.patch("/tenants/{tenant_id}/members/{user_id}", response_model=MemberOut)
async def set_member_role(
    tenant_id: uuid.UUID, user_id: uuid.UUID, body: MemberRoleIn, ctx: SuperadminCtx, session: SessionDep
) -> MemberOut:
    """Seul l'administrateur de la plateforme attribue les rôles Administrateur et Propriétaire."""
    await _tenant(session, tenant_id)
    m = await get_membership(session, tenant_id, user_id)
    if body.role != m.role:
        if m.role == Role.owner and await owner_count(session, tenant_id) <= 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Il faut au moins un propriétaire")
        audit.record(session, "admin.member_role", tenant_id=tenant_id, user_id=ctx.user.id,
                     entity_type="user", entity_id=str(user_id), data={"role": [m.role.value, body.role.value]})
        m.role = body.role
        await session.commit()
    return to_out(await get_membership(session, tenant_id, user_id))


@router.post("/tenants/{tenant_id}/members/{user_id}/verify-email", response_model=MemberOut)
async def approve_member_email(
    tenant_id: uuid.UUID, user_id: uuid.UUID, ctx: SuperadminCtx, session: SessionDep
) -> MemberOut:
    """Approve an account whose confirmation email never arrived: it can then use its credits."""
    await _tenant(session, tenant_id)
    m = await get_membership(session, tenant_id, user_id)
    if m.user.email_verified_at is None:
        m.user.email_verified_at = credits.now()
        audit.record(session, "admin.email_verified", tenant_id=tenant_id, user_id=ctx.user.id,
                     entity_type="user", entity_id=str(user_id))
        await session.commit()
    return to_out(await get_membership(session, tenant_id, user_id))


# --- Réglages de la plateforme (formules, recharge, inscriptions, lecture) -----------------------

STRIPE_PRICE = r"^(price_[A-Za-z0-9_]+)?$"


class PlanSettingsIn(BaseModel):
    # « name_fr » et non « name » : ces textes sont saisis, le serveur ne doit pas les traduire.
    name_fr: str = Field(min_length=1, max_length=40)
    name_en: str = Field(default="", max_length=40)
    description_fr: str = Field(default="", max_length=200)
    description_en: str = Field(default="", max_length=200)
    price_eur: int | None = Field(default=None, ge=0, le=100_000)
    pages_per_month: int | None = Field(default=None, ge=1, le=1_000_000)
    max_shops: int | None = Field(default=None, ge=1, le=10_000)
    max_users: int | None = Field(default=None, ge=1, le=10_000)
    self_serve: bool = False
    visible: bool = True
    featured: bool = False
    signup_pages: int = Field(default=0, ge=0, le=100_000)
    stripe_price: str = Field(default="", max_length=100, pattern=STRIPE_PRICE)


class PlanSettingsOut(PlanSettingsIn):
    code: PlanCode
    subscribers: int  # organisations sur cette formule (hors abonnements terminés)


class PackSettings(BaseModel):
    pages: int = Field(ge=1, le=1_000_000)
    price_eur: int = Field(ge=1, le=100_000)
    validity_days: int = Field(ge=1, le=3650)
    stripe_price: str = Field(default="", max_length=100, pattern=STRIPE_PRICE)


class GeneralSettings(BaseModel):
    signup_open: bool
    signups_per_hour: int = Field(ge=1, le=1000)
    contact_email: EmailStr
    low_credit_alert: int = Field(ge=0, le=100_000)
    max_upload_mb: int = Field(ge=1, le=500)
    max_pages: int = Field(ge=1, le=2000)
    extraction_concurrency: int = Field(ge=1, le=20)
    openai_model: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._:/-]+$")
    openai_reasoning_effort: Literal["", "none", "low", "medium", "high"]


class ServicesOut(BaseModel):
    """État des services dont les clés restent dans le fichier .env (jamais affichées)."""

    payment: str | None
    email: bool
    ai: bool
    dev_trial_pages: int | None  # en développement, remplace les pages d'essai


class AiModelOut(BaseModel):
    id: str
    input_usd: float  # par million de jetons
    output_usd: float
    can_skip_reasoning: bool
    recommended: bool
    credit_cost_eur: float
    measured_pages: int  # 0 : coût estimé, ce modèle a encore lu trop peu de pages
    listed: bool  # figure encore sur la page de tarifs d'OpenAI
    # Dernier changement de prix, s'il y en a eu un.
    changed_on: date | None
    previous_input_usd: float | None
    previous_output_usd: float | None


class AiPricesOut(BaseModel):
    models: list[AiModelOut]
    checked_on: date
    usd_per_eur: float
    failed: bool  # la dernière vérification n'a pas abouti


class PlatformSettingsOut(BaseModel):
    plans: list[PlanSettingsOut]
    pack: PackSettings
    general: GeneralSettings
    ai: AiPricesOut
    services: ServicesOut


async def _ai_prices(session) -> AiPricesOut:
    current = await ai_prices.load(session)
    models = []
    for m in current.models:
        cost, pages = await ai.cost_per_page(session, m, current.usd_per_eur)
        change = current.changes.get(m.id)
        models.append(AiModelOut(
            **m.__dict__, credit_cost_eur=cost, measured_pages=pages, listed=m.id not in current.missing,
            changed_on=change and change.at.date(), previous_input_usd=change and change.input_usd,
            previous_output_usd=change and change.output_usd,
        ))
    return AiPricesOut(models=models, checked_on=current.checked_on, usd_per_eur=current.usd_per_eur,
                       failed=current.failed)


class PriceChangeOut(BaseModel):
    id: str
    in_use: bool  # modèle choisi dans les réglages
    cost_before: float  # coût d'un crédit, en euros, au taux de change du jour
    cost_after: float


class PriceAlertOut(BaseModel):
    at: datetime | None  # dernier changement ; None : rien à annoncer
    models: list[PriceChangeOut]


class PriceAlertSeenIn(BaseModel):
    at: AwareDatetime


def _check_model(name: str, effort: str) -> None:
    if ai.is_retired(name):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"OpenAI a arrêté le modèle {name} : choisissez-en un autre."
        )
    model = ai.find(name)
    if model and effort == "none" and not model.can_skip_reasoning:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Le modèle {name} a besoin d'une réflexion : choisissez « Faible » ou plus.",
        )


async def _settings_out(session) -> PlatformSettingsOut:
    current = await platform.load(session)
    counts = dict((await session.execute(
        select(Subscription.plan, func.count())
        .where(Subscription.status != SubscriptionStatus.canceled)
        .group_by(Subscription.plan)
    )).all())
    settings = get_settings()
    return PlatformSettingsOut(
        plans=[
            PlanSettingsOut(
                code=p.code, name_fr=p.name, name_en=p.name_en, description_fr=p.description,
                description_en=p.description_en, price_eur=p.price_eur, pages_per_month=p.pages_per_month,
                max_shops=p.max_shops, max_users=p.max_users, self_serve=p.self_serve, visible=p.visible,
                featured=p.featured, signup_pages=p.signup_pages, stripe_price=p.stripe_price,
                subscribers=counts.get(p.code, 0),
            )
            for p in current.plans.values()
        ],
        pack=PackSettings(**current.pack.__dict__),
        general=GeneralSettings(**current.general.__dict__),
        ai=await _ai_prices(session),
        services=ServicesOut(
            payment=service.provider(), email=bool(settings.smtp_host), ai=bool(settings.openai_api_key),
            dev_trial_pages=settings.dev_trial_credits if settings.is_dev else None,
        ),
    )


async def _check_plan(session, plan: Plan, before: Plan) -> None:
    if plan.self_serve and not (plan.price_eur and plan.pages_per_month):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Une formule vendue en ligne a besoin d'un prix et d'un nombre de crédits par mois.",
        )
    if plan.pages_per_month is None and before.pages_per_month is not None and plan.code != PlanCode.trial:
        paying = await session.scalar(
            select(func.count()).select_from(Subscription).where(
                Subscription.plan == plan.code, Subscription.status.in_(service.PAID),
                Subscription.provider.in_(["stripe", "simulated"]),
            )
        )
        if paying:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Des clients payants utilisent cette formule : indiquez un nombre de crédits par mois.",
            )
    if plan.self_serve and service.provider() == "stripe":
        await _check_stripe(plan.stripe_price, plan.price_eur or 0, monthly=True)


async def _check_stripe(price_id: str, amount: int, *, monthly: bool) -> None:
    try:
        await service.check_stripe_price(price_id, amount, monthly=monthly)
    except service.BillingError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


async def _done(session, ctx, key: str, changes: dict) -> PlatformSettingsOut:
    if changes:
        audit.record(session, "admin.settings_updated", tenant_id=ctx.tenant.id, user_id=ctx.user.id,
                     entity_type="platform_setting", entity_id=key, data=changes)
    await session.commit()
    return await _settings_out(session)


@router.get("/settings", response_model=PlatformSettingsOut)
async def get_platform_settings(ctx: SuperadminCtx, session: SessionDep) -> PlatformSettingsOut:
    return await _settings_out(session)


@router.post("/settings/ai-prices", response_model=PlatformSettingsOut)
async def refresh_ai_prices(ctx: SuperadminCtx, session: SessionDep) -> PlatformSettingsOut:
    """Relève tout de suite les prix d'OpenAI, sans attendre la vérification du mois."""
    try:
        await ai_prices.refresh(session, ctx.user.id)
    except ai_prices.PricesUnavailable as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    return await _settings_out(session)


@router.get("/price-alert", response_model=PriceAlertOut)
async def price_alert(ctx: SuperadminCtx, session: SessionDep) -> PriceAlertOut:
    """Changements de prix d'OpenAI que cet administrateur n'a pas encore vus."""
    changes = await ai_prices.unseen_changes(session, ctx.user)
    if not changes:
        return PriceAlertOut(at=None, models=[])
    current = await ai_prices.load(session)
    in_use = (await platform.load(session)).general.openai_model
    models = []
    for m in current.models:
        if change := changes.get(m.id):
            old = replace(m, input_usd=change.input_usd, output_usd=change.output_usd)
            before, _ = await ai.cost_per_page(session, old, current.usd_per_eur)
            after, _ = await ai.cost_per_page(session, m, current.usd_per_eur)
            models.append(PriceChangeOut(id=m.id, in_use=m.id == in_use, cost_before=before, cost_after=after))
    models.sort(key=lambda m: not m.in_use)
    return PriceAlertOut(at=max(c.at for c in changes.values()), models=models)


@router.post("/price-alert/seen", status_code=status.HTTP_204_NO_CONTENT)
async def price_alert_seen(body: PriceAlertSeenIn, ctx: SuperadminCtx, session: SessionDep) -> None:
    await ai_prices.mark_seen(session, ctx.user, body.at)


@router.put("/settings/plans/{code}", response_model=PlatformSettingsOut)
async def update_plan(
    code: PlanCode, body: PlanSettingsIn, ctx: SuperadminCtx, session: SessionDep
) -> PlatformSettingsOut:
    """Modifie une formule.

    Les limites s'appliquent tout de suite ; les pages, au prochain mois de chaque
    client. Un abonnement Stripe en cours garde le prix auquel il a été souscrit.
    """
    before = (await platform.load(session)).plans[code]
    data = body.model_dump(exclude={"name_fr", "description_fr"})
    if code == PlanCode.trial:  # gratuit, attribué à l'inscription, jamais vendu
        data |= {"price_eur": 0, "pages_per_month": None, "self_serve": False, "visible": True,
                 "featured": False, "stripe_price": ""}
    else:
        data["signup_pages"] = 0
    plan = Plan(code=code, name=body.name_fr.strip(), description=body.description_fr.strip(),
                old_stripe_prices=before.old_stripe_prices, **data)
    await _check_plan(session, plan, before)
    changes = await platform.save_plan(session, plan, ctx.user.id)
    return await _done(session, ctx, f"plan.{code.value}", changes)


@router.put("/settings/pack", response_model=PlatformSettingsOut)
async def update_pack(body: PackSettings, ctx: SuperadminCtx, session: SessionDep) -> PlatformSettingsOut:
    if service.provider() == "stripe":
        await _check_stripe(body.stripe_price, body.price_eur, monthly=False)
    changes = await platform.save_pack(session, Pack(**body.model_dump()), ctx.user.id)
    return await _done(session, ctx, "pack", changes)


@router.put("/settings/general", response_model=PlatformSettingsOut)
async def update_general(body: GeneralSettings, ctx: SuperadminCtx, session: SessionDep) -> PlatformSettingsOut:
    _check_model(body.openai_model, body.openai_reasoning_effort)
    changes = await platform.save_general(session, body.model_dump(), ctx.user.id)
    return await _done(session, ctx, "general", changes)
