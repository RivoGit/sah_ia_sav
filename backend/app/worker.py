"""Lecture des bons en production : python -m app.worker

Prend les bons dans la file tenue par la base (app/services/queue.py). On peut lancer autant de processus
que nécessaire : ils se partagent le travail. Un arrêt normal remet les bons en cours dans la file ; après
un arrêt brutal, un autre processus les reprend au bout de deux minutes.
"""

import asyncio
import logging
import signal
import tempfile
import time
import uuid
from pathlib import Path

from app.connectors import build_connector
from app.core.config import get_settings
from app.db.session import SessionLocal, engine
from app.extraction.extractor import build_extractor
from app.services import ai_prices, limits, platform, queue
from app.services.pipeline import process_import

log = logging.getLogger("app.worker")

ALIVE = Path(tempfile.gettempdir()) / "sahia-worker-alive"  # lu par la vérification de santé de Docker
POLL = 1.0
PURGE_EVERY = 600


async def _read(import_id: uuid.UUID, attempt: int) -> None:
    started = time.monotonic()
    async with SessionLocal() as session:
        general = (await platform.load(session)).general
    await process_import(
        import_id, sessionmaker=SessionLocal, attempt=attempt, connector_factory=build_connector,
        extractor=build_extractor(general.openai_model, general.openai_reasoning_effort),
    )
    log.info("Import %s terminé en %.0f s", import_id, time.monotonic() - started)


async def run(stop: asyncio.Event) -> None:
    slots = max(1, get_settings().worker_imports)
    running: set[asyncio.Task] = set()
    purged = 0.0
    prices = asyncio.create_task(ai_prices.keep_current(SessionLocal))
    log.info("Prêt : %s bon(s) en même temps", slots)
    while not stop.is_set():
        ALIVE.touch()
        try:
            while len(running) < slots and not stop.is_set():
                async with SessionLocal() as session:
                    taken = await queue.claim_next(session)
                if taken is None:
                    break
                task = asyncio.create_task(_read(*taken))
                running.add(task)
                task.add_done_callback(_finished)
                task.add_done_callback(running.discard)
            if time.monotonic() - purged > PURGE_EVERY:
                async with SessionLocal() as session:
                    await limits.purge(session)
                purged = time.monotonic()
        except Exception:  # noqa: BLE001 - base redémarrée ou injoignable : le processus continue
            log.exception("File d'attente inaccessible, nouvel essai dans 5 s")
            await _pause(stop, 5)
        await _pause(stop, POLL)
    log.info("Arrêt : %s bon(s) remis dans la file", len(running))
    for task in (*running, prices):
        task.cancel()
    await asyncio.gather(*running, prices, return_exceptions=True)
    await engine.dispose()


def _finished(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception():
        log.error("Lecture abandonnée, elle sera reprise", exc_info=task.exception())


async def _pause(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        pass


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in ("SIGTERM", "SIGINT"):
        try:
            loop.add_signal_handler(getattr(signal, name), stop.set)
        except NotImplementedError:  # Windows
            signal.signal(getattr(signal, name), lambda *_: loop.call_soon_threadsafe(stop.set))
    await run(stop)


if __name__ == "__main__":
    asyncio.run(main())
