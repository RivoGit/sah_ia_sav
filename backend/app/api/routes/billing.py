"""Abonnement, crédits et paiement de l'organisation."""

import logging
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_, select

from app.api.deps import Context, SessionDep, client_ip, require_role
from app.billing import service, stripe
from app.core.config import get_settings
from app.models import (
    CheckoutSession,
    CheckoutStatus,
    CreditBucket,
    CreditMovement,
    ImportBatch,
    PlanCode,
    Role,
    Tenant,
    User,
)
from app.schemas.billing import (
    BillingOut,
    BucketOut,
    CancelIn,
    CheckoutDetailOut,
    CheckoutIn,
    CheckoutOut,
    MovementOut,
    OfferOut,
    PackOut,
    PlanOut,
    UrlOut,
)
from app.services import audit, credits, platform

log = logging.getLogger(__name__)
router = APIRouter(prefix="/billing", tags=["abonnement"])

ViewerCtx = Annotated[Context, Depends(require_role(Role.viewer))]
AdminCtx = Annotated[Context, Depends(require_role(Role.admin))]


async def _account_owner(ctx: Annotated[Context, Depends(require_role(Role.owner))], session: SessionDep) -> Context:
    """Propriétaire de l'organisation qui porte l'abonnement."""
    if ctx.tenant.parent_id:
        name = await session.scalar(select(Tenant.name).where(Tenant.id == ctx.tenant.parent_id))
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"L'abonnement se gère depuis l'organisation « {name} ».")
    return ctx


OwnerCtx = Annotated[Context, Depends(_account_owner)]


def _plan_out(plan) -> PlanOut:
    return PlanOut(
        code=plan.code, name=plan.label, description=plan.text, price_eur=plan.price_eur,
        pages_per_month=plan.pages_per_month, max_shops=plan.max_shops, max_users=plan.max_users,
        max_organisations=plan.max_organisations, self_serve=plan.self_serve, featured=plan.featured,
    )


def _pack_out(pack) -> PackOut:
    return PackOut(pages=pack.pages, price_eur=pack.price_eur, validity_days=pack.validity_days)


async def billing_overview(session, tenant_id: uuid.UUID, role: Role | None) -> BillingOut:
    sub = await credits.get_subscription(session, tenant_id)
    offer = await platform.load(session)
    limits = credits.limits_of(sub, offer.plans)
    account = sub.tenant_id
    unlimited = await credits.is_unlimited(session, account)
    managed_by = None
    if account != tenant_id:
        managed_by = await session.scalar(select(Tenant.name).where(Tenant.id == account))
    recent = credits.now() - timedelta(days=90)
    buckets = await session.scalars(
        select(CreditBucket)
        .where(
            CreditBucket.tenant_id == account,
            CreditBucket.granted > 0,
            or_(CreditBucket.expires_at.is_(None), CreditBucket.expires_at > recent),
        )
        .order_by(CreditBucket.created_at.desc())
        .limit(30)
    )
    return BillingOut(
        provider=service.provider(),
        subscription_provider=sub.provider,
        plan=_plan_out(offer.plans[sub.plan]),
        status=sub.status,
        current_period_start=sub.current_period_start,
        current_period_end=sub.current_period_end,
        cancel_at_period_end=sub.cancel_at_period_end,
        pages_per_month=limits.pages_per_month,
        max_shops=limits.max_shops,
        max_users=limits.max_users,
        max_organisations=None if unlimited else limits.max_organisations,
        organisations_used=await credits.organisations_used(session, account),
        managed_by=managed_by,
        shops_used=await credits.shops_used(session, account),
        users_used=await credits.users_used(session, account),
        balance=await credits.balance(session, tenant_id),
        unlimited=unlimited,
        used_this_month=await credits.pages_used_since(session, tenant_id, credits.month_start()),
        # Achats et paiements : visibles seulement dans l'organisation qui porte l'abonnement.
        buckets=[] if managed_by else [BucketOut.model_validate(b, from_attributes=True) for b in buckets],
        plans=[_plan_out(p) for p in offer.plans.values() if p.visible or p.code == sub.plan],
        pack=_pack_out(offer.pack),
        trial_pages=offer.plans[PlanCode.trial].signup_pages,
        low_credit_alert=offer.general.low_credit_alert,
        max_upload_mb=offer.general.max_upload_mb,
        max_pages=offer.general.max_pages,
        portal_available=service.provider() == "stripe" and bool(sub.provider_customer_id),
        can_manage=role == Role.owner and managed_by is None,
    )


