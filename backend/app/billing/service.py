"""Abonnements et recharges : paiement (Stripe ou simulation) puis attribution des crédits.

Les crédits ne sont attribués qu'à réception de la confirmation de paiement
(webhook Stripe, ou validation de la page de simulation en développement).
Chaque attribution porte une référence unique : un événement reçu deux fois
ne crédite jamais deux fois.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing import stripe
from app.core.config import get_settings
from app.models import (
    BillingEvent,
    CheckoutKind,
    CheckoutSession,
    CheckoutStatus,
    CreditSource,
    PlanCode,
    Subscription,
    SubscriptionStatus,
    User,
)
from app.services import credits, platform
from app.services.platform import Platform

log = logging.getLogger(__name__)
PAID = {SubscriptionStatus.active, SubscriptionStatus.past_due}


class BillingError(Exception):
    pass


def provider() -> str | None:
    return get_settings().payment_provider


def _ts(value) -> datetime | None:
    return datetime.fromtimestamp(int(value), UTC) if value else None


def add_month(at: datetime) -> datetime:
    month = at.month % 12 + 1
    year = at.year + (1 if at.month == 12 else 0)
    for day in (at.day, 30, 29, 28):
        try:
            return at.replace(year=year, month=month, day=day)
        except ValueError:
            continue
    raise AssertionError


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def plan_pages(sub: Subscription, offer: Platform) -> int:
    return credits.limits_of(sub, offer.plans).pages_per_month or 0


async def start_period(
    session: AsyncSession, sub: Subscription, plan: PlanCode, start: datetime, end: datetime, reference: str
) -> None:
    """Nouvelle période payée : crédits du mois, valables jusqu'à la fin de la période."""
    sub.plan = plan
    sub.status = SubscriptionStatus.active
    sub.current_period_start, sub.current_period_end = start, end
    offer = await platform.load(session)
    pages = plan_pages(sub, offer)
    granted = await credits.grant(
        session, sub.tenant_id, pages, CreditSource.plan, expires_at=end, reference=reference,
        note=f"Formule {offer.plans[plan].name} : crédits du mois",
    )
    if granted is not None:
        sub.period_pages_granted = pages


async def change_plan(session: AsyncSession, sub: Subscription, plan: PlanCode, reference: str) -> None:
    """Changement de formule en cours de période : on complète jusqu'au quota de la nouvelle formule."""
    sub.plan = plan
    offer = await platform.load(session)
    pages = plan_pages(sub, offer)
    extra = pages - (sub.period_pages_granted or 0)
    end = _aware(sub.current_period_end)
    if extra > 0 and end and end > credits.now():
        granted = await credits.grant(
            session, sub.tenant_id, extra, CreditSource.plan, expires_at=end, reference=reference,
            note=f"Passage à la formule {offer.plans[plan].name} : crédits supplémentaires du mois",
        )
        if granted is not None:
            sub.period_pages_granted = pages


async def grant_pack(session: AsyncSession, tenant_id: uuid.UUID, quantity: int, reference: str) -> int:
    """Attribue la recharge et renvoie le nombre de pages."""
    pack = (await platform.load(session)).pack
    pages = pack.pages * quantity
    await credits.grant(
        session, tenant_id, pages, CreditSource.pack,
        expires_at=credits.now() + timedelta(days=pack.validity_days), reference=reference,
        note=f"Recharge de {pages} crédits",
    )
    return pages


# --- Lancement d'un achat -----------------------------------------------------------------------


def _stripe_price(offer: Platform, kind: CheckoutKind, plan: PlanCode | None) -> str:
    price = offer.pack.stripe_price if kind == CheckoutKind.pack else offer.plans[plan].stripe_price
    if not price:
        raise BillingError("Tarif Stripe non configuré pour cet achat (Plateforme → Abonnements).")
    return price


async def check_stripe_price(price_id: str, amount_eur: int, *, monthly: bool) -> None:
    """Le montant affiché aux clients doit être celui que Stripe prélève."""
    if not price_id:
        raise BillingError("Renseignez l'identifiant du tarif Stripe (price_…) pour vendre en ligne.")
    try:
        async with stripe.client() as api:
            price = await api.get_price(price_id)
    except stripe.StripeError as exc:
        raise BillingError(str(exc)) from None
    recurring = price.get("recurring") or {}
    every_month = recurring.get("interval") == "month" and recurring.get("interval_count", 1) == 1
    if not price.get("active", True):
        raise BillingError("Ce tarif Stripe est archivé : choisissez un tarif actif.")
    if (monthly and not every_month) or (not monthly and recurring):
        raise BillingError("Ce tarif Stripe doit être mensuel." if monthly
                           else "Ce tarif Stripe doit être un paiement unique.")
    if price.get("currency") != "eur" or price.get("unit_amount") != amount_eur * 100:
        raise BillingError(
            f"Le prix saisi ({amount_eur} €) ne correspond pas au tarif Stripe : "
            "créez un tarif de ce montant dans Stripe et collez son identifiant."
        )


