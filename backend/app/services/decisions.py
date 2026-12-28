"""Décision de remboursement par commande (étape D).

Règles fixes, sans IA :
- R → l'article revient (à rembourser) ; G ou « ok » → l'article est gardé ;
- aucune marque sur tout le bon → remboursement total, même si un article de la
  commande n'y figure pas ;
- ligne sans marque à côté de lignes marquées → l'article est gardé
  (« vide + R = partiel ») ;
- toutes les lignes reviennent → total ; une partie seulement → partiel ;
  tout est gardé → rien à rembourser.

Une ligne douteuse (marque illisible, lecture peu sûre, quantité retournée non
précisée) peut valoir l'un ou
l'autre. On calcule alors toutes les décisions possibles : si elles sont
identiques, la décision est sûre malgré le doute ; sinon la commande part en
vérification. Aucune action n'est proposée tant que la commande n'est pas
formellement retrouvée dans la boutique.
"""

import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ApplyResult,
    DecisionState,
    Review,
    ImportBatch,
    ImportOrder,
    ImportPage,
    Mark,
    MatchStatus,
    Outcome,
    PageStatus,
    Shop,
)

# Mesuré sur 137 lignes réelles : sous 0,8, toutes les marques mal lues étaient signalées.
LOW_CONFIDENCE = 0.8

REFUND, KEEP, DOUBT = "refund", "keep", "doubt"

# Contribution possible d'une ligne : (au moins un article revient, au moins un article est gardé).
Option = tuple[bool, bool]
BACK: Option = (True, False)
KEPT: Option = (False, True)
SPLIT: Option = (True, True)

OUTCOME_LABEL = {
    Outcome.total: "total",
    Outcome.partial: "partiel",
    Outcome.none: "aucun remboursement",
}


@dataclass
class LineInput:
    page: int
    position: int
    description: str = ""
    ean: str | None = None
    article_ref: str | None = None
    size: str | None = None
    quantity: int | None = None
    quantity_text: str | None = None
    returned_quantity_text: str | None = None
    mark: Mark = Mark.NONE
    confidence: float | None = None
    read_mark: Mark | None = None  # lecture de l'IA, si un humain l'a corrigée


@dataclass
class LineVerdict:
    page: int
    position: int
    description: str
    ean: str | None
    size: str | None
    quantity_text: str | None
    mark: str
    confidence: float | None
    verdict: str  # refund | keep | doubt
    returned: str | None = None  # « 1/2 » si une partie seulement revient
    note: str | None = None
    corrected: bool = False
    read_mark: str | None = None


@dataclass
class Decision:
    outcome: Outcome
    certain: bool
    lines: list[LineVerdict]
    reasons: list[str] = field(default_factory=list)

    def count(self, verdict: str) -> int:
        return sum(1 for ln in self.lines if ln.verdict == verdict)


def parse_returned(text: str | None, quantity: int) -> tuple[int, int] | None:
    """« 1/2 » → (1, 2) ; « retour - 1 » → (1, quantité commandée)."""
    if not text:
        return None
    fraction = re.search(r"(\d+)\s*/\s*(\d+)", text)
    if fraction:
        return int(fraction.group(1)), int(fraction.group(2))
    number = re.search(r"\d+", text)
    if number:
        return int(number.group()), quantity
    return None


def _quantity(line: LineInput) -> int:
    if line.quantity and line.quantity > 0:
        return line.quantity
    digits = re.search(r"\d+", line.quantity_text or "")
    return int(digits.group()) if digits else 1


def _line_options(line: LineInput, all_unmarked: bool, handwriting: bool) -> tuple[set[Option], str | None, str | None]:
    """Contributions possibles d'une ligne, quantité retournée lue, remarque."""
    qty = _quantity(line)
    several = qty > 1 or "*" in (line.quantity_text or "")
    unsure = line.confidence is not None and line.confidence < LOW_CONFIDENCE
    pct = f"{line.confidence:.0%}" if line.confidence is not None else "?"

    if line.mark == Mark.R:
        fraction = parse_returned(line.returned_quantity_text, qty)
        returned, note = None, None
        if fraction:
            back, ordered = fraction
            ordered = ordered or qty
            returned = f"{back}/{ordered}"
            if back <= 0 or back > ordered:
                options, note = {BACK, SPLIT, KEPT}, f"quantité retournée incohérente ({returned})"
            elif back < ordered:
                options = {SPLIT}
            else:
                options = {BACK}
        elif several:
            options, note = {BACK, SPLIT}, "quantité retournée non précisée"
        else:
            options = {BACK}
        if unsure:
            options |= {KEPT}
            note = f"R peu sûr ({pct})"
        return options, returned, note

    if line.mark in (Mark.G, Mark.OK):
        if unsure:
            return {KEPT, BACK}, None, f"{line.mark.value} peu sûr ({pct})"
        return {KEPT}, None, None

    if line.mark == Mark.NONE:
        if all_unmarked:
            # Bon sans aucune marque : tout revient (remboursement total).
            if handwriting:
                return {BACK, KEPT}, None, "écriture manuscrite sur la page, mais aucune marque rattachée"
            if unsure:
                return {BACK, KEPT}, None, f"aucune marque lue, lecture peu sûre ({pct})"
            return {BACK}, None, "aucune marque sur le bon : remboursé"
        # Ligne vide à côté de lignes marquées R : l'article est gardé (« vide + R = partiel »).
        if unsure:
            return {BACK, KEPT}, None, f"aucune marque lue, lecture peu sûre ({pct})"
        return {KEPT}, None, "aucune marque : gardé"

    return {BACK, KEPT}, None, "marque illisible"


