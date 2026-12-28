import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONType, UUIDPrimaryKey


class AuditLog(UUIDPrimaryKey, Base):
    """Journal des actions (connexions, changements, et plus tard chaque appel PrestaShop)."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        # Historique des bons : une organisation, du plus récent au plus ancien.
        Index("ix_audit_logs_import_history", "tenant_id", text("created_at DESC"), "id",
              postgresql_include=["action", "shop_id", "user_id"],
              postgresql_where=text("entity_type = 'import'"), sqlite_where=text("entity_type = 'import'")),
        Index("ix_audit_logs_import_people", "tenant_id", "user_id",
              postgresql_where=text("entity_type = 'import'"), sqlite_where=text("entity_type = 'import'")),
        Index("ix_audit_logs_import_id", "import_id"),
        Index("ix_audit_logs_filename_trgm", "filename", postgresql_using="gin",
              postgresql_ops={"filename": "gin_trgm_ops"}),
        Index("ix_audit_logs_numbers_trgm", "numbers", postgresql_using="gin",
              postgresql_ops={"numbers": "gin_trgm_ops"}),
    )

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id", ondelete="SET NULL"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(100))
    entity_id: Mapped[str | None] = mapped_column(String(100))
    # Bon concerné : recopié ici pour rester lisible et trouvable après la suppression du bon.
    import_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    filename: Mapped[str | None] = mapped_column(String(255))
    shop_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # Commandes citées : « |#1000001|QWERTYUIO| » (# = identifiant exact, sinon référence).
    numbers: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSONType)
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
