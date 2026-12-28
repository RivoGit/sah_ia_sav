"""Étapes E et F : revue des commandes d'un import, puis application dans la boutique.

Un agent corrige une marque mal lue, rattache la bonne commande quand le bon ne
suffisait pas, puis valide ou écarte chaque commande. Rien n'est envoyé à la
boutique pendant la revue : seules les commandes validées le sont, par
« Appliquer », après un essai à blanc. Chaque geste est journalisé.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, status

from app.api.deps import SessionDep, client_ip
from app.api.routes.imports import (
    APPLYING,
    AgentCtx,
    FactoryDep,
    _detail,
    _get_batch,
    _page,
    _state_names,
    ensure_idle,
)
from app.connectors.base import ConnectorError, LookupUnavailable
from app.extraction.resolver import cross_check, order_snapshot, search_number
from app.extraction.schema import PageExtraction
from app.models import (
    DecisionState,
    ImportBatch,
    Mark,
    MatchStatus,
    Outcome,
    PageStatus,
    Review,
    Shop,
)
from app.schemas.imports import ApplyIn, ApplyOut, ImportDetailOut, LineCorrection, OrderAssign, ReviewIn
from app.services import audit, queue
from app.services.apply import apply_import
from app.services.decisions import decide_import

router = APIRouter(prefix="/imports", tags=["revue"])


async def _editable(session, ctx, import_id: uuid.UUID, *, applying: bool = False) -> tuple[ImportBatch, Shop | None]:
    """Bon à modifier, verrouillé jusqu'à l'enregistrement : deux personnes ne s'écrasent pas."""
    batch = await _get_batch(session, ctx, import_id, lock=True)
    if not applying:
        ensure_idle(batch)
    shop = await session.get(Shop, batch.shop_id) if batch.shop_id else None
    return batch, shop


def _not_applied(batch: ImportBatch, page_number: int) -> None:
    """Une commande déjà changée dans la boutique ne se modifie plus."""
    if any(o.state == DecisionState.applied and page_number in o.page_numbers for o in batch.orders):
        raise HTTPException(status.HTTP_409_CONFLICT, "Commande déjà mise à jour dans la boutique : plus modifiable")


def _record(session, ctx, request: Request, action: str, batch: ImportBatch, data: dict) -> None:
    audit.record(session, action, tenant_id=ctx.tenant.id, user_id=ctx.user.id, batch=batch,
                 data=data, ip_address=client_ip(request))


@router.patch("/{import_id}/pages/{number}/lines/{position}", response_model=ImportDetailOut)
async def correct_line(
    import_id: uuid.UUID, number: int, position: int, body: LineCorrection,
    ctx: AgentCtx, session: SessionDep, request: Request,
) -> ImportDetailOut:
    batch, shop = await _editable(session, ctx, import_id)
    page = _page(batch, number)
    _not_applied(batch, number)
    line = next((ln for ln in page.lines if ln.position == position), None)
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ligne introuvable")
    if body.returned and body.mark != "R":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Une quantité retournée n'a de sens qu'avec R")

    before = (line.corrected_mark or line.mark).value
    line.corrected_mark = Mark(body.mark) if body.mark else None
    line.corrected_returned = body.returned if body.mark else None
    line.corrected_by = ctx.user.id if body.mark else None
    line.corrected_at = datetime.now(UTC) if body.mark else None
    await decide_import(session, batch, shop)
    _record(session, ctx, request, "import.line_corrected", batch, {
        "page": number, "position": position, "read": line.mark.value, "before": before,
        "after": body.mark, "returned": body.returned,
    })
    await session.commit()
    return await _detail(session, await _get_batch(session, ctx, import_id))


@router.post("/{import_id}/pages/{number}/order", response_model=ImportDetailOut)
async def assign_order(
    import_id: uuid.UUID, number: int, body: OrderAssign,
    ctx: AgentCtx, session: SessionDep, request: Request, factory: FactoryDep,
) -> ImportDetailOut:
    """Rattache à la main la commande d'une page (ID, référence ou numéro marketplace)."""
    batch, shop = await _editable(session, ctx, import_id)
    if shop is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cet import n'est lié à aucune boutique")
    page = _page(batch, number)
    _not_applied(batch, number)
    if page.status != PageStatus.extracted:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Page non lue : relancez l'import d'abord")

    value = body.value.strip().lstrip("#")
    await session.commit()  # ni verrou ni connexion gardés pendant les appels à la boutique
    connector = factory(shop)
    try:
        try:
            found = (await search_number(value, shop, connector)).found
        except LookupUnavailable:
            found = {}
        if not found:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Aucune commande ne correspond à « {value} ».")
        if len(found) > 1:
            refs = ", ".join(f"#{o.external_id} ({o.reference})" for o, _ in list(found.values())[:5])
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"Plusieurs commandes correspondent : {refs}. Saisissez l'ID de commande."
            )
        order, strategy = next(iter(found.values()))
        detail = await connector.get_order_detail(order.external_id)
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    finally:
        await connector.aclose()

    batch, shop = await _editable(session, ctx, import_id)  # relu : il a pu changer pendant la recherche
    page = _page(batch, number)
    _not_applied(batch, number)
    outcome, evidence = (
        cross_check(detail, PageExtraction.model_validate(page.extraction)) if detail else ("probable", [])
    )
    who = ctx.user.full_name or ctx.user.email
    message = f"Commande rattachée à la main par {who}."
    if outcome == "mismatch":
        message += " Attention : ses articles ne correspondent pas à ceux du bon."
    previous = page.match_details or {}
    page.match_status = MatchStatus.confirmed
    page.matched_order_id = order.external_id
    page.matched_reference = (detail.order if detail else order).reference
    page.match_details = {
        "manual": True,
        "value": value,
        "signature": None,
        "strategy": strategy,
        "evidence": evidence if outcome != "mismatch" else [],
        "message": message,
        "order": order_snapshot(detail, order),
        "attempts": previous.get("attempts", []),
        "previous_message": previous.get("message"),
    }
    await decide_import(session, batch, shop)
    _record(session, ctx, request, "import.order_assigned", batch, {
        "page": number, "value": value, "order_id": order.external_id, "check": outcome,
    })
    await session.commit()
    return await _detail(session, await _get_batch(session, ctx, import_id))


