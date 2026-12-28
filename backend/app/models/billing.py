"""Abonnements, crédits et paiements.

Le solde de crédits n'est jamais stocké tel quel : il se déduit des lots
(`CreditBucket`, ce qui reste de chaque attribution) et chaque mouvement est
inscrit dans `CreditMovement`, pour que tout soit vérifiable.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONType, Timestamps, UUIDPrimaryKey


class PlanCode(str, enum.Enum):
    trial = "trial"
    starter = "starter"
    pro = "pro"
    business = "business"


class SubscriptionStatus(str, enum.Enum):
    trialing = "trialing"  # essai gratuit
    active = "active"
    past_due = "past_due"  # paiement en échec : à régulariser
    canceled = "canceled"


class CreditSource(str, enum.Enum):
    trial = "trial"  # crédits d'essai à l'inscription
    plan = "plan"  # crédits mensuels de la formule
    pack = "pack"  # recharge achetée
    manual = "manual"  # offerts par l'administrateur de la plateforme
    refund = "refund"  # remboursement d'une page dont le lot a disparu


class MovementKind(str, enum.Enum):
    grant = "grant"  # attribution
    debit = "debit"  # page lue
    refund = "refund"  # page en échec : crédit rendu


class CheckoutKind(str, enum.Enum):
    plan = "plan"
    pack = "pack"


class CheckoutStatus(str, enum.Enum):
    open = "open"
    completed = "completed"
    canceled = "canceled"


class Subscription(UUIDPrimaryKey, Timestamps, Base):
    """Formule de l'organisation (une seule ligne par organisation)."""

    __tablename__ = "subscriptions"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    plan: Mapped[PlanCode] = mapped_column(
        Enum(PlanCode, native_enum=False, length=20, name="plan_code"), nullable=False, default=PlanCode.trial
    )
    status: Mapped[SubscriptionStatus] = mapped_column(
        Enum(SubscriptionStatus, native_enum=False, length=20, name="subscription_status"),
        nullable=False,
        default=SubscriptionStatus.trialing,
    )
    # stripe, simulated (développement) ou manual (réglé par l'administrateur de la plateforme).
    provider: Mapped[str | None] = mapped_column(String(20))
    provider_customer_id: Mapped[str | None] = mapped_column(String(100), index=True)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(100), index=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Pages mensuelles déjà attribuées sur la période (évite d'en offrir deux fois
    # en changeant de formule plusieurs fois dans le mois).
    period_pages_granted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Limites sur mesure (formule Business) ; vide = limites de la formule.
    custom_pages_per_month: Mapped[int | None] = mapped_column(Integer)
    custom_max_shops: Mapped[int | None] = mapped_column(Integer)
    custom_max_users: Mapped[int | None] = mapped_column(Integer)


class CreditBucket(UUIDPrimaryKey, Base):
    """Un lot de crédits attribué (essai, mois de formule, recharge…) et ce qu'il en reste."""

    __tablename__ = "credit_buckets"
    __table_args__ = (
        Index("ix_credit_buckets_usable", "tenant_id", "expires_at",
              postgresql_where=text("remaining > 0"), sqlite_where=text("remaining > 0")),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    source: Mapped[CreditSource] = mapped_column(
        Enum(CreditSource, native_enum=False, length=20, name="credit_source"), nullable=False
    )
    granted: Mapped[int] = mapped_column(Integer, nullable=False)
    remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Référence unique de l'origine (facture, paiement…) : une attribution n'est jamais faite deux fois.
    reference: Mapped[str | None] = mapped_column(String(200), unique=True)
    note: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CreditMovement(UUIDPrimaryKey, Base):
    """Journal des crédits : chaque attribution, page lue ou remboursée."""

    __tablename__ = "credit_movements"
    __table_args__ = (
        Index("ix_credit_movements_tenant_created", "tenant_id", text("created_at DESC"),
              postgresql_include=["kind", "amount"]),
        Index("ix_credit_movements_import_page", "import_id", "page_number"),
        Index("ix_credit_movements_month", "created_at", postgresql_include=["kind", "amount"]),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    bucket_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("credit_buckets.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[MovementKind] = mapped_column(
        Enum(MovementKind, native_enum=False, length=20, name="movement_kind"), nullable=False
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)  # positif = crédit, négatif = débit
    import_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("imports.id", ondelete="SET NULL"))
    page_number: Mapped[int | None] = mapped_column(Integer)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CheckoutSession(UUIDPrimaryKey, Timestamps, Base):
    """Achat lancé depuis l'application (abonnement ou recharge)."""

    __tablename__ = "checkout_sessions"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    provider_session_id: Mapped[str | None] = mapped_column(String(200), unique=True)
    kind: Mapped[CheckoutKind] = mapped_column(
        Enum(CheckoutKind, native_enum=False, length=10, name="checkout_kind"), nullable=False
    )
    plan: Mapped[PlanCode | None] = mapped_column(Enum(PlanCode, native_enum=False, length=20, name="plan_code"))
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    amount_eur: Mapped[int | None] = mapped_column(Integer)  # en euros HT, pour l'affichage
    status: Mapped[CheckoutStatus] = mapped_column(
        Enum(CheckoutStatus, native_enum=False, length=20, name="checkout_status"),
        nullable=False,
        default=CheckoutStatus.open,
    )
    url: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BillingEvent(UUIDPrimaryKey, Base):
    """Événement reçu du prestataire de paiement (traité une seule fois)."""

    __tablename__ = "billing_events"

    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    event_id: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    type: Mapped[str] = mapped_column(String(100), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id", ondelete="SET NULL"), index=True)
    summary: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