async def start_checkout(
    session: AsyncSession, sub: Subscription, user: User, kind: CheckoutKind,
    plan: PlanCode | None, quantity: int,
) -> CheckoutSession | None:
    """Prépare le paiement. Renvoie None si la formule a été changée directement (abonnement en cours)."""
    name = provider()
    if name is None:
        raise BillingError("Le paiement en ligne n'est pas encore configuré : contactez-nous.")
    offer = await platform.load(session)
    if kind == CheckoutKind.plan:
        if plan is None or not (offer.plans[plan].self_serve and offer.plans[plan].visible):
            raise BillingError("Cette formule n'est pas disponible en ligne : contactez-nous.")
        if sub.status in PAID and sub.provider == name and sub.provider_subscription_id:
            if sub.plan == plan:
                raise BillingError("C'est déjà votre formule.")
            await switch_plan(session, sub, plan)
            return None
        quantity = 1
    amount = (offer.pack.price_eur * quantity) if kind == CheckoutKind.pack else offer.plans[plan].price_eur
    checkout = CheckoutSession(
        tenant_id=sub.tenant_id, provider=name, kind=kind, plan=plan, quantity=quantity,
        amount_eur=amount, created_by=user.id,
    )
    session.add(checkout)
    await session.flush()
    front = get_settings().frontend_url.rstrip("/")

    if name == "simulated":
        checkout.provider_session_id = f"sim_{checkout.id.hex}"
        checkout.url = f"{front}/abonnement/simulation/{checkout.id}"
        return checkout

    metadata = {"tenant_id": str(sub.tenant_id), "checkout_id": str(checkout.id), "kind": kind.value,
                "plan": plan.value if plan else "", "quantity": str(quantity)}
    params: dict = {
        "mode": "subscription" if kind == CheckoutKind.plan else "payment",
        "line_items": [{"price": _stripe_price(offer, kind, plan), "quantity": quantity}],
        "client_reference_id": str(sub.tenant_id),
        "metadata": metadata,
        "success_url": f"{front}/abonnement?paiement=ok",
        "cancel_url": f"{front}/abonnement?paiement=annule",
        "allow_promotion_codes": True,
        "billing_address_collection": "required",
        "tax_id_collection": {"enabled": True},
    }
    if sub.provider_customer_id:
        params["customer"] = sub.provider_customer_id
        params["customer_update"] = {"name": "auto", "address": "auto"}
    else:
        params["customer_email"] = user.email
        if kind == CheckoutKind.pack:
            params["customer_creation"] = "always"
    if kind == CheckoutKind.plan:
        params["subscription_data"] = {"metadata": metadata}
    else:
        params["invoice_creation"] = {"enabled": True}
        params["payment_intent_data"] = {"metadata": metadata}
    try:
        async with stripe.client() as api:
            created = await api.create_checkout(params)
    except stripe.StripeError as exc:
        raise BillingError(str(exc)) from None
    checkout.provider_session_id = created.get("id")
    checkout.url = created.get("url")
    return checkout


async def switch_plan(session: AsyncSession, sub: Subscription, plan: PlanCode) -> None:
    """Change la formule d'un abonnement en cours (au prorata côté Stripe)."""
    if sub.provider == "stripe":
        price = _stripe_price(await platform.load(session), CheckoutKind.plan, plan)
        try:
            async with stripe.client() as api:
                current = await api.get_subscription(sub.provider_subscription_id or "")
                items = (current.get("items") or {}).get("data") or []
                if not items:
                    raise BillingError("Abonnement Stripe sans article : contactez-nous.")
                await api.update_subscription(sub.provider_subscription_id or "", {
                    "items": [{"id": items[0]["id"], "price": price}],
                    "proration_behavior": "always_invoice",
                    "metadata": {"tenant_id": str(sub.tenant_id), "plan": plan.value},
                })
        except stripe.StripeError as exc:
            raise BillingError(str(exc)) from None
        # Les crédits suivront la confirmation de Stripe (webhook).
        return
    await change_plan(session, sub, plan, reference=f"simulated:switch:{sub.id}:{uuid.uuid4().hex}")


