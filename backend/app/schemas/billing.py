import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models import CheckoutKind, CheckoutStatus, CreditSource, MovementKind, PlanCode, SubscriptionStatus


class PlanOut(BaseModel):
    code: PlanCode
    name: str
    price_eur: int | None
    pages_per_month: int | None
    max_shops: int | None
    max_users: int | None
    max_organisations: int | None
    self_serve: bool
    description: str
    featured: bool


class PackOut(BaseModel):
    pages: int
    price_eur: int
    validity_days: int


class OfferOut(BaseModel):
    """Offre publique affichée sur la page d'accueil (sans connexion)."""

    plans: list[PlanOut]
    pack: PackOut
    trial_pages: int
    signup_open: bool
    contact_email: str


class BucketOut(BaseModel):
    id: uuid.UUID
    source: CreditSource
    granted: int
    remaining: int
    expires_at: datetime | None
    note: str | None
    created_at: datetime


class BillingOut(BaseModel):
    provider: str | None  # stripe, simulated ou None (paiement non configuré)
    subscription_provider: str | None  # qui gère l'abonnement en cours (stripe, simulated, manual)
    plan: PlanOut
    status: SubscriptionStatus
    current_period_start: datetime | None
    current_period_end: datetime | None
    cancel_at_period_end: bool
    pages_per_month: int | None
    max_shops: int | None
    max_users: int | None
    # Organisations créées en plus de la première (None = sans limite, 0 = formule d'essai).
    max_organisations: int | None
    organisations_used: int
    # Organisation qui porte l'abonnement, quand celle-ci y est rattachée.
    managed_by: str | None = None
    shops_used: int
    users_used: int
    balance: int
    unlimited: bool = False  # organisation de l'administrateur de la plateforme
    used_this_month: int
    buckets: list[BucketOut]
    plans: list[PlanOut]
    pack: PackOut
    trial_pages: int
    low_credit_alert: int
    max_upload_mb: int  # limites d'un import
    max_pages: int
    portal_available: bool
    can_manage: bool


class MovementOut(BaseModel):
    id: uuid.UUID
    kind: MovementKind
    amount: int
    note: str | None
    import_id: uuid.UUID | None
    import_filename: str | None
    page_number: int | None
    user_name: str | None
    created_at: datetime


class CheckoutIn(BaseModel):
    kind: CheckoutKind
    plan: PlanCode | None = None
    quantity: int = Field(default=1, ge=1, le=20)


class CheckoutOut(BaseModel):
    id: uuid.UUID | None = None
    url: str | None  # page de paiement ; vide si la formule a été changée directement
    message: str


class CheckoutDetailOut(BaseModel):
    id: uuid.UUID
    provider: str
    kind: CheckoutKind
    plan: PlanCode | None
    quantity: int
    amount_eur: int | None
    status: CheckoutStatus
    created_at: datetime


class CancelIn(BaseModel):
    cancel: bool = True


class UrlOut(BaseModel):
    url: str
