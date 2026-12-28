import asyncio
import hashlib
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer, selectinload

from app.api.deps import Context, SessionDep, client_ip, require_role, require_verified
from app.connectors import ConnectorFactory, get_connector_factory
from app.core.config import get_settings
from app.core.threads import pdf_thread
from app.db.session import get_sessionmaker
from app.extraction.extractor import PageExtractor, get_extractor
from app.extraction.documents import DocumentError, build_pdf
from app.models import (
    DecisionState,
    ImportBatch,
    ImportOrder,
    ImportPage,
    ImportStatus,
    Mark,
    MatchStatus,
    PageStatus,
    Role,
    Shop,
    ShopOrderState,
    User,
)
from app.schemas.imports import (
    ImportDetailOut,
    ImportOut,
    LineOut,
    OrderDecisionOut,
    PageDetailOut,
    PageSummary,
)
from app.services import audit, credits, platform
from app.services.decisions import LOW_CONFIDENCE, decide_import
from app.services.pipeline import import_dir, process_import

router = APIRouter(prefix="/imports", tags=["imports"])

ViewerCtx = Annotated[Context, Depends(require_role(Role.viewer))]
AgentCtx = Annotated[Context, Depends(require_role(Role.agent))]
AdminCtx = Annotated[Context, Depends(require_role(Role.admin))]
ExtractorDep = Annotated[PageExtractor, Depends(get_extractor)]
FactoryDep = Annotated[ConnectorFactory, Depends(get_connector_factory)]
SessionmakerDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_sessionmaker)]

MAX_FILES = 50


APPLYING = "Une application est déjà en cours pour cet import"


def ensure_idle(batch: ImportBatch) -> None:
    """Refuse toute modification pendant la lecture du bon ou l'envoi de ses statuts à la boutique."""
    if batch.status in (ImportStatus.queued, ImportStatus.processing):
        raise HTTPException(status.HTTP_409_CONFLICT, "Traitement en cours : attendez la fin")
    if batch.busy_until is not None and credits.aware(batch.busy_until) > datetime.now(UTC):
        raise HTTPException(status.HTTP_409_CONFLICT, APPLYING)


def _batch_name(names: list[str]) -> str:
    """Nom affiché : le fichier, ou le premier suivi du nombre d'autres (photos page par page)."""
    first = names[0] or "document"
    if len(names) > 1:
        first = f"{first} + {len(names) - 1} autre{'s' if len(names) > 2 else ''}"
    return first[-255:]


def _summary(page: ImportPage) -> PageSummary:
    lines = page.lines
    candidates = page.candidates or []
    return PageSummary(
        page_number=page.page_number,
        status=page.status,
        error=page.error,
        match_status=page.match_status,
        matched_order_id=page.matched_order_id,
        matched_reference=page.matched_reference,
        best_number=(page.match_details or {}).get("value") or (candidates[0]["value"] if candidates else None),
        lines=len(lines),
        marks_r=sum(1 for ln in lines if ln.mark == Mark.R),
        marks_kept=sum(1 for ln in lines if ln.mark in (Mark.G, Mark.OK)),
        marks_none=sum(1 for ln in lines if ln.mark == Mark.NONE),
        marks_other=sum(1 for ln in lines if ln.mark == Mark.OTHER),
        low_confidence=any(
            ln.mark != Mark.NONE and (ln.mark_confidence or 0) < LOW_CONFIDENCE for ln in lines
        ),
    )


def _out(batch: ImportBatch, shop_name: str | None, user_name: str | None) -> dict:
    return dict(
        id=batch.id,
        filename=batch.filename,
        file_size=batch.file_size,
        shop_id=batch.shop_id,
        shop_name=shop_name,
        status=batch.status,
        error=batch.error,
        page_count=batch.page_count,
        pages_read=batch.pages_read,
        pages_failed=batch.pages_failed,
        orders_found=batch.found_count,
        orders_to_check=batch.check_count,
        decisions_ready=batch.ready_count,
        decisions_to_review=batch.review_count,
        decisions_approved=batch.approved_count,
        decisions_applied=batch.applied_count,
        created_at=batch.created_at,
        created_by_name=user_name,
        started_at=batch.started_at,
        finished_at=batch.finished_at,
    )


