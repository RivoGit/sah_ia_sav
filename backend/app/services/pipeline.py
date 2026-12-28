"""Traitement d'un import : découpage en pages, lecture IA, recherche des commandes.

Tourne en tâche de fond. Chaque page est enregistrée dès qu'elle est lue, pour
que l'interface affiche la progression. Relancer un import ne refait que ce qui
a échoué ou n'a pas abouti.
"""

import asyncio
import logging
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.connectors import ConnectorFactory
from app.connectors.base import ConnectorError
from app.core.config import get_settings
from app.core.threads import pdf_thread
from app.extraction.extractor import ExtractionError, ExtractionResult, PageExtractor
from app.extraction.identifiers import rank_candidates
from app.extraction.pdf import PdfError, render_pages, right_zoom
from app.extraction.resolver import resolve
from app.extraction.schema import PageExtraction
from app.models import (
    ImportBatch,
    ImportLine,
    ImportPage,
    ImportStatus,
    LookupHint,
    Mark,
    MatchStatus,
    PageStatus,
    Shop,
)
from app.services import credits, platform, queue
from app.services.decisions import decide_import

log = logging.getLogger(__name__)

RETRY_MATCH = {MatchStatus.pending, MatchStatus.error, MatchStatus.no_shop}


def import_dir(tenant_id: uuid.UUID, import_id: uuid.UUID) -> Path:
    return get_settings().storage_dir / "imports" / str(tenant_id) / str(import_id)


async def _load(session: AsyncSession, import_id: uuid.UUID) -> ImportBatch:
    return await session.scalar(
        select(ImportBatch)
        .options(
            selectinload(ImportBatch.pages).selectinload(ImportPage.lines),
            selectinload(ImportBatch.orders),
        )
        .where(ImportBatch.id == import_id)
        .execution_options(populate_existing=True)
    )


async def process_import(
    import_id: uuid.UUID,
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
    extractor: PageExtractor,
    connector_factory: ConnectorFactory,
    attempt: int | None = None,
) -> None:
    """Lit un bon. `attempt` : numéro de l'essai si le bon a déjà été pris dans la file."""
    if attempt is None:
        async with sessionmaker() as session:
            attempt = await queue.claim(session, import_id)
        if attempt is None:
            return  # déjà pris par un autre traitement
    if attempt > queue.MAX_ATTEMPTS:
        await _fail(sessionmaker, import_id, "Lecture interrompue plusieurs fois",
                    "Lecture interrompue plusieurs fois : relancez l'import.")
        return

    work = asyncio.create_task(_run(import_id, sessionmaker, extractor, connector_factory))
    keeper = asyncio.create_task(_keep(sessionmaker, import_id, attempt, work))
    try:
        await work
    except asyncio.CancelledError:
        if not work.cancelled():
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
        async with sessionmaker() as session:
            await queue.give_back(session, import_id, attempt)
        if asyncio.current_task().cancelling():
            raise
    except Exception as exc:  # noqa: BLE001 - une tâche de fond ne doit jamais mourir en silence
        log.exception("Import %s en échec", import_id)
        await _fail(sessionmaker, import_id, "Erreur inattendue pendant la lecture",
                    f"Erreur inattendue : {type(exc).__name__}")
    finally:
        keeper.cancel()


async def _keep(
    sessionmaker: async_sessionmaker[AsyncSession], import_id: uuid.UUID, attempt: int, work: asyncio.Task
) -> None:
    """Signale régulièrement que le bon est toujours en lecture ; s'arrête s'il a été repris ailleurs."""
    while True:
        await asyncio.sleep(queue.RENEW_EVERY)
        try:
            async with sessionmaker() as session:
                if not await queue.renew(session, import_id, attempt):
                    if not work.done():
                        work.cancel()
                    return
        except Exception:  # noqa: BLE001 - base momentanément injoignable : nouvel essai au tour suivant
            log.warning("Import %s : échéance non repoussée", import_id, exc_info=True)


