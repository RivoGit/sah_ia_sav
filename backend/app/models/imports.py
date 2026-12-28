import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, Timestamps, UUIDPrimaryKey


class ImportStatus(str, enum.Enum):
    queued = "queued"
    processing = "processing"
    done = "done"
    failed = "failed"


class PageStatus(str, enum.Enum):
    pending = "pending"
    extracted = "extracted"
    failed = "failed"


class MatchStatus(str, enum.Enum):
    """Résultat de la recherche de la commande dans la boutique."""

    pending = "pending"  # pas encore cherchée
    confirmed = "confirmed"  # une seule commande + au moins un recoupement (EAN, total…)
    probable = "probable"  # une seule commande, rien pour recouper
    ambiguous = "ambiguous"  # plusieurs commandes possibles
    not_found = "not_found"  # aucun numéro ne correspond
    continuation = "continuation"  # suite de la page précédente
    no_shop = "no_shop"  # aucune boutique choisie
    error = "error"  # boutique injoignable


class Mark(str, enum.Enum):
    """Annotation manuscrite d'une ligne."""

    R = "R"  # retourné : à rembourser
    G = "G"  # gardé
    OK = "OK"  # gardé
    NONE = "NONE"  # aucune marque
    OTHER = "OTHER"  # marque illisible ou inconnue : à vérifier


class Outcome(str, enum.Enum):
    """Décision de remboursement pour une commande."""

    total = "total"  # tous les articles reviennent
    partial = "partial"  # une partie seulement
    none = "none"  # tout est gardé : rien à rembourser
    undetermined = "undetermined"  # les marques lues ne permettent pas de trancher


class DecisionState(str, enum.Enum):
    ready = "ready"  # décision sûre, statut cible connu : à valider
    to_review = "to_review"  # un humain doit vérifier avant toute action
    no_action = "no_action"  # rien à faire (tout gardé, ou déjà au bon statut)
    approved = "approved"  # validée par un humain : sera appliquée dans la boutique
    ignored = "ignored"  # écartée par un humain : aucune action
    applied = "applied"  # statut changé dans la boutique (définitif)


class ApplyResult(str, enum.Enum):
    """Résultat de la dernière tentative d'application dans la boutique."""

    applied = "applied"  # statut changé
    already = "already"  # la commande était déjà au statut cible
    state_changed = "state_changed"  # statut modifié dans la boutique depuis la décision : à revoir
    failed = "failed"  # erreur de la boutique : à relancer


class Review(str, enum.Enum):
    """Choix d'un humain sur une commande (conservé quand les décisions sont recalculées)."""

    approved = "approved"
    ignored = "ignored"