@router.get("/offer", response_model=OfferOut)
async def get_offer(session: SessionDep) -> OfferOut:
    """Formules et prix pour la page d'accueil : public, aucune donnée d'organisation."""
    offer = await platform.load(session)
    return OfferOut(
        plans=[_plan_out(p) for p in offer.plans.values() if p.visible],
        pack=_pack_out(offer.pack),
        trial_pages=offer.plans[PlanCode.trial].signup_pages,
        signup_open=offer.general.signup_open,
        contact_email=offer.general.contact_email,
    )


@router.get("", response_model=BillingOut)
async def get_billing(ctx: ViewerCtx, session: SessionDep) -> BillingOut:
    out = await billing_overview(session, ctx.tenant.id, ctx.role)
    await session.commit()  # crée la ligne d'abonnement d'essai si elle manquait
    return out


@router.get("/movements", response_model=list[MovementOut])
async def list_movements(
    ctx: AdminCtx, session: SessionDep, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[MovementOut]:
    rows = (
        await session.execute(
            select(CreditMovement, ImportBatch.filename, User.full_name, User.email, Tenant.name)
            .join(Tenant, Tenant.id == CreditMovement.tenant_id)
            .outerjoin(ImportBatch, ImportBatch.id == CreditMovement.import_id)
            .outerjoin(User, User.id == CreditMovement.user_id)
            .where(CreditMovement.tenant_id.in_(credits.group_of(ctx.tenant.id)))
            .order_by(CreditMovement.created_at.desc())
            .limit(limit)
        )
    ).all()
    out = []
    for m, filename, name, email, tenant in rows:
        # Page lue dans une organisation rattachée : son nom, sans le bon (il n'est pas visible d'ici).
        here = m.tenant_id == ctx.tenant.id
        out.append(MovementOut(
            id=m.id, kind=m.kind, amount=m.amount, note=m.note if here else tenant,
            import_id=m.import_id if here else None, import_filename=filename if here else None,
            page_number=m.page_number, user_name=name or email or None, created_at=m.created_at,
        ))
    return out


@router.post("/checkout", response_model=CheckoutOut)
async def checkout(body: CheckoutIn, ctx: OwnerCtx, session: SessionDep, request: Request) -> CheckoutOut:
    """Abonnement ou recharge : renvoie l'adresse de la page de paiement."""
    sub = await credits.get_subscription(session, ctx.tenant.id)
    try:
        result = await service.start_checkout(session, sub, ctx.user, body.kind, body.plan, body.quantity)
    except service.BillingError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    audit.record(session, "billing.checkout", tenant_id=ctx.tenant.id, user_id=ctx.user.id,
                 data={"kind": body.kind.value, "plan": body.plan.value if body.plan else None,
                       "quantity": body.quantity, "direct_change": result is None},
                 ip_address=client_ip(request))
    await session.commit()
    if result is None:
        plan = (await platform.load(session)).plans[body.plan]
        message = (f"Formule {plan.label} activée."
                   if sub.provider != "stripe" else "Changement demandé : il sera actif dès la confirmation de Stripe.")
        return CheckoutOut(url=None, message=message)
    return CheckoutOut(id=result.id, url=result.url, message="Redirection vers la page de paiement…")


@router.post("/portal", response_model=UrlOut)
async def portal(ctx: OwnerCtx, session: SessionDep) -> UrlOut:
    """Espace client Stripe : carte bancaire, factures, résiliation."""
    sub = await credits.get_subscription(session, ctx.tenant.id)
    try:
        return UrlOut(url=await service.portal_url(sub))
    except service.BillingError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


@router.post("/cancel", response_model=BillingOut)
async def cancel(body: CancelIn, ctx: OwnerCtx, session: SessionDep) -> BillingOut:
    sub = await credits.get_subscription(session, ctx.tenant.id)
    try:
        await service.set_cancel(session, sub, body.cancel)
    except service.BillingError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    audit.record(session, "billing.cancel" if body.cancel else "billing.resume",
                 tenant_id=ctx.tenant.id, user_id=ctx.user.id)
    await session.commit()
    return await billing_overview(session, ctx.tenant.id, ctx.role)


# --- Simulation de paiement (développement uniquement) ----------------------------------------


def _simulation_only() -> None:
    if service.provider() != "simulated":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Simulation indisponible")


async def _checkout(session, ctx: Context, checkout_id: uuid.UUID) -> CheckoutSession:
    checkout = await session.scalar(
        select(CheckoutSession).where(CheckoutSession.id == checkout_id, CheckoutSession.tenant_id == ctx.tenant.id)
    )
    if checkout is None or checkout.provider != "simulated":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paiement introuvable")
    return checkout


@router.get("/simulated/{checkout_id}", response_model=CheckoutDetailOut)
async def simulated_checkout(checkout_id: uuid.UUID, ctx: OwnerCtx, session: SessionDep) -> CheckoutSession:
    _simulation_only()
    return await _checkout(session, ctx, checkout_id)


@router.post("/simulated/{checkout_id}/complete", response_model=BillingOut)
async def simulated_complete(checkout_id: uuid.UUID, ctx: OwnerCtx, session: SessionDep) -> BillingOut:
    _simulation_only()
    checkout = await _checkout(session, ctx, checkout_id)
    sub = await credits.get_subscription(session, ctx.tenant.id)
    try:
        await service.complete_simulated(session, checkout, sub)
    except service.BillingError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    audit.record(session, "billing.simulated_payment", tenant_id=ctx.tenant.id, user_id=ctx.user.id,
                 data={"checkout": str(checkout.id), "kind": checkout.kind.value})
    await session.commit()
    return await billing_overview(session, ctx.tenant.id, ctx.role)


@router.post("/simulated/{checkout_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def simulated_abandon(checkout_id: uuid.UUID, ctx: OwnerCtx, session: SessionDep) -> None:
    _simulation_only()
    checkout = await _checkout(session, ctx, checkout_id)
    if checkout.status == CheckoutStatus.open:
        checkout.status = CheckoutStatus.canceled
        await session.commit()


@router.post("/simulated/renew", response_model=BillingOut)
async def simulated_renew(ctx: OwnerCtx, session: SessionDep) -> BillingOut:
    """Simule le passage au mois suivant (renouvellement ou fin d'un abonnement résilié)."""
    _simulation_only()
    sub = await credits.get_subscription(session, ctx.tenant.id)
    try:
        await service.renew_simulated(session, sub)
    except service.BillingError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    await session.commit()
    return await billing_overview(session, ctx.tenant.id, ctx.role)


# --- Webhook Stripe ----------------------------------------------------------------------------


@router.post("/webhooks/stripe", include_in_schema=False)
async def stripe_webhook(request: Request, session: SessionDep) -> dict:
    payload = await request.body()
    try:
        event = stripe.verify_webhook(
            payload, request.headers.get("stripe-signature"), get_settings().stripe_webhook_secret
        )
    except stripe.StripeError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    outcome = await service.handle_stripe_event(session, event)
    await session.commit()
    log.info("Webhook Stripe %s (%s) : %s", event.get("id"), event.get("type"), outcome)
    return {"received": True, "outcome": outcome}