@router.post("/{import_id}/orders/{position}/review", response_model=ImportDetailOut)
async def review_order(
    import_id: uuid.UUID, position: int, body: ReviewIn,
    ctx: AgentCtx, session: SessionDep, request: Request,
) -> ImportDetailOut:
    batch, shop = await _editable(session, ctx, import_id)
    order = next((o for o in batch.orders if o.position == position), None)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Commande introuvable dans cet import")
    head = order.page_numbers[0]
    _not_applied(batch, head)

    if body.action == "reset":
        order.review = order.forced_outcome = order.review_note = None
        order.reviewed_by = order.reviewed_at = None
    else:
        order.review = Review.approved if body.action == "approve" else Review.ignored
        order.forced_outcome = Outcome(body.outcome) if body.action == "approve" and body.outcome else None
        order.review_note = (body.note or "").strip() or None
        order.reviewed_by = ctx.user.id
        order.reviewed_at = datetime.now(UTC)

    await decide_import(session, batch, shop)
    new = next(o for o in batch.orders if o.page_numbers[0] == head)
    if body.action == "approve" and new.state != DecisionState.approved:
        if new.blockers:
            why = new.blockers[0]
        elif new.outcome == Outcome.undetermined:
            why = "la décision est incertaine : corrigez les marques ou choisissez Total ou Partiel."
        else:
            why = "rien à rembourser pour cette commande."
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, f"Validation impossible : {why}")

    _record(session, ctx, request, f"import.order_{body.action}", batch, {
        "pages": order.page_numbers, "order_id": new.matched_order_id, "outcome": new.outcome.value,
        "forced": body.outcome, "target_status_id": new.target_status_id, "note": body.note,
    })
    await session.commit()
    return await _detail(session, await _get_batch(session, ctx, import_id))


@router.post("/{import_id}/orders/approve-ready", response_model=ImportDetailOut)
async def approve_ready(
    import_id: uuid.UUID, ctx: AgentCtx, session: SessionDep, request: Request,
) -> ImportDetailOut:
    """Valide d'un coup toutes les commandes dont la décision est sûre."""
    batch, shop = await _editable(session, ctx, import_id)
    ready = [o for o in batch.orders if o.state == DecisionState.ready]
    now = datetime.now(UTC)
    for order in ready:
        order.review = Review.approved
        order.reviewed_by = ctx.user.id
        order.reviewed_at = now
    await decide_import(session, batch, shop)
    _record(session, ctx, request, "import.orders_approved", batch, {
        "count": len(ready), "order_ids": [o.matched_order_id for o in ready],
    })
    await session.commit()
    return await _detail(session, await _get_batch(session, ctx, import_id))


@router.post("/{import_id}/apply", response_model=ApplyOut)
async def apply_orders(
    import_id: uuid.UUID, body: ApplyIn,
    ctx: AgentCtx, session: SessionDep, request: Request, factory: FactoryDep,
) -> ApplyOut:
    """Change le statut des commandes validées dans la boutique (ou le simule)."""
    # Droits d'accès et état, avant de réserver le bon.
    ensure_idle(await _get_batch(session, ctx, import_id, light=True))
    if not await queue.hold(session, import_id):
        raise HTTPException(status.HTTP_409_CONFLICT, APPLYING)
    try:
        batch, shop = await _editable(session, ctx, import_id, applying=True)
        if shop is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cet import n'est lié à aucune boutique")
        if not shop.is_active:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Boutique désactivée")
        if not any(o.state == DecisionState.approved for o in batch.orders):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Aucune commande validée à appliquer")

        names = await _state_names(session, shop.id)
        connector = factory(shop)
        try:
            results = await apply_import(
                session, batch, shop, connector, user_id=ctx.user.id, names=names, dry_run=body.dry_run
            )
        finally:
            await connector.aclose()

        counts: dict[str, int] = {}
        for r in results:
            counts[r["action"]] = counts.get(r["action"], 0) + 1
        _record(session, ctx, request, "import.apply_simulated" if body.dry_run else "import.applied", batch, {
            "counts": counts,
            "notify_customer": shop.notify_customer,
            "orders": [
                {k: r[k] for k in ("order_id", "reference", "action", "from_status_id", "to_status_id")}
                | ({"message": r["message"]} if r["action"] in ("failed", "state_changed") else {})
                for r in results
            ],
        })
        await session.commit()
        detail = await _detail(session, await _get_batch(session, ctx, import_id))
        return ApplyOut(dry_run=body.dry_run, notify_customer=shop.notify_customer, results=results, detail=detail)
    finally:
        await session.rollback()
        await queue.release(session, import_id)
