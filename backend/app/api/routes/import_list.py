"""Liste filtrée des imports et historique des actions.

L'historique est lu dans le journal (`audit_logs`), écrit à chaque geste : il garde la trace des
imports supprimés et de chaque changement de statut envoyé à la boutique. Un administrateur peut en effacer
une partie ou la totalité ; l'effacement laisse lui-même une ligne, qui ne s'efface pas.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import and_, case, delete, exists, func, not_, or_, select, text, union

from app.api.deps import SessionDep, client_ip
from app.api.routes.imports import AdminCtx, ViewerCtx, _out
from app.models import (
    AuditLog,
    ImportBatch,
    ImportNumber,
    ImportStatus,
    Membership,
    Shop,
    ShopOrderState,
    User,
)
from app.schemas.imports import (
    HistoryChange,
    HistoryCleared,
    HistoryEvent,
    HistoryPage,
    ImportListOut,
    ImportOut,
    PersonOut,
)
from app.services import audit

router = APIRouter(prefix="/imports", tags=["imports"])

Situation = Literal["running", "to_review", "to_validate", "to_apply", "done", "failed"]
Sort = Literal["newest", "oldest", "name"]
Kind = Literal["status", "review", "import"]

# Gestes affichés dans l'historique, par famille. Les essais à blanc ne changent rien : non repris.
CLEARED = "import.history_cleared"
KINDS: dict[str, tuple[str, ...]] = {
    "status": ("import.applied",),
    "review": (
        "import.order_approve", "import.order_ignore", "import.order_reset", "import.orders_approved",
        "import.order_assigned", "import.line_corrected",
    ),
    "import": ("import.created", "import.retried", "import.decided", "import.deleted", CLEARED),
}
KIND_OF = {action: kind for kind, actions in KINDS.items() for action in actions}


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _clean(q: str | None) -> str:
    return (q or "").strip()


def _number(q: str) -> str:
    return "".join(q.split()).lstrip("#").upper()


def _match_import(tenant_id: uuid.UUID, q: str):
    """Nom du fichier, ID ou référence de commande, ou numéro lu sur le bon (Zalando compris).

    Deux recherches réunies, chacune avec son index : bien plus rapide qu'un « ou » sur chaque bon.
    """
    number = _number(q)
    found = select(ImportBatch.id).where(
        ImportBatch.tenant_id == tenant_id, ImportBatch.filename.ilike(f"%{_like(q)}%", escape="\\")
    )
    if number:
        starts = ImportNumber.number.like(f"{_like(number)}%", escape="\\")
        kinds = ["ref", "read"] if len(number) >= 4 and number.isalnum() else ["ref"]
        found = found.union(select(ImportNumber.import_id).where(
            ImportNumber.tenant_id == tenant_id,
            starts,
            or_(ImportNumber.kind.in_(kinds), and_(ImportNumber.kind == "id", ImportNumber.number == number)),
        ))
    return ImportBatch.id.in_(found)


def _situations() -> dict[str, object]:
    running = ImportBatch.status.in_([ImportStatus.queued, ImportStatus.processing])
    failed = and_(not_(running), or_(ImportBatch.status == ImportStatus.failed, ImportBatch.pages_failed > 0))
    todo = ImportBatch.review_count + ImportBatch.ready_count + ImportBatch.approved_count
    return {
        "running": running,
        "to_review": and_(not_(running), ImportBatch.review_count > 0),
        "to_validate": and_(not_(running), ImportBatch.ready_count > 0),
        "to_apply": and_(not_(running), ImportBatch.approved_count > 0),
        "done": and_(not_(running), not_(failed), todo == 0),
        "failed": failed,
    }


async def _people(session, ids) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: (u.full_name or u.email) for u in await session.scalars(select(User).where(User.id.in_(ids)))}


async def _authors(session, tenant_id: uuid.UUID, did) -> dict[uuid.UUID, str]:
    """Membres de l'organisation qui ont fait quelque chose (`did`) : une vérification par membre."""
    rows = await session.execute(
        select(User.id, User.full_name, User.email).join(Membership, Membership.user_id == User.id)
        .where(Membership.tenant_id == tenant_id, exists().where(did))
    )
    return {i: name or email for i, name, email in rows}


def _choices(people: dict[uuid.UUID, str]) -> list[PersonOut]:
    return [PersonOut(id=i, name=n) for i, n in sorted(people.items(), key=lambda p: p[1].lower())]