async def _get_batch(
    session, ctx: Context, import_id: uuid.UUID, *, lock: bool = False, light: bool = False
) -> ImportBatch:
    """Bon avec ses pages et ses commandes. `lock` : réservé jusqu'à la fin de la transaction.
    `light` : pour l'affichage, sans la lecture brute de l'IA."""
    if lock:
        await session.scalar(
            select(ImportBatch.id).where(ImportBatch.id == import_id, ImportBatch.tenant_id == ctx.tenant.id)
            .with_for_update()
        )
    pages = selectinload(ImportBatch.pages)
    batch = await session.scalar(
        select(ImportBatch)
        .options(
            pages.selectinload(ImportPage.lines),
            *([pages.defer(ImportPage.extraction, raiseload=True)] if light else []),
            selectinload(ImportBatch.orders),
        )
        .where(ImportBatch.id == import_id, ImportBatch.tenant_id == ctx.tenant.id)
        .execution_options(populate_existing=True)
    )
    if batch is None or not ctx.can_see_shop(batch.shop_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import introuvable")
    return batch


async def _names(session, batch: ImportBatch) -> tuple[str | None, str | None]:
    shop = await session.get(Shop, batch.shop_id) if batch.shop_id else None
    user = await session.get(User, batch.created_by) if batch.created_by else None
    return (shop.name if shop else None), (user.full_name or user.email if user else None)


@router.get("", response_model=list[ImportOut])
async def list_imports(
    ctx: ViewerCtx, session: SessionDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[ImportOut]:
    rows = (
        await session.scalars(
            select(ImportBatch)
            .where(ImportBatch.tenant_id == ctx.tenant.id, ctx.shop_clause(ImportBatch.shop_id))
            .order_by(ImportBatch.created_at.desc())
            .limit(limit)
        )
    ).all()
    shops = {s.id: s.name for s in await session.scalars(select(Shop).where(Shop.tenant_id == ctx.tenant.id))}
    user_ids = {b.created_by for b in rows if b.created_by}
    users = (
        {u.id: (u.full_name or u.email) for u in await session.scalars(select(User).where(User.id.in_(user_ids)))}
        if user_ids
        else {}
    )
    return [ImportOut(**_out(b, shops.get(b.shop_id), users.get(b.created_by))) for b in rows]


def _store(folder: Path, pdf: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "source.pdf").write_bytes(pdf)


def _start(background: BackgroundTasks, import_id: uuid.UUID, sessionmaker, extractor, factory) -> None:
    """Lecture dans ce processus en développement ; sinon « app.worker » prend le bon dans la file."""
    if get_settings().worker_mode == "inline":
        background.add_task(
            process_import, import_id, sessionmaker=sessionmaker, extractor=extractor, connector_factory=factory
        )


@router.post("", response_model=ImportOut, status_code=status.HTTP_201_CREATED)
async def create_import(
    ctx: AgentCtx,
    session: SessionDep,
    request: Request,
    background: BackgroundTasks,
    sessionmaker: SessionmakerDep,
    extractor: ExtractorDep,
    factory: FactoryDep,
    files: Annotated[list[UploadFile] | None, File(description="PDF, photos ou scans, dans l'ordre des pages")] = None,
    file: Annotated[UploadFile | None, File()] = None,
    shop_id: Annotated[uuid.UUID | None, Form()] = None,
    force: Annotated[bool, Form()] = False,
) -> ImportOut:
    settings = get_settings()
    require_verified(ctx)

    shop = None
    if shop_id is not None:
        shop = await session.scalar(select(Shop).where(Shop.id == shop_id, Shop.tenant_id == ctx.tenant.id))
        if shop is None or not ctx.can_see_shop(shop.id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Boutique introuvable")
    elif ctx.shop_ids is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choisissez la boutique concernée")
    else:
        has_shop = await session.scalar(select(exists().where(Shop.tenant_id == ctx.tenant.id)))
        if has_shop:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choisissez la boutique concernée")

    uploads = [*(files or []), *([file] if file else [])]
    if not uploads:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Aucun fichier reçu")
    if len(uploads) > MAX_FILES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{MAX_FILES} fichiers au maximum par bon")
    general = (await platform.load(session)).general
    await session.commit()  # rend la connexion pendant la réception et l'assemblage des fichiers
    budget = general.max_upload_mb * 1024 * 1024
    received: list[tuple[str, bytes]] = []
    hasher = hashlib.sha256()
    for upload in uploads:
        content = await upload.read(budget + 1)
        budget -= len(content)
        if budget < 0:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"Fichiers trop lourds (max. {general.max_upload_mb} Mo au total)",
            )
        received.append((upload.filename or "document", content))
        await asyncio.to_thread(hasher.update, content)
    try:
        pdf, pages = await pdf_thread(
            build_pdf, received, dpi=settings.render_dpi, max_pages=general.max_pages
        )
    except DocumentError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    if pages == 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Le document ne contient aucune page")

    digest = hasher.hexdigest()
    existing = await session.scalar(
        select(ImportBatch).where(ImportBatch.tenant_id == ctx.tenant.id, ImportBatch.file_sha256 == digest)
    )
    if existing is not None and not force:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Ce fichier a déjà été importé ({existing.filename}, "
            f"{existing.created_at:%d/%m/%Y}). Cochez « importer quand même » pour recommencer.",
        )

    batch = ImportBatch(
        tenant_id=ctx.tenant.id,
        shop_id=shop.id if shop else None,
        created_by=ctx.user.id,
        filename=_batch_name([name for name, _ in received]),
        file_sha256=digest,
        file_size=sum(len(content) for _, content in received),
        page_count=pages,
    )
    session.add(batch)
    await session.flush()

    folder = import_dir(ctx.tenant.id, batch.id)
    try:
        await credits.ensure_available(session, ctx.tenant.id, batch.page_count)
    except credits.InsufficientCredits as exc:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, str(exc)) from None
    # Toujours un PDF ici, même pour des photos : la suite du traitement ne change pas.
    await asyncio.to_thread(_store, folder, pdf)

    audit.record(
        session,
        "import.created",
        tenant_id=ctx.tenant.id,
        user_id=ctx.user.id,
        batch=batch,
        data={"filename": batch.filename, "pages": batch.page_count, "shop_id": str(shop.id) if shop else None},
        ip_address=client_ip(request),
    )
    try:
        await session.commit()
    except Exception:
        await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
        raise
    _start(background, batch.id, sessionmaker, extractor, factory)
    return ImportOut(**_out(batch, shop.name if shop else None, ctx.user.full_name or ctx.user.email))


async def _state_names(session, shop_id: uuid.UUID | None) -> dict[int, str]:
    if shop_id is None:
        return {}
    rows = await session.scalars(select(ShopOrderState).where(ShopOrderState.shop_id == shop_id))
    return {s.external_id: s.name for s in rows}


def _order_out(order: ImportOrder, names: dict[int, str], users: dict) -> OrderDecisionOut:
    return OrderDecisionOut(
        position=order.position,
        page_numbers=order.page_numbers,
        match_status=order.match_status,
        matched_order_id=order.matched_order_id,
        matched_reference=order.matched_reference,
        outcome=order.outcome,
        state=order.state,
        current_status_id=order.current_status_id,
        current_status_name=names.get(order.current_status_id),
        target_status_id=order.target_status_id,
        target_status_name=names.get(order.target_status_id),
        blockers=order.blockers or [],
        reasons=order.reasons,
        review=order.review,
        forced_outcome=order.forced_outcome,
        review_note=order.review_note,
        reviewed_by_name=users.get(order.reviewed_by),
        reviewed_at=order.reviewed_at,
        apply_result=order.apply_result,
        apply_message=order.apply_message,
        applied_at=order.applied_at,
        applied_by_name=users.get(order.applied_by),
        lines_refund=order.lines_refund,
        lines_keep=order.lines_keep,
        lines_doubt=order.lines_doubt,
        lines=order.lines,
    )


async def _detail(session, batch: ImportBatch) -> ImportDetailOut:
    shop_name, user_name = await _names(session, batch)
    names = await _state_names(session, batch.shop_id)
    reviewer_ids = {u for o in batch.orders for u in (o.reviewed_by, o.applied_by) if u}
    users = (
        {u.id: (u.full_name or u.email) for u in await session.scalars(select(User).where(User.id.in_(reviewer_ids)))}
        if reviewer_ids
        else {}
    )
    return ImportDetailOut(
        **_out(batch, shop_name, user_name),
        pages=[_summary(p) for p in batch.pages],
        orders=[_order_out(o, names, users) for o in batch.orders],
        input_tokens=sum(p.input_tokens or 0 for p in batch.pages),
        output_tokens=sum(p.output_tokens or 0 for p in batch.pages),
    )


@router.get("/{import_id}", response_model=ImportDetailOut)
async def get_import(import_id: uuid.UUID, ctx: ViewerCtx, session: SessionDep) -> ImportDetailOut:
    return await _detail(session, await _get_batch(session, ctx, import_id, light=True))


@router.post("/{import_id}/decide", response_model=ImportDetailOut)
async def decide(import_id: uuid.UUID, ctx: AgentCtx, session: SessionDep) -> ImportDetailOut:
    """Recalcule les décisions (après un changement des réglages de la boutique, par ex.)."""
    batch = await _get_batch(session, ctx, import_id, lock=True)
    ensure_idle(batch)
    shop = await session.get(Shop, batch.shop_id) if batch.shop_id else None
    await decide_import(session, batch, shop)
    audit.record(session, "import.decided", tenant_id=ctx.tenant.id, user_id=ctx.user.id,
                 batch=batch,
                 data={"orders": len(batch.orders),
                       "ready": sum(1 for o in batch.orders if o.state == DecisionState.ready)})
    await session.commit()
    return await _detail(session, await _get_batch(session, ctx, import_id))


def _page(batch: ImportBatch, number: int) -> ImportPage:
    page = next((p for p in batch.pages if p.page_number == number), None)
    if page is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page introuvable")
    return page


async def _one_page(session, ctx: Context, import_id: uuid.UUID, number: int, *options) -> ImportPage:
    """Une seule page, sans charger le reste du bon."""
    page = await session.scalar(
        select(ImportPage).join(ImportBatch, ImportBatch.id == ImportPage.import_id).options(*options)
        .where(ImportPage.import_id == import_id, ImportPage.page_number == number,
               ImportBatch.tenant_id == ctx.tenant.id, ctx.shop_clause(ImportBatch.shop_id))
    )
    if page is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page introuvable")
    return page


@router.get("/{import_id}/pages/{number}", response_model=PageDetailOut)
async def get_page(import_id: uuid.UUID, number: int, ctx: ViewerCtx, session: SessionDep) -> PageDetailOut:
    page = await _one_page(session, ctx, import_id, number, selectinload(ImportPage.lines))
    return PageDetailOut(
        **_summary(page).model_dump(),
        extraction=page.extraction,
        candidates=page.candidates,
        match_details=page.match_details,
        model=page.model,
        line_items=[LineOut.model_validate(ln) for ln in page.lines],
    )


@router.get("/{import_id}/pages/{number}/image")
async def get_page_image(import_id: uuid.UUID, number: int, ctx: ViewerCtx, session: SessionDep) -> FileResponse:
    page = await _one_page(session, ctx, import_id, number, defer(ImportPage.extraction), defer(ImportPage.candidates))
    root = get_settings().storage_dir.resolve()
    path = (root / (page.image_path or "")).resolve()
    if not page.image_path or root not in path.parents or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Image introuvable")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/{import_id}/retry", response_model=ImportOut)