async def portal_url(sub: Subscription) -> str:
    if provider() != "stripe" or not sub.provider_customer_id:
        raise BillingError("Aucun compte de paiement Stripe pour cette organisation.")
    try:
        async with stripe.client() as api:
            portal = await api.create_portal(
                sub.provider_customer_id, f"{get_settings().frontend_url.rstrip('/')}/abonnement"
            )
    except stripe.StripeError as exc:
        raise BillingError(str(exc)) from None
    return portal["url"]


async def set_cancel(session: AsyncSession, sub: Subscription, cancel: bool) -> None:
    """Résiliation à la fin de la période en cours (ou annulation de la résiliation)."""
    if sub.status not in PAID:
        raise BillingError("Aucun abonnement en cours.")
    if sub.provider == "stripe" and sub.provider_subscription_id:
        try:
            async with stripe.client() as api:
                await api.update_subscription(sub.provider_subscription_id, {"cancel_at_period_end": cancel})
        except stripe.StripeError as exc:
            raise BillingError(str(exc)) from None
    sub.cancel_at_period_end = cancel


# --- Simulation (développement) ----------------------------------------------------------------


async def complete_simulated(session: AsyncSession, checkout: CheckoutSession, sub: Subscription) -> None:
    if checkout.status != CheckoutStatus.open:
        raise BillingError("Ce paiement a déjà été traité.")
    checkout.status = CheckoutStatus.completed
    checkout.completed_at = credits.now()
    reference = f"simulated:{checkout.id}"
    if checkout.kind == CheckoutKind.pack:
        await grant_pack(session, checkout.tenant_id, checkout.quantity, reference)
        return
    sub.provider = "simulated"
    sub.provider_customer_id = sub.provider_customer_id or f"sim_cus_{sub.tenant_id.hex[:12]}"
    sub.provider_subscription_id = f"sim_sub_{checkout.id.hex[:12]}"
    sub.cancel_at_period_end = False
    start = credits.now()
    await start_period(session, sub, checkout.plan or PlanCode.starter, start, add_month(start), reference)


async def renew_simulated(session: AsyncSession, sub: Subscription) -> None:
    """Simule la fin du mois : renouvellement (nouvelles pages) ou fin de l'abonnement résilié."""
    if sub.provider != "simulated" or sub.status not in PAID:
        raise BillingError("Aucun abonnement simulé en cours.")
    start = _aware(sub.current_period_end) or credits.now()
    if sub.cancel_at_period_end:
        sub.status = SubscriptionStatus.canceled
        sub.cancel_at_period_end = False
        return
    await start_period(session, sub, sub.plan, start, add_month(start),
                       reference=f"simulated:renew:{sub.id}:{start.isoformat()}")


# --- Événements Stripe -------------------------------------------------------------------------


def _meta(obj: dict) -> dict:
    return obj.get("metadata") or {}


def _invoice_subscription(invoice: dict) -> tuple[str | None, dict]:
    """Abonnement et métadonnées d'une facture (selon la version de l'API Stripe)."""
    parent = (invoice.get("parent") or {}).get("subscription_details") or {}
    legacy = invoice.get("subscription_details") or {}
    sub_id = parent.get("subscription") or invoice.get("subscription")
    if isinstance(sub_id, dict):
        sub_id = sub_id.get("id")
    return sub_id, (parent.get("metadata") or legacy.get("metadata") or {})


def _line_price(line: dict) -> str | None:
    pricing = (line.get("pricing") or {}).get("price_details") or {}
    price = pricing.get("price") or line.get("price")
    return price.get("id") if isinstance(price, dict) else price


async def _find_subscription(
    session: AsyncSession, tenant_id: str | None, subscription_id: str | None, customer_id: str | None
) -> Subscription | None:
    if tenant_id:
        try:
            return await credits.get_subscription(session, uuid.UUID(tenant_id))
        except ValueError:
            pass
    for column, value in ((Subscription.provider_subscription_id, subscription_id),
                          (Subscription.provider_customer_id, customer_id)):
        if value:
            sub = await session.scalar(select(Subscription).where(column == value))
            if sub is not None:
                return sub
    return None


STATUS = {
    "active": SubscriptionStatus.active,
    "trialing": SubscriptionStatus.active,
    "past_due": SubscriptionStatus.past_due,
    "unpaid": SubscriptionStatus.past_due,
    "canceled": SubscriptionStatus.canceled,
    "incomplete_expired": SubscriptionStatus.canceled,
}


