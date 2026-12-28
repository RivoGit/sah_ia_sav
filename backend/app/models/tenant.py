import uuid

from sqlalchemy import Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPrimaryKey


class Tenant(UUIDPrimaryKey, Timestamps, Base):
    """Une organisation cliente (ex. Galerie-Chic). Toutes les données métier y sont rattachées."""

    __tablename__ = "tenants"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Organisation dont celle-ci utilise l'abonnement et les crédits ; vide : elle a les siens.
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id", ondelete="SET NULL"), index=True)

    memberships: Mapped[list["Membership"]] = relationship(  # noqa: F821
        back_populates="tenant", cascade="all, delete-orphan"
    )
