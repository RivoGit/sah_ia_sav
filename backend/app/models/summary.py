"""Totaux et numéros des bons, tenus à jour à chaque écriture de leurs pages ou de leurs commandes.

Les listes, la recherche et le tableau de bord lisent ces valeurs au lieu de parcourir les pages et les
commandes de tous les bons : leur temps de réponse ne dépend plus du nombre de pages lues.
"""

import uuid

from sqlalchemy import and_, case, delete, func, insert, inspect, select, update
from sqlalchemy.event import listens_for
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.models.imports import (
    ApplyResult,
    DecisionState,
    ImportBatch,
    ImportNumber,
    ImportOrder,
    ImportPage,
    MatchStatus,
    Outcome,
    PageStatus,
)

FOUND = (MatchStatus.confirmed, MatchStatus.continuation)
TO_CHECK = (MatchStatus.probable, MatchStatus.ambiguous, MatchStatus.not_found, MatchStatus.error)
NUMBER_FIELDS = ("candidates", "matched_order_id", "matched_reference")


def _count(condition):
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _page_totals() -> dict:
    return {
        "pages_read": _count(ImportPage.status == PageStatus.extracted),
        "pages_failed": _count(ImportPage.status == PageStatus.failed),
        "found_count": _count(ImportPage.match_status.in_(FOUND)),
        "check_count": _count(ImportPage.match_status.in_(TO_CHECK)),
    }


def _order_totals() -> dict:
    # Décision retenue : celle forcée par un humain, sinon celle calculée.
    outcome = func.coalesce(ImportOrder.forced_outcome, ImportOrder.outcome)
    return {
        "order_count": func.count(ImportOrder.id),
        "ready_count": _count(ImportOrder.state == DecisionState.ready),
        "review_count": _count(ImportOrder.state == DecisionState.to_review),
        "approved_count": _count(ImportOrder.state == DecisionState.approved),
        "applied_count": _count(ImportOrder.state == DecisionState.applied),
        "issue_count": _count(and_(
            ImportOrder.state != DecisionState.applied,
            ImportOrder.apply_result.in_([ApplyResult.failed, ApplyResult.state_changed]),
        )),
        "total_count": _count(outcome == Outcome.total.value),
        "partial_count": _count(outcome == Outcome.partial.value),
        "kept_count": _count(outcome == Outcome.none.value),
        "unsure_count": _count(outcome == Outcome.undetermined.value),
    }


def page_numbers(page: ImportPage) -> set[tuple[str, str]]:
    """(nature, numéro) : identifiant et référence de la commande trouvée, numéros lus sur le bon."""
    found = set()
    if page.matched_order_id:
        found.add(("id", page.matched_order_id))
    if page.matched_reference:
        found.add(("ref", page.matched_reference))
    for candidate in page.candidates or []:
        found.add(("read", str(candidate.get("value") or "")))
    clean = {(kind, "".join(number.split()).upper()[:64]) for kind, number in found}
    return {(kind, number) for kind, number in clean if number}


def _totals(session: Session, model, totals: dict, ids: set[uuid.UUID]) -> dict[uuid.UUID, dict]:
    rows = session.execute(
        select(model.import_id, *totals.values()).where(model.import_id.in_(ids)).group_by(model.import_id)
    )
    found = {row[0]: dict(zip(totals, (int(v) for v in row[1:]), strict=True)) for row in rows}
    return {i: found.get(i) or dict.fromkeys(totals, 0) for i in ids}


@listens_for(Session, "after_flush")
def _keep_summary(session: Session, _context) -> None:
    pages: set[uuid.UUID] = set()
    orders: set[uuid.UUID] = set()
    renumber: list[ImportPage] = []
    for group in (session.new, session.dirty, session.deleted):
        for item in group:
            if isinstance(item, ImportPage):
                pages.add(item.import_id)
                if group is not session.deleted and any(
                    inspect(item).attrs[name].history.has_changes() for name in NUMBER_FIELDS
                ):
                    renumber.append(item)
            elif isinstance(item, ImportOrder):
                orders.add(item.import_id)
    pages.discard(None)
    orders.discard(None)
    if not pages and not orders:
        return

    with session.no_autoflush:
        values: dict[uuid.UUID, dict] = {i: {} for i in pages | orders}
        if pages:
            for i, totals in _totals(session, ImportPage, _page_totals(), pages).items():
                values[i] |= totals
        if orders:
            for i, totals in _totals(session, ImportOrder, _order_totals(), orders).items():
                values[i] |= totals
        for i, totals in values.items():
            session.execute(
                update(ImportBatch).where(ImportBatch.id == i).values(**totals)
                .execution_options(synchronize_session=False)
            )
            loaded = session.identity_map.get(session.identity_key(ImportBatch, i))
            if loaded is not None:
                for name, value in totals.items():
                    set_committed_value(loaded, name, value)

        if renumber:
            session.execute(delete(ImportNumber).where(ImportNumber.page_id.in_([p.id for p in renumber]))
                            .execution_options(synchronize_session=False))
            tenants = dict(session.execute(
                select(ImportBatch.id, ImportBatch.tenant_id).where(ImportBatch.id.in_({p.import_id for p in renumber}))
            ).all())
            rows = [
                {"page_id": p.id, "kind": kind, "number": number, "import_id": p.import_id,
                 "tenant_id": tenants[p.import_id]}
                for p in renumber for kind, number in sorted(page_numbers(p)) if p.import_id in tenants
            ]
            if rows:
                session.execute(insert(ImportNumber), rows)