async def _fail(
    sessionmaker: async_sessionmaker[AsyncSession], import_id: uuid.UUID, note: str, error: str
) -> None:
    async with sessionmaker() as session:
        batch = await _load(session, import_id)
        if batch is None:
            return
        await credits.refund_unfinished(session, batch, note)
        batch.status = ImportStatus.failed
        batch.error = error
        batch.busy_until = None
        batch.finished_at = datetime.now(UTC)
        await session.commit()


async def _run(
    import_id: uuid.UUID,
    sessionmaker: async_sessionmaker[AsyncSession],
    extractor: PageExtractor,
    connector_factory: ConnectorFactory,
) -> None:
    settings = get_settings()
    async with sessionmaker() as session:
        batch = await _load(session, import_id)
        if batch is None:
            return
        await session.commit()  # rend la connexion pendant le découpage

        # 1. Découpage en images (une seule fois).
        folder = import_dir(batch.tenant_id, batch.id)
        if not batch.pages:
            try:
                paths = await pdf_thread(
                    render_pages, folder / "source.pdf", folder / "pages", settings.render_dpi
                )
            except (PdfError, OSError) as exc:
                batch.status = ImportStatus.failed
                batch.error = str(exc) if isinstance(exc, PdfError) else "Fichier PDF introuvable ou illisible."
                batch.busy_until = None
                batch.finished_at = datetime.now(UTC)
                await session.commit()
                return
            for number, path in enumerate(paths, start=1):
                batch.pages.append(
                    ImportPage(page_number=number, image_path=str(path.relative_to(settings.storage_dir)))
                )
            batch.page_count = len(paths)
            await session.commit()
            batch = await _load(session, import_id)

        # 2. Lecture des pages par l'IA, en parallèle (limité). Un crédit est débité
        #    par page avant sa lecture, et rendu si elle échoue.
        todo = []
        for p in batch.pages:
            if p.status == PageStatus.extracted:
                continue
            if await credits.debit_page(session, batch, p):
                todo.append(p)
            else:
                p.status = PageStatus.failed
                p.error = credits.NO_CREDIT
        await session.commit()
        general = (await platform.load(session)).general
        semaphore = asyncio.Semaphore(max(1, general.extraction_concurrency))

        async def read(page: ImportPage) -> tuple[ImportPage, ExtractionResult | Exception]:
            async with semaphore:
                try:
                    image = await asyncio.to_thread((settings.storage_dir / page.image_path).read_bytes)
                    zoom = await asyncio.to_thread(right_zoom, image)
                    return page, await extractor.extract(image, "image/jpeg", zoom=zoom)
                except (ExtractionError, OSError) as exc:
                    return page, exc

        reads = [asyncio.create_task(read(p)) for p in todo]
        try:
            for task in asyncio.as_completed(reads):
                page, result = await task
                if isinstance(result, Exception):
                    page.status = PageStatus.failed
                    page.error = str(result) if isinstance(result, ExtractionError) else "Image de la page introuvable."
                    await credits.refund_page(session, batch, page, f"Page non lue : {page.error}")
                else:
                    _store_extraction(page, result)
                await session.commit()
        finally:
            for task in reads:  # erreur ou arrêt : ne pas continuer à payer des lectures perdues
                task.cancel()

        # 3. Recherche des commandes, page par page dans l'ordre.
        batch = await _load(session, import_id)
        shop = await session.get(Shop, batch.shop_id) if batch.shop_id else None
        await _resolve_pages(session, batch, shop, connector_factory)

        # 4. Décision total / partiel par commande.
        await decide_import(session, batch, shop)

        failed = sum(1 for p in batch.pages if p.status == PageStatus.failed)
        batch.status = ImportStatus.failed if failed == len(batch.pages) else ImportStatus.done
        if failed:
            first = next(p.error for p in batch.pages if p.status == PageStatus.failed)
            batch.error = f"{failed} page(s) non lue(s) : {first}"
        batch.busy_until = None
        batch.finished_at = datetime.now(UTC)
        await session.commit()