async def retry_import(
    import_id: uuid.UUID,
    ctx: AgentCtx,
    session: SessionDep,
    background: BackgroundTasks,
    sessionmaker: SessionmakerDep,
    extractor: ExtractorDep,
    factory: FactoryDep,
) -> ImportOut:
    """Relit les pages en échec et recherche à nouveau les commandes non trouvées."""
    batch = await _get_batch(session, ctx, import_id, lock=True)
    if batch.status == ImportStatus.processing:
        raise HTTPException(status.HTTP_409_CONFLICT, "Traitement déjà en cours")
    if batch.status != ImportStatus.queued:
        ensure_idle(batch)
    to_read = sum(1 for p in batch.pages if p.status != PageStatus.extracted and not p.charged)
    if not batch.pages:
        to_read = batch.page_count
    if to_read:
        require_verified(ctx)
        try:
            await credits.ensure_available(session, ctx.tenant.id, to_read)
        except credits.InsufficientCredits as exc:
            raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, str(exc)) from None
    for page in batch.pages:
        if page.status == PageStatus.failed:
            page.status = PageStatus.pending
        if page.match_status in (MatchStatus.not_found, MatchStatus.ambiguous, MatchStatus.error, MatchStatus.no_shop):
            page.match_status = MatchStatus.pending
    batch.status = ImportStatus.queued
    batch.queued_at, batch.busy_until, batch.attempts = datetime.now(UTC), None, 0
    audit.record(session, "import.retried", tenant_id=ctx.tenant.id, user_id=ctx.user.id,
                 batch=batch)
    await session.commit()
    _start(background, batch.id, sessionmaker, extractor, factory)
    shop_name, user_name = await _names(session, batch)
    return ImportOut(**_out(batch, shop_name, user_name))


@router.delete("/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_import(import_id: uuid.UUID, ctx: AdminCtx, session: SessionDep, request: Request) -> None:
    batch = await _get_batch(session, ctx, import_id, lock=True)
    if batch.status != ImportStatus.queued:
        ensure_idle(batch)
    audit.record(session, "import.deleted", tenant_id=ctx.tenant.id, user_id=ctx.user.id,
                 batch=batch, data={"filename": batch.filename},
                 ip_address=client_ip(request))
    folder = import_dir(ctx.tenant.id, batch.id)
    await session.delete(batch)
    await session.commit()
    await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