def _plain(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def missing_rows(lines: list[LineInput], rows: list[dict] | None) -> list[dict]:
    """Articles de la commande que le bon ne mentionne pas."""
    if not rows:
        return []
    eans = {re.sub(r"\D", "", ln.ean or "") for ln in lines}
    eans.discard("")
    refs = {_plain(ln.article_ref) for ln in lines if len(_plain(ln.article_ref)) >= 4}
    missing = []
    for row in rows:
        ean = re.sub(r"\D", "", row.get("ean") or "")
        ref = _plain(row.get("reference"))
        if not ean and len(ref) < 4:
            continue  # rien pour comparer
        if ean and any(ean == e or (len(e) >= 9 and ean.startswith(e)) for e in eans):
            continue
        if len(ref) >= 4 and any(ref in r or r in ref for r in refs):
            continue
        missing.append(row)
    return missing


def _outcome(state: Option) -> Outcome:
    back, kept = state
    if back and kept:
        return Outcome.partial
    if back:
        return Outcome.total
    if kept:
        return Outcome.none
    return Outcome.undetermined


def decide_lines(
    lines: list[LineInput], *, handwriting: bool = False, order_rows: list[dict] | None = None
) -> Decision:
    if not lines:
        return Decision(Outcome.undetermined, False, [], ["Aucune ligne d'article lue sur le bon."])

    all_unmarked = all(ln.mark == Mark.NONE for ln in lines)
    states: set[Option] = {(False, False)}
    verdicts: list[LineVerdict] = []
    for line in lines:
        options, returned, note = _line_options(line, all_unmarked, handwriting)
        states = {(a or c, b or d) for a, b in states for c, d in options}
        if len(options) > 1:
            verdict = DOUBT
        elif options == {KEPT}:
            verdict = KEEP
        else:
            verdict = REFUND
        verdicts.append(
            LineVerdict(
                page=line.page, position=line.position, description=line.description, ean=line.ean,
                size=line.size, quantity_text=line.quantity_text, mark=line.mark.value,
                confidence=line.confidence, verdict=verdict, returned=returned,
                note=note if line.read_mark is None else "corrigé à la revue",
                corrected=line.read_mark is not None,
                read_mark=line.read_mark.value if line.read_mark else None,
            )
        )

    reasons: list[str] = []
    if all_unmarked and not handwriting:
        reasons.append("Aucune marque sur le bon : remboursement total (règle).")

    absent = missing_rows(lines, order_rows)
    if absent:
        # Un article de la commande absent du bon a pu revenir ou non : on ne sait pas. Sauf si le bon
        # ne porte que des R sûrs, ou aucune marque du tout : remboursement total (règles de l'utilisateur,
        # 2026-12-28).
        if states != {BACK}:
            states = {(a or c, b or d) for a, b in states for c, d in (BACK, KEPT)}
        names = ", ".join((r.get("name") or r.get("ean") or "?")[:40] for r in absent[:3])
        reasons.append(f"{len(absent)} article(s) de la commande absent(s) du bon : {names}.")

    possible = {_outcome(s) for s in states}
    doubts = sum(1 for v in verdicts if v.verdict == DOUBT)
    if len(possible) == 1:
        outcome = possible.pop()
        if doubts:
            reasons.append(f"{doubts} ligne(s) incertaine(s), sans effet sur la décision.")
        return Decision(outcome, True, verdicts, reasons)

    labels = " ou ".join(OUTCOME_LABEL[o] for o in Outcome if o in possible and o in OUTCOME_LABEL)
    if doubts:
        reasons.append(f"{doubts} ligne(s) incertaine(s) : la décision peut être {labels}.")
    else:
        reasons.append(f"La décision peut être {labels}.")
    return Decision(Outcome.undetermined, False, verdicts, reasons)


# --- Regroupement des pages et enregistrement ------------------------------------------------


def group_pages(pages: list[ImportPage]) -> list[list[ImportPage]]:
    """Une commande = une page avec en-tête, suivie de ses pages de suite."""
    groups: list[list[ImportPage]] = []
    by_order: dict[str, list[ImportPage]] = {}
    for page in sorted(pages, key=lambda p: p.page_number):
        if page.status != PageStatus.extracted:
            groups.append([page])
            continue
        data = page.extraction or {}
        follows = page.match_status == MatchStatus.continuation or (
            data.get("is_continuation")
            and not page.candidates
            and not page.matched_order_id
        )
        if follows and groups and groups[-1][0].status == PageStatus.extracted:
            groups[-1].append(page)
            continue
        if page.matched_order_id and page.matched_order_id in by_order:
            by_order[page.matched_order_id].append(page)  # en-tête répété sur une autre page
            continue
        group = [page]
        groups.append(group)
        if page.matched_order_id:
            by_order[page.matched_order_id] = group
    return groups


def _line_inputs(group: list[ImportPage]) -> list[LineInput]:
    lines = []
    for page in group:
        for ln in page.lines:
            corrected = ln.corrected_mark is not None
            lines.append(
                LineInput(
                    page=page.page_number, position=ln.position, description=ln.description, ean=ln.ean,
                    article_ref=ln.article_ref, size=ln.size, quantity=ln.quantity,
                    quantity_text=ln.quantity_text,
                    returned_quantity_text=ln.corrected_returned if corrected else ln.returned_quantity_text,
                    mark=ln.corrected_mark if corrected else ln.mark,
                    confidence=1.0 if corrected else ln.mark_confidence,
                    read_mark=ln.mark if corrected else None,
                )
            )
    return lines


MATCH_BLOCKERS = {
    MatchStatus.no_shop: "Aucune boutique choisie : la commande n'a pas été cherchée.",
    MatchStatus.probable: "Commande probable mais non recoupée : à confirmer.",
    MatchStatus.ambiguous: "Plusieurs commandes possibles : à choisir.",
    MatchStatus.not_found: "Commande introuvable dans la boutique.",
    MatchStatus.error: "Boutique injoignable lors de la recherche.",
    MatchStatus.pending: "Commande pas encore cherchée.",
}
FROZEN_COLUMNS = [
    "page_numbers", "match_status", "matched_order_id", "matched_reference", "outcome", "state",
    "current_status_id", "target_status_id", "blockers", "reasons", "lines", "lines_refund", "lines_keep",
    "lines_doubt", "decided_at", "review", "forced_outcome", "review_note", "reviewed_by", "reviewed_at",
    "apply_result", "apply_message", "applied_at", "applied_by", "history_id",
]
MISSING_STATUS = {
    Outcome.total: "Statut « remboursement total » non choisi dans les réglages de la boutique.",
    Outcome.partial: "Statut « remboursement partiel » non choisi dans les réglages de la boutique.",
}


def target_status(shop: Shop | None, outcome: Outcome) -> int | None:
    if shop is None:
        return None
    return {Outcome.total: shop.status_total_id, Outcome.partial: shop.status_partial_id}.get(outcome)


async def decide_import(session: AsyncSession, batch: ImportBatch, shop: Shop | None) -> list[ImportOrder]:
    """(Re)calcule les décisions de toutes les commandes de l'import.

    Les choix de la revue (validée, écartée, décision imposée) sont repris tant
    qu'ils portent sur la même commande ; une validation simple est annulée si
    la décision calculée a changé depuis.
    """
    # Une commande déjà appliquée dans la boutique est figée : on ne la recalcule plus.
    frozen = {
        o.page_numbers[0]: {c: getattr(o, c) for c in FROZEN_COLUMNS}
        for o in batch.orders
        if o.state == DecisionState.applied
    }
    prior = {
        o.page_numbers[0]: dict(
            review=o.review, forced=o.forced_outcome, note=o.review_note, by=o.reviewed_by, at=o.reviewed_at,
            order_id=o.matched_order_id, outcome=o.outcome, target=o.target_status_id,
        )
        for o in batch.orders
        if o.review is not None and o.state != DecisionState.applied
    }
    # Dernier échec d'application : gardé pour l'afficher tant que rien n'a changé.
    last_apply = {
        o.page_numbers[0]: (o.matched_order_id, o.apply_result, o.apply_message)
        for o in batch.orders
        if o.apply_result in (ApplyResult.failed, ApplyResult.state_changed)
    }
    batch.orders.clear()
    await session.flush()

    groups = group_pages(batch.pages)
    order_ids = {g[0].matched_order_id for g in groups if g[0].matched_order_id}
    elsewhere: dict[str, str] = {}
    if order_ids and batch.shop_id:
        rows = await session.execute(
            select(ImportOrder.matched_order_id, ImportBatch.filename, ImportBatch.created_at)
            .join(ImportBatch, ImportOrder.import_id == ImportBatch.id)
            .where(
                ImportBatch.tenant_id == batch.tenant_id,
                ImportBatch.shop_id == batch.shop_id,
                ImportBatch.id != batch.id,
                ImportOrder.matched_order_id.in_(order_ids),
                or_(ImportOrder.review.is_(None), ImportOrder.review != Review.ignored),
            )
        )
        for order_id, filename, created in rows:
            elsewhere.setdefault(order_id, f"{filename} du {created:%d/%m/%Y}")

    now = datetime.now(UTC)
    for position, group in enumerate(groups, start=1):
        head = group[0]
        numbers = [p.page_number for p in group]
        if head.page_number in frozen:
            batch.orders.append(ImportOrder(**{**frozen[head.page_number], "position": position}))
            continue
        details = head.match_details or {}
        snapshot = details.get("order") or {}

        if head.status != PageStatus.extracted:
            decision = Decision(Outcome.undetermined, False, [], [f"Page {head.page_number} non lue : relancez l'import."])
        else:
            decision = decide_lines(
                _line_inputs(group),
                handwriting=any((p.extraction or {}).get("has_handwriting") for p in group),
                order_rows=snapshot.get("rows"),
            )
        reasons = list(decision.reasons)

        # Obstacles qui interdisent toute action, même décidée à la main.
        hard: list[str] = []
        if head.status == PageStatus.extracted and head.match_status in MATCH_BLOCKERS:
            hard.append(MATCH_BLOCKERS[head.match_status])
            if head.match_status == MatchStatus.probable:
                reasons += [f"Différence avec le bon : {e}." for e in details.get("evidence") or []]
        if head.matched_order_id in elsewhere:
            hard.append(f"Commande déjà présente dans un autre import ({elsewhere[head.matched_order_id]}).")

        outcome = decision.outcome
        current = snapshot.get("current_state_id")
        target = target_status(shop, outcome)
        blockers = list(hard)
        if shop is not None and outcome in MISSING_STATUS and target is None:
            blockers.append(MISSING_STATUS[outcome])

        if outcome == Outcome.none:
            state = DecisionState.no_action
            reasons.append("Tous les articles sont gardés : rien à rembourser.")
        elif target is not None and current == target and not blockers:
            state = DecisionState.no_action
            reasons.append("La commande est déjà au statut cible.")
        elif blockers or outcome == Outcome.undetermined:
            state = DecisionState.to_review
        else:
            state = DecisionState.ready

        # Reprise de la revue humaine.
        review = forced = note = by = at = None
        previous = prior.get(head.page_number)
        if previous and previous["order_id"] == head.matched_order_id:
            kept = False
            if previous["review"] == Review.ignored:
                state, kept = DecisionState.ignored, True
            elif previous["forced"] is not None:
                forced_target = target_status(shop, previous["forced"])
                if not hard and forced_target is not None:
                    outcome, target, state, kept = previous["forced"], forced_target, DecisionState.approved, True
                    blockers = []
                    reasons.append(f"Décision imposée à la revue : {OUTCOME_LABEL[outcome]}.")
            elif (
                state == DecisionState.ready
                and outcome == previous["outcome"]
                and target == previous["target"]
            ):
                state, kept = DecisionState.approved, True
            if kept:
                review, forced, note, by, at = (
                    previous["review"], previous["forced"], previous["note"], previous["by"], previous["at"]
                )
            else:
                reasons.insert(0, "Validation annulée : la décision a changé depuis, à revoir.")
        elif previous:
            reasons.insert(0, "Validation annulée : la commande rattachée a changé, à revoir.")

        apply_result = apply_message = None
        failure = last_apply.get(head.page_number)
        if failure and failure[0] == head.matched_order_id:
            apply_result, apply_message = failure[1], failure[2]
            reasons.insert(0, apply_message)

        batch.orders.append(
            ImportOrder(
                position=position,
                page_numbers=numbers,
                match_status=head.match_status,
                matched_order_id=head.matched_order_id,
                matched_reference=head.matched_reference,
                outcome=outcome,
                state=state,
                current_status_id=current,
                target_status_id=target,
                blockers=blockers,
                reasons=blockers + reasons,
                lines=[asdict(v) for v in decision.lines],
                lines_refund=decision.count(REFUND),
                lines_keep=decision.count(KEEP),
                lines_doubt=decision.count(DOUBT),
                decided_at=now,
                review=review,
                forced_outcome=forced,
                review_note=note,
                reviewed_by=by,
                reviewed_at=at,
                apply_result=apply_result,
                apply_message=apply_message,
            )
        )
    await session.flush()
    return batch.orders
