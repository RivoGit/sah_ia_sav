import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import selectinload

from app.api.routes import admin, auth, billing, dashboard, health, import_list, imports, members, review, shops, tenant
from app.core.config import get_settings
from app.core.i18n import LanguageMiddleware
from app.core.middleware import BodyLimitMiddleware, SecurityHeadersMiddleware
from app.db.session import SessionLocal, engine
from app.models import ImportBatch, ImportStatus
from app.services import ai_prices, credits


log = logging.getLogger(__name__)

# Bien au-dessus de la limite réglable par l'administrateur (qui donne, elle, un message clair).
MAX_UPLOAD_BYTES = 520 * 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    prices = None
    if get_settings().worker_mode == "inline":  # sinon, « app.worker » s'en charge
        await _fail_interrupted()
        prices = asyncio.create_task(ai_prices.keep_current(SessionLocal))
    yield
    if prices:
        prices.cancel()
        await asyncio.gather(prices, return_exceptions=True)
    await engine.dispose()


async def _fail_interrupted() -> None:
    """Lecture dans ce processus : un import en cours lors d'un arrêt ne reprendra pas tout seul.
    (Avec « app.worker », il est repris automatiquement.)"""
    # Les crédits des pages débitées mais pas lues sont rendus.
    async with SessionLocal() as session:
        stuck = await session.scalars(
            select(ImportBatch)
            .options(selectinload(ImportBatch.pages))
            .where(ImportBatch.status.in_([ImportStatus.queued, ImportStatus.processing]))
        )
        for batch in stuck:
            await credits.refund_unfinished(session, batch, "Traitement interrompu par un redémarrage")
            batch.status = ImportStatus.failed
            batch.error = "Traitement interrompu par un redémarrage : relancez-le."
            batch.busy_until = None
        await session.commit()


async def _busy(_: Request, exc: Exception) -> JSONResponse:
    log.warning("Serveur saturé : %s", type(exc).__name__)
    return JSONResponse({"detail": "Serveur très sollicité : réessayez dans un instant"}, 503, {"Retry-After": "5"})


async def _database_error(request: Request, exc: DBAPIError) -> JSONResponse:
    if isinstance(exc, IntegrityError):  # deux enregistrements identiques au même instant
        log.info("Conflit d'écriture sur %s", request.url.path, exc_info=exc)
        return JSONResponse({"detail": "Modifié au même moment par quelqu'un d'autre : réessayez"}, 409)
    if exc.connection_invalidated or getattr(exc.orig, "sqlstate", None) in ("57014", "53300", "57P03", "40P01"):
        return await _busy(request, exc)
    log.error("Erreur de base de données sur %s", request.url.path, exc_info=exc)
    return JSONResponse({"detail": "Erreur du serveur, réessayez plus tard."}, 500)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url="/docs" if settings.is_dev else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.add_exception_handler(PoolTimeout, _busy)
    app.add_exception_handler(DBAPIError, _database_error)
    app.add_middleware(
        BodyLimitMiddleware, upload_path=f"{settings.api_prefix}/imports", upload_limit=MAX_UPLOAD_BYTES
    )
    app.add_middleware(SecurityHeadersMiddleware)
    # Messages en anglais si le client les demande (Accept-Language: en).
    app.add_middleware(LanguageMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type", "Accept-Language"],
    )

    api = APIRouter(prefix=settings.api_prefix)
    # import_list avant imports : « /imports/search » ne doit pas être pris pour un identifiant.
    for module in (health, auth, tenant, dashboard, members, shops, import_list, imports, review, billing, admin):
        api.include_router(module.router)
    app.include_router(api)
    return app


app = create_app()