class ImportBatch(UUIDPrimaryKey, Timestamps, Base):
    """Un fichier PDF déposé (un bon = une ou plusieurs pages)."""

    __tablename__ = "imports"
    __table_args__ = (
        Index("ix_imports_tenant_created", "tenant_id", text("created_at DESC"), "id"),
        Index("ix_imports_tenant_name", "tenant_id", func.lower(text("filename"))),
        Index("ix_imports_tenant_person", "tenant_id", "created_by"),
        Index("ix_imports_tenant_sha256", "tenant_id", "file_sha256"),
        Index("ix_imports_tenant_updated", "tenant_id", "updated_at",
              postgresql_where=text("applied_count > 0"), sqlite_where=text("applied_count > 0")),
        # File d'attente : seulement les bons à lire ou en cours.
        Index("ix_imports_queue", "queued_at", postgresql_where=text("status IN ('queued', 'processing')"),
              sqlite_where=text("status IN ('queued', 'processing')")),
        Index("ix_imports_filename_trgm", "filename", postgresql_using="gin",
              postgresql_ops={"filename": "gin_trgm_ops"}),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    shop_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shops.id", ondelete="SET NULL"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[ImportStatus] = mapped_column(
        Enum(ImportStatus, native_enum=False, length=20, name="import_status"),
        nullable=False,
        default=ImportStatus.queued,
    )
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # File d'attente. `busy_until` : le bon est tenu par un processus (lecture, ou envoi des statuts) qui
    # repousse cette date tant qu'il travaille ; passée, un autre processus peut le reprendre.
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    busy_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    # Totaux des pages et des commandes, tenus à jour par `app.models.summary` : les listes et le tableau de
    # bord ne relisent pas toutes les pages. Ne pas les écrire ailleurs.
    pages_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    pages_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    found_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    check_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    order_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    ready_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    review_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    approved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    applied_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    issue_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    partial_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    kept_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    unsure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    pages: Mapped[list["ImportPage"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="ImportPage.page_number"
    )
    orders: Mapped[list["ImportOrder"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="ImportOrder.position"
    )


class ImportPage(UUIDPrimaryKey, Base):
    __tablename__ = "import_pages"
    __table_args__ = (UniqueConstraint("import_id", "page_number", name="uq_import_pages_import_page"),)

    import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imports.id", ondelete="CASCADE"), nullable=False
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    image_path: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[PageStatus] = mapped_column(
        Enum(PageStatus, native_enum=False, length=20, name="page_status"),
        nullable=False,
        default=PageStatus.pending,
    )
    error: Mapped[str | None] = mapped_column(Text)
    # Un crédit est débité pour cette page (rendu si la lecture échoue).
    charged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Lecture brute de l'IA (identifiants, total, lignes…) et coût.
    extraction: Mapped[dict | None] = mapped_column(JSONType)
    model: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Numéros candidats classés, essais dans la boutique et résultat.
    candidates: Mapped[list | None] = mapped_column(JSONType)
    match_status: Mapped[MatchStatus] = mapped_column(
        Enum(MatchStatus, native_enum=False, length=20, name="match_status"),
        nullable=False,
        default=MatchStatus.pending,
    )
    matched_order_id: Mapped[str | None] = mapped_column(String(64), index=True)
    matched_reference: Mapped[str | None] = mapped_column(String(64))
    match_details: Mapped[dict | None] = mapped_column(JSONType)

    batch: Mapped[ImportBatch] = relationship(back_populates="pages")
    lines: Mapped[list["ImportLine"]] = relationship(
        back_populates="page", cascade="all, delete-orphan", order_by="ImportLine.position"
    )


class ImportNumber(Base):
    """Numéros d'une page (commande trouvée, numéros lus) : la recherche passe par cet index, pas par les pages."""

    __tablename__ = "import_numbers"
    __table_args__ = (
        Index("ix_import_numbers_search", "tenant_id", "number", postgresql_include=["kind", "import_id"],
              postgresql_ops={"number": "varchar_pattern_ops"}),
    )

    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("import_pages.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(4), primary_key=True)  # id, ref (référence) ou read (lu sur le bon)
    number: Mapped[str] = mapped_column(String(64), primary_key=True)
    import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imports.id", ondelete="CASCADE"), index=True, nullable=False
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)


class ImportLine(UUIDPrimaryKey, Base):
    """Une ligne d'article lue sur une page."""

    __tablename__ = "import_lines"

    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_pages.id", ondelete="CASCADE"), index=True, nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    article_ref: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ean: Mapped[str | None] = mapped_column(String(32))
    size: Mapped[str | None] = mapped_column(String(32))
    quantity: Mapped[int | None] = mapped_column(Integer)
    quantity_text: Mapped[str | None] = mapped_column(String(32))
    returned_quantity_text: Mapped[str | None] = mapped_column(String(32))
    mark: Mapped[Mark] = mapped_column(
        Enum(Mark, native_enum=False, length=10, name="mark"), nullable=False, default=Mark.NONE
    )
    mark_text: Mapped[str | None] = mapped_column(String(64))
    mark_confidence: Mapped[float | None] = mapped_column(Float)

    # Correction humaine : remplace la lecture de l'IA pour la décision.
    corrected_mark: Mapped[Mark | None] = mapped_column(
        Enum(Mark, native_enum=False, length=10, name="mark")
    )
    corrected_returned: Mapped[str | None] = mapped_column(String(32))
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    page: Mapped[ImportPage] = relationship(back_populates="lines")


class LookupHint(UUIDPrimaryKey, Base):
    """Ce qui a permis de retrouver une commande pour un type de numéro (apprentissage)."""

    __tablename__ = "lookup_hints"
    __table_args__ = (
        UniqueConstraint("shop_id", "signature", "strategy", name="uq_lookup_hints_shop_sig_strategy"),
    )

    shop_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shops.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # Forme du numéro : type supposé + format, ex. « marketplace_order_number:D14 ».
    signature: Mapped[str] = mapped_column(String(120), nullable=False)
    # Méthode de recherche qui a marché : « id », « reference », « field:note:contains ».
    strategy: Mapped[str] = mapped_column(String(120), nullable=False)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImportOrder(UUIDPrimaryKey, Base):
    """Décision pour une commande du bon (une page et ses pages de suite).

    Recalculée à partir des lignes lues : elle n'est jamais saisie à la main ici.
    """

    __tablename__ = "import_orders"
    __table_args__ = (UniqueConstraint("import_id", "position", name="uq_import_orders_import_position"),)

    import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imports.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    page_numbers: Mapped[list] = mapped_column(JSONType, nullable=False)
    match_status: Mapped[MatchStatus] = mapped_column(
        Enum(MatchStatus, native_enum=False, length=20, name="match_status"), nullable=False
    )
    matched_order_id: Mapped[str | None] = mapped_column(String(64), index=True)
    matched_reference: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[Outcome] = mapped_column(
        Enum(Outcome, native_enum=False, length=20, name="outcome"), nullable=False
    )
    state: Mapped[DecisionState] = mapped_column(
        Enum(DecisionState, native_enum=False, length=20, name="decision_state"), nullable=False
    )
    current_status_id: Mapped[int | None] = mapped_column(Integer)
    target_status_id: Mapped[int | None] = mapped_column(Integer)
    # Ce qui empêche toute action (commande non retrouvée, doublon, statut non choisi).
    blockers: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    reasons: Mapped[list] = mapped_column(JSONType, nullable=False)
    lines: Mapped[list] = mapped_column(JSONType, nullable=False)
    lines_refund: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lines_keep: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lines_doubt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Revue humaine.
    review: Mapped[Review | None] = mapped_column(Enum(Review, native_enum=False, length=20, name="review"))
    forced_outcome: Mapped[Outcome | None] = mapped_column(
        Enum(Outcome, native_enum=False, length=20, name="outcome")
    )
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Application dans la boutique (étape F).
    apply_result: Mapped[ApplyResult | None] = mapped_column(
        Enum(ApplyResult, native_enum=False, length=20, name="apply_result")
    )
    apply_message: Mapped[str | None] = mapped_column(Text)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    history_id: Mapped[str | None] = mapped_column(String(64))

    batch: Mapped[ImportBatch] = relationship(back_populates="orders")
