import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPrimaryKey


class Role(str, enum.Enum):
    owner = "owner"  # propriétaire : abonnement, utilisateurs, boutiques
    admin = "admin"  # gère utilisateurs et boutiques
    agent = "agent"  # agent SAV : importe, revoit, valide
    viewer = "viewer"  # lecture seule

    @property
    def level(self) -> int:
        return {"viewer": 0, "agent": 1, "admin": 2, "owner": 3}[self.value]


class User(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Administrateur de la plateforme SAH-IA (pas d'un client).
    is_superadmin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Change avec le mot de passe : les sessions ouvertes avant ne sont plus acceptées.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Adresse confirmée par le lien envoyé à l'inscription (exigée pour consommer des crédits).
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    memberships: Mapped[list["Membership"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Membership(UUIDPrimaryKey, Timestamps, Base):
    """Lien utilisateur ↔ organisation, avec un rôle."""

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_user"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[Role] = mapped_column(
        Enum(Role, native_enum=False, length=20, name="role"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Faux : l'utilisateur ne voit que les boutiques listées dans `shop_links`
    # (sans effet pour les administrateurs et propriétaires, qui voient tout).
    all_shops: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    tenant: Mapped["Tenant"] = relationship(back_populates="memberships")  # noqa: F821
    user: Mapped[User] = relationship(back_populates="memberships")
    shop_links: Mapped[list["MembershipShop"]] = relationship(
        back_populates="membership", cascade="all, delete-orphan"
    )


class MembershipShop(UUIDPrimaryKey, Base):
    """Boutique accessible à un membre dont l'accès est restreint."""

    __tablename__ = "membership_shops"
    __table_args__ = (UniqueConstraint("membership_id", "shop_id", name="uq_membership_shops_membership_shop"),)

    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE"), index=True, nullable=False
    )
    shop_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shops.id", ondelete="CASCADE"), index=True, nullable=False
    )

    membership: Mapped[Membership] = relationship(back_populates="shop_links")