@router.get("/search", response_model=ImportListOut)
async def search_imports(
    ctx: ViewerCtx,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    state: Situation | None = None,
    shop_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    sort: Sort = "newest",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ImportListOut:
    visible = and_(ImportBatch.tenant_id == ctx.tenant.id, ctx.shop_clause(ImportBatch.shop_id))
    filters = [visible]
    if words := _clean(q):
        filters.append(_match_import(ctx.tenant.id, words))
    if shop_id:
        filters.append(ImportBatch.shop_id == shop_id)
    if user_id:
        filters.append(ImportBatch.created_by == user_id)
    if since:
        filters.append(ImportBatch.created_at >= since)
    if until:
        filters.append(ImportBatch.created_at < until)

    # Compteurs des onglets : tous les filtres, sauf l'onglet lui-même.
    situations = _situations()
    row = (
        await session.execute(
            select(func.count(), *(func.coalesce(func.sum(case((c, 1), else_=0)), 0) for c in situations.values()))
            .select_from(ImportBatch)
            .where(*filters)
        )
    ).one()
    counts = {"all": row[0], **dict(zip(situations, (int(v) for v in row[1:]), strict=True))}
    total = counts[state or "all"]
    if state:
        filters.append(situations[state])

    order = {
        "newest": (ImportBatch.created_at.desc(), ImportBatch.id),
        "oldest": (ImportBatch.created_at.asc(), ImportBatch.id),
        "name": (func.lower(ImportBatch.filename), ImportBatch.created_at.desc()),
    }[sort]
    page = min(page, max(1, -(-total // page_size)))  # après une suppression, la page peut ne plus exister
    batches = (
        await session.scalars(
            select(ImportBatch)
            .where(*filters)
            .order_by(*order)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    shops = {s.id: s.name for s in await session.scalars(select(Shop).where(Shop.tenant_id == ctx.tenant.id))}
    authors = await _authors(session, ctx.tenant.id, and_(visible, ImportBatch.created_by == User.id))
    people = authors | await _people(session, {b.created_by for b in batches} - set(authors))
    return ImportListOut(
        items=[ImportOut(**_out(b, shops.get(b.shop_id), people.get(b.created_by))) for b in batches],
        total=total,
        page=page,
        page_size=page_size,
        counts=counts,
        any_import=bool(total or await session.scalar(select(exists().where(visible)))),
        people=_choices(authors),
    )


def _event(log: AuditLog, *, person: str | None, exists: bool, shop: Shop | None,
           names: dict[int, str]) -> HistoryEvent:
    data = log.data or {}
    changes = [
        HistoryChange(
            order_id=o.get("order_id"),
            reference=o.get("reference"),
            result=o.get("action") or "failed",
            from_status_id=o.get("from_status_id"),
            from_status_name=names.get(o.get("from_status_id")),
            to_status_id=o.get("to_status_id"),
            to_status_name=names.get(o.get("to_status_id")),
            message=o.get("message"),
        )
        for o in data.get("orders") or []
    ] if log.action == "import.applied" else []
    pages = data.get("pages")
    return HistoryEvent(
        id=log.id,
        created_at=log.created_at,
        action=log.action,
        kind=KIND_OF[log.action],
        user_name=person,
        import_id=log.entity_id,
        import_exists=exists,
        filename=log.filename,
        shop_name=shop.name if shop else None,
        order_id=data.get("order_id"),
        page=data.get("page") or (pages[0] if isinstance(pages, list) and pages else None),
        count=data.get("count") or (pages if isinstance(pages, int) else None),
        outcome=data.get("outcome"),
        mark_before=data.get("before"),
        mark_after=(data.get("after") or data.get("read")) if log.action == "import.line_corrected" else None,
        note=data.get("note"),
        notify_customer=bool(data.get("notify_customer")),
        changes=changes,
    )


@dataclass
class HistoryFilters:
    """Filtres de l'historique : les mêmes pour l'afficher et pour l'effacer."""

    q: Annotated[str | None, Query(max_length=100)] = None
    import_id: uuid.UUID | None = None
    shop_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    since: datetime | None = None
    until: datetime | None = None


def _scope(ctx, f: HistoryFilters) -> tuple[list, list]:
    """(lignes que l'utilisateur a le droit de voir, avec les filtres choisis)."""
    filters = [AuditLog.tenant_id == ctx.tenant.id, AuditLog.entity_type == "import",
               AuditLog.action.in_(list(KIND_OF)), ctx.shop_clause(AuditLog.shop_id)]
    visible = list(filters)
    if f.import_id:
        filters.append(AuditLog.import_id == f.import_id)
    if f.shop_id:
        filters.append(AuditLog.shop_id == f.shop_id)
    if f.user_id:
        filters.append(AuditLog.user_id == f.user_id)
    if f.since:
        filters.append(AuditLog.created_at >= f.since)
    if f.until:
        filters.append(AuditLog.created_at < f.until)
    if words := _clean(f.q):
        number = _number(words)
        # Recherches réunies, chacune avec son index : un « ou » obligerait à relire tout le journal.
        found = [AuditLog.filename.ilike(f"%{_like(words)}%", escape="\\")]
        if number.replace("-", "").isalnum():
            found += [AuditLog.numbers.like(f"%|#{number}|%"), AuditLog.numbers.like(f"%|{number}%")]
        if len(number) >= 4:
            found.append(AuditLog.import_id.in_(
                select(ImportBatch.id).where(ImportBatch.tenant_id == ctx.tenant.id,
                                             _match_import(ctx.tenant.id, words))
            ))
        filters.append(AuditLog.id.in_(
            union(*(select(AuditLog.id).where(AuditLog.tenant_id == ctx.tenant.id, one) for one in found))
        ))
    return visible, filters


@router.get("/history", response_model=HistoryPage)
async def imports_history(
    ctx: ViewerCtx,
    session: SessionDep,
    f: Annotated[HistoryFilters, Depends()],
    kind: Kind | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=500)] = 30,
) -> HistoryPage:
    visible, filters = _scope(ctx, f)
    counted = (await session.execute(
        select(AuditLog.action, func.count()).where(*filters).group_by(AuditLog.action)
    )).all()
    counted_by = {a: n for a, n in counted}
    counts = {"all": sum(counted_by.values())} | {
        k: sum(n for a, n in counted if a in actions) for k, actions in KINDS.items()
    }
    total = counts[kind or "all"]
    if kind:
        filters.append(AuditLog.action.in_(KINDS[kind]))
    page = min(page, max(1, -(-total // page_size)))
    logs = (await session.scalars(
        select(AuditLog).where(*filters).order_by(AuditLog.created_at.desc(), AuditLog.id)
        .offset((page - 1) * page_size).limit(page_size)
    )).all()

    authors = await _authors(session, ctx.tenant.id, and_(*visible, AuditLog.user_id == User.id))
    people = authors | await _people(session, {log.user_id for log in logs} - set(authors))
    existing = set(await session.scalars(
        select(ImportBatch.id).where(ImportBatch.id.in_({log.import_id for log in logs if log.import_id}))
    ))
    shops = {s.id: s for s in await session.scalars(select(Shop).where(Shop.tenant_id == ctx.tenant.id))}
    names: dict[uuid.UUID, dict[int, str]] = {}
    for st in await session.scalars(
        select(ShopOrderState).where(ShopOrderState.shop_id.in_({log.shop_id for log in logs if log.shop_id}))
    ):
        names.setdefault(st.shop_id, {})[st.external_id] = st.name
    return HistoryPage(
        items=[
            _event(
                log,
                person=people.get(log.user_id),
                exists=log.import_id in existing,
                shop=shops.get(log.shop_id),
                names=names.get(log.shop_id, {}),
            )
            for log in logs
        ],
        total=total,
        page=page,
        page_size=page_size,
        counts=counts,
        clearable=total - (counted_by.get(CLEARED, 0) if kind in (None, "import") else 0),
        people=_choices(authors),
    )


async def _erase(session, ctx, request: Request, filters: list, expected: int, error: HTTPException) -> HistoryCleared:
    """Efface d'un seul ordre ; si le nombre a changé entre-temps, rien n'est effacé."""
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SET LOCAL statement_timeout = '300s'"))
    done = await session.execute(delete(AuditLog).where(*filters).execution_options(synchronize_session=False))
    if done.rowcount != expected:
        await session.rollback()
        raise error
    audit.record(session, CLEARED, tenant_id=ctx.tenant.id, user_id=ctx.user.id, entity_type="import",
                 data={"count": expected}, ip_address=client_ip(request))
    await session.commit()
    return HistoryCleared(deleted=expected)


@router.delete("/history", response_model=HistoryCleared)
async def clear_history(
    ctx: AdminCtx,
    session: SessionDep,
    request: Request,
    f: Annotated[HistoryFilters, Depends()],
    expected: Annotated[int, Query(ge=1)],
    kind: Kind | None = None,
) -> HistoryCleared:
    """Efface les lignes que montrent ces filtres. `expected` : le nombre annoncé à l'écran."""
    _, filters = _scope(ctx, f)
    filters.append(AuditLog.action != CLEARED)
    if kind:
        filters.append(AuditLog.action.in_(KINDS[kind]))
    return await _erase(session, ctx, request, filters, expected, HTTPException(
        status.HTTP_409_CONFLICT, "L'historique a changé entre-temps : vérifiez puis recommencez"
    ))


@router.delete("/history/{event_id}", response_model=HistoryCleared)
async def delete_event(event_id: uuid.UUID, ctx: AdminCtx, session: SessionDep, request: Request) -> HistoryCleared:
    visible, _ = _scope(ctx, HistoryFilters())
    return await _erase(session, ctx, request, [*visible, AuditLog.id == event_id, AuditLog.action != CLEARED], 1,
                        HTTPException(status.HTTP_404_NOT_FOUND, "Ligne d'historique introuvable"))
