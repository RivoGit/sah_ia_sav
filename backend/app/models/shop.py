import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPrimaryKey


class Platform(str, enum.Enum):
    prestashop = "prestashop"
    woocommerce = "woocommerce"
    shopify = "shopify"


class LookupMode(str, enum.Enum):
    """Comment retrouver la commande à partir du numéro lu sur le bon."""

    field = "field"  # filtre sur un champ de commande (ex. numéro marketplace)
    id = "id"  # le numéro est l'identifiant interne de la commande
    reference = "reference"  # le numéro est la référence de la commande


class LookupMatch(str, enum.Enum):
    exact = "exact"
    contains = "contains"


class Shop(UUIDPrimaryKey, Timestamps, Base):
    """Une boutique e-commerce reliée à une organisation."""

    __tablename__ = "shops"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    platform: Mapped[Platform] = mapped_column(
        Enum(Platform, native_enum=False, length=30, name="platform"), nullable=False
    )
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    # Clé API chiffrée (Fernet) ; jamais renvoyée par l'API.
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_hint: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    # Second secret, pour les plateformes qui en demandent deux (WooCommerce : clé + secret).
    api_secret_encrypted: Mapped[str | None] = mapped_column(Text)

    lookup_mode: Mapped[LookupMode] = mapped_column(
        Enum(LookupMode, native_enum=False, length=20, name="lookup_mode"),
        nullable=False,
        default=LookupMode.field,
    )
    lookup_field: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    lookup_match: Mapped[LookupMatch] = mapped_column(
        Enum(LookupMatch, native_enum=False, length=20, name="lookup_match"),
        nullable=False,
        default=LookupMatch.exact,
    )

    # Identifiants des statuts dans la boutique, choisis parmi ceux importés.
    status_total_id: Mapped[int | None] = mapped_column(Integer)
    status_partial_id: Mapped[int | None] = mapped_column(Integer)
    # Demander à la boutique d'envoyer l'e-mail lié au statut (désactivé par défaut).
    notify_customer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_error: Mapped[str | None] = mapped_column(Text)
    states_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def api_secret_set(self) -> bool:
        return bool(self.api_secret_encrypted)

    states: Mapped[list["ShopOrderState"]] = relationship(
        back_populates="shop",
        cascade="all, delete-orphan",
        order_by="ShopOrderState.external_id",
    )


class ShopOrderState(UUIDPrimaryKey, Base):
    """Statut de commande tel qu'il existe dans la boutique (copie locale)."""

    __tablename__ = "shop_order_states"
    __table_args__ = (
        UniqueConstraint("shop_id", "external_id", name="uq_shop_order_states_shop_external"),
    )

    shop_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shops.id", ondelete="CASCADE"), index=True, nullable=False
    )
    external_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # Identifiant d'origine quand la plateforme n'en a pas de numérique
    # (WooCommerce : « wc-refunded » ; Shopify : étiquette).
    code: Mapped[str | None] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    color: Mapped[str | None] = mapped_column(String(20))
    paid: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    shipped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    shop: Mapped[Shop] = relationship(back_populates="states")