def _store_extraction(page: ImportPage, result: ExtractionResult) -> None:
    data = result.data
    page.status = PageStatus.extracted
    page.error = None
    page.extraction = data.model_dump(mode="json")
    page.model = result.model[:64]
    page.input_tokens = result.input_tokens
    page.output_tokens = result.output_tokens
    page.extracted_at = datetime.now(UTC)
    page.candidates = [c.as_dict() for c in rank_candidates(data)]
    page.match_status = MatchStatus.pending
    page.lines.clear()
    for position, line in enumerate(data.lines, start=1):
        ean = re.sub(r"\D", "", line.ean or "") or None
        page.lines.append(
            ImportLine(
                position=position,
                article_ref=(line.article_ref or None) and line.article_ref[:120],
                description=line.description,
                ean=ean[:32] if ean else None,
                size=(line.size or None) and line.size[:32],
                quantity=line.quantity,
                quantity_text=line.quantity_text[:32] or None,
                returned_quantity_text=(line.returned_quantity_text or None)
                and line.returned_quantity_text[:32],
                mark=Mark(line.mark),
                mark_text=line.mark_text[:64] or None,
                mark_confidence=line.mark_confidence,
            )
        )


async def _resolve_pages(
    session: AsyncSession, batch: ImportBatch, shop: Shop | None, connector_factory: ConnectorFactory
) -> None:
    pages = [p for p in batch.pages if p.status == PageStatus.extracted]
    if not pages:
        return
    if shop is None:
        for p in pages:
            if p.match_status in RETRY_MATCH:
                p.match_status = MatchStatus.no_shop
                p.match_details = {"message": "Aucune boutique choisie pour cet import."}
        await session.commit()
        return

    rows = await session.scalars(select(LookupHint).where(LookupHint.shop_id == shop.id))
    hint_rows = {(h.signature, h.strategy): h for h in rows}
    hints = {k: h.success_count for k, h in hint_rows.items()}
    await session.commit()  # aucune connexion gardée pendant les appels à la boutique

    connector = connector_factory(shop)
    previous: ImportPage | None = None
    try:
        for page in pages:
            data = PageExtraction.model_validate(page.extraction)
            candidates = rank_candidates(data)
            if page.match_status not in RETRY_MATCH:
                previous = page if page.matched_order_id else previous
                continue

            # Page sans en-tête qui prolonge le tableau de la précédente.
            if data.is_continuation and not candidates and previous and previous.matched_order_id:
                page.match_status = MatchStatus.continuation
                page.matched_order_id = previous.matched_order_id
                page.matched_reference = previous.matched_reference
                page.match_details = {"message": f"Suite de la page {previous.page_number}."}
                await session.commit()
                continue

            result = await resolve(data, candidates, shop, connector, hints)
            page.match_status = result.status
            page.matched_order_id = result.order.external_id if result.order else None
            page.matched_reference = result.order.reference if result.order else None
            page.match_details = result.details()

            if result.status == MatchStatus.confirmed and result.candidate and result.strategy:
                key = (result.candidate.signature, result.strategy)
                hint = hint_rows.get(key)
                if hint is None:
                    hint = LookupHint(shop_id=shop.id, signature=key[0], strategy=key[1], success_count=0)
                    session.add(hint)
                    hint_rows[key] = hint
                hint.success_count += 1
                hint.last_used_at = datetime.now(UTC)
                hints[key] = hint.success_count
            if page.matched_order_id:
                previous = page
            await session.commit()
    except ConnectorError as exc:
        for page in pages:
            if page.match_status in RETRY_MATCH:
                page.match_status = MatchStatus.error
                page.match_details = {"message": str(exc)}
        await session.commit()
    finally:
        await connector.aclose()
