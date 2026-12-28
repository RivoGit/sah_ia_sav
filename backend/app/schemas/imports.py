import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.imports import (
    ApplyResult,
    DecisionState,
    ImportStatus,
    Mark,
    MatchStatus,
    Outcome,
    PageStatus,
    Review,
)


class ImportOut(BaseModel):
    id: uuid.UUID
    filename: str
    file_size: int
    shop_id: uuid.UUID | None
    shop_name: str | None
    status: ImportStatus
    error: str | None
    page_count: int
    pages_read: int
    pages_failed: int
    orders_found: int
    orders_to_check: int
    decisions_ready: int
    decisions_to_review: int
    decisions_approved: int
    decisions_applied: int
    created_at: datetime
    created_by_name: str | None
    started_at: datetime | None
    finished_at: datetime | None


class PersonOut(BaseModel):
    id: uuid.UUID
    name: str


class ImportListOut(BaseModel):
    items: list[ImportOut]
    total: int
    page: int
    page_size: int
    counts: dict[str, int]  # par situation : all, running, to_review, to_validate, to_apply, done, failed
    any_import: bool  # faux : l'organisation n'a encore rien déposé
    people: list[PersonOut]


class HistoryChange(BaseModel):
    """Changement de statut demandé à la boutique, et son résultat."""

    order_id: str | None
    reference: str | None
    result: str  # changed | already | state_changed | failed
    from_status_id: int | None
    from_status_name: str | None
    to_status_id: int | None
    to_status_name: str | None
    message: str | None


class HistoryEvent(BaseModel):
    id: uuid.UUID
    created_at: datetime
    action: str
    kind: str  # status | review | import
    user_name: str | None
    import_id: str | None
    import_exists: bool
    filename: str | None
    shop_name: str | None
    order_id: str | None
    page: int | None
    count: int | None
    outcome: str | None
    mark_before: str | None
    mark_after: str | None
    note: str | None
    notify_customer: bool
    changes: list[HistoryChange]


class HistoryCleared(BaseModel):
    deleted: int


class HistoryPage(BaseModel):
    items: list[HistoryEvent]
    total: int
    page: int
    page_size: int
    counts: dict[str, int]  # all, status, review, import
    clearable: int  # lignes affichées par ces filtres qu'un administrateur peut effacer
    people: list[PersonOut]


class PageSummary(BaseModel):
    page_number: int
    status: PageStatus
    error: str | None
    match_status: MatchStatus
    matched_order_id: str | None
    matched_reference: str | None
    best_number: str | None
    lines: int
    marks_r: int
    marks_kept: int
    marks_none: int
    marks_other: int
    low_confidence: bool


class DecisionLineOut(BaseModel):
    page: int
    position: int
    description: str
    ean: str | None
    size: str | None
    quantity_text: str | None
    mark: Mark
    confidence: float | None
    verdict: str  # refund | keep | doubt
    returned: str | None
    note: str | None
    corrected: bool = False
    read_mark: Mark | None = None


class OrderDecisionOut(BaseModel):
    position: int
    page_numbers: list[int]
    match_status: MatchStatus
    matched_order_id: str | None
    matched_reference: str | None
    outcome: Outcome
    state: DecisionState
    current_status_id: int | None
    current_status_name: str | None
    target_status_id: int | None
    target_status_name: str | None
    blockers: list[str]
    reasons: list[str]
    review: Review | None
    forced_outcome: Outcome | None
    review_note: str | None
    reviewed_by_name: str | None
    reviewed_at: datetime | None
    apply_result: ApplyResult | None
    apply_message: str | None
    applied_at: datetime | None
    applied_by_name: str | None
    lines_refund: int
    lines_keep: int
    lines_doubt: int
    lines: list[DecisionLineOut]


class ImportDetailOut(ImportOut):
    pages: list[PageSummary]
    orders: list[OrderDecisionOut]
    input_tokens: int
    output_tokens: int


class LineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    article_ref: str | None
    description: str
    ean: str | None
    size: str | None
    quantity: int | None
    quantity_text: str | None
    returned_quantity_text: str | None
    mark: Mark
    mark_text: str | None
    mark_confidence: float | None
    corrected_mark: Mark | None
    corrected_returned: str | None


class PageDetailOut(PageSummary):
    extraction: dict | None
    candidates: list | None
    match_details: dict | None
    model: str | None
    line_items: list[LineOut]


# ---------- Revue ----------

class LineCorrection(BaseModel):
    """Marque corrigée par un humain ; mark = null annule la correction."""

    mark: Literal["R", "G"] | None
    returned: str | None = Field(default=None, max_length=32, description="« 1/2 » si une partie revient")

    @field_validator("returned")
    @classmethod
    def _fraction(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        match = re.fullmatch(r"\s*(\d{1,3})\s*/\s*(\d{1,3})\s*", value)
        if not match or int(match.group(1)) > int(match.group(2)) or int(match.group(2)) == 0:
            raise ValueError("Format attendu : retournés/commandés, ex. 1/2")
        return f"{int(match.group(1))}/{int(match.group(2))}"


class OrderAssign(BaseModel):
    value: str = Field(min_length=1, max_length=64, description="ID, référence ou n° marketplace")


class ReviewIn(BaseModel):
    action: Literal["approve", "ignore", "reset"]
    outcome: Literal["total", "partial"] | None = None  # décision imposée quand le bon ne suffit pas
    note: str | None = Field(default=None, max_length=500)


# ---------- Application dans la boutique ----------

class ApplyIn(BaseModel):
    dry_run: bool = True  # par défaut : essai à blanc, rien n'est écrit


class ApplyLineOut(BaseModel):
    position: int
    page_numbers: list[int]
    order_id: str | None
    reference: str | None
    action: Literal["would_change", "changed", "already", "state_changed", "failed"]
    from_status_id: int | None
    from_status_name: str | None
    to_status_id: int | None
    to_status_name: str | None
    message: str


class ApplyOut(BaseModel):
    dry_run: bool
    notify_customer: bool
    results: list[ApplyLineOut]
    detail: "ImportDetailOut"