async def handle_stripe_event(session: AsyncSession, event: dict) -> str:
    """Traite un événement Stripe une seule fois ; renvoie ce qui a été fait (pour le journal)."""
    event_id, etype = event.get("id"), event.get("type", "")
    obj = (event.get("data") or {}).get("object") or {}
    if not event_id:
        return "ignoré (sans identifiant)"
    if await session.scalar(select(BillingEvent.id).where(BillingEvent.event_id == event_id)):
        return "déjà traité"
    record = BillingEvent(provider="stripe", event_id=event_id, type=etype[:100])
    session.add(record)
    outcome = "ignoré"
    offer = await platform.load(session)

    if etype == "checkout.session.completed":
        meta = _meta(obj)
        sub = await _find_subscription(session, meta.get("tenant_id") or obj.get("client_reference_id"),
                                       obj.get("subscription"), obj.get("customer"))
        checkout = await session.scalar(
            select(CheckoutSession).where(CheckoutSession.provider_session_id == obj.get("id"))
        )
        if checkout is not None:
            checkout.status = CheckoutStatus.completed
            checkout.completed_at = credits.now()
        if sub is not None:
            record.tenant_id = sub.tenant_id
            if obj.get("customer"):
                sub.provider_customer_id = obj["customer"]
            if obj.get("mode") == "subscription" and obj.get("subscription"):
                sub.provider = "stripe"
                sub.provider_subscription_id = obj["subscription"]
                outcome = "abonnement relié"
            elif meta.get("kind") == "pack" and obj.get("payment_status") == "paid":
                quantity = int(meta.get("quantity") or 1)
                pages = await grant_pack(session, sub.tenant_id, quantity, f"stripe:checkout:{obj.get('id')}")
                outcome = f"recharge de {pages} pages"

    elif etype in ("invoice.paid", "invoice.payment_succeeded"):
        sub_id, meta = _invoice_subscription(obj)
        sub = await _find_subscription(session, meta.get("tenant_id"), sub_id, obj.get("customer")) if sub_id else None
        lines = (obj.get("lines") or {}).get("data") or []
        if sub is not None and lines:
            record.tenant_id = sub.tenant_id
            line = lines[-1]
            plan = offer.plan_for_price(_line_price(line)) or (PlanCode(meta["plan"]) if meta.get("plan") in
                                                       PlanCode._value2member_map_ else sub.plan)
            period = line.get("period") or {}
            sub.provider = "stripe"
            sub.provider_subscription_id = sub_id
            sub.provider_customer_id = obj.get("customer") or sub.provider_customer_id
            reference = f"stripe:invoice:{obj.get('id')}"
            if obj.get("billing_reason") == "subscription_update":
                await change_plan(session, sub, plan, reference)
                outcome = f"formule {offer.plans[plan].name} (changement)"
            else:
                await start_period(session, sub, plan, _ts(period.get("start")) or credits.now(),
                                   _ts(period.get("end")) or add_month(credits.now()), reference)
                outcome = f"formule {offer.plans[plan].name} : crédits du mois attribués"
            sub.status = SubscriptionStatus.active

    elif etype == "invoice.payment_failed":
        sub_id, meta = _invoice_subscription(obj)
        sub = await _find_subscription(session, meta.get("tenant_id"), sub_id, obj.get("customer")) if sub_id else None
        if sub is not None:
            record.tenant_id = sub.tenant_id
            sub.status = SubscriptionStatus.past_due
            outcome = "paiement en échec"

    elif etype in ("customer.subscription.updated", "customer.subscription.deleted"):
        sub = await _find_subscription(session, _meta(obj).get("tenant_id"), obj.get("id"), obj.get("customer"))
        if sub is not None:
            record.tenant_id = sub.tenant_id
            items = (obj.get("items") or {}).get("data") or []
            if etype.endswith("deleted"):
                sub.status = SubscriptionStatus.canceled
                sub.cancel_at_period_end = False
                outcome = "abonnement terminé"
            else:
                sub.status = STATUS.get(obj.get("status", ""), sub.status)
                sub.cancel_at_period_end = bool(obj.get("cancel_at_period_end"))
                end = obj.get("current_period_end") or (items[0].get("current_period_end") if items else None)
                if end:
                    sub.current_period_end = _ts(end)
                plan = offer.plan_for_price(_line_price(items[0])) if items else None
                if plan and plan != sub.plan and sub.status in PAID:
                    await change_plan(session, sub, plan, f"stripe:event:{event_id}")
                outcome = f"abonnement mis à jour ({obj.get('status')})"

    record.summary = {"outcome": outcome}
    return outcome
