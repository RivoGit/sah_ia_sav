"""File d'attente des bons : partage entre processus, reprise après un arrêt, crédits justes."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.connectors import build_connector
from app.core.config import get_settings
from app.extraction.extractor import ExtractionError
from app.models import CreditBucket, ImportBatch, ImportNumber, ImportPage, ImportStatus, PageStatus, User
from app.services import credits, pipeline, queue
from app.services.pipeline import process_import
from tests.conftest import login
from tests.fakes import PAGE_DE, FakeExtractor, make_pdf
from tests.test_imports import _shop, _upload, shop_server, use_extractor  # noqa: F401


@pytest.fixture(autouse=True)
def _external(monkeypatch):
    monkeypatch.setattr(get_settings(), "worker_mode", "external")


async def _deposit(client, h, pages=1, name="bon.pdf") -> UUID:
    r = await _upload(client, h, make_pdf(pages), None, name=name, force=True)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "queued"
    return UUID(r.json()["id"])


async def _work(sessionmaker, extractor, taken):
    await process_import(taken[0], attempt=taken[1], sessionmaker=sessionmaker, extractor=extractor,
                         connector_factory=build_connector)


async def _get(sessionmaker, import_id) -> ImportBatch:
    async with sessionmaker() as s:
        return await s.get(ImportBatch, import_id)


async def test_worker_takes_each_import_once(client, seed, sessionmaker):
    h = await login(client, "owner@galerie-a.fr")
    import_id = await _deposit(client, h)
    async with sessionmaker() as s:
        taken = await queue.claim_next(s)
        assert taken == (import_id, 1)
        assert await queue.claim_next(s) is None and await queue.claim(s, import_id) is None
    await _work(sessionmaker, FakeExtractor([PAGE_DE]), taken)
    batch = await _get(sessionmaker, import_id)
    assert (batch.status, batch.pages_read, batch.busy_until) == (ImportStatus.done, 1, None)
    assert batch.order_count == 1
    async with sessionmaker() as s:
        assert "1000001" in set(await s.scalars(select(ImportNumber.number)))


async def test_small_customers_are_not_blocked_by_big_ones(client, seed, sessionmaker):
    a = await login(client, "owner@galerie-a.fr")
    big = [await _deposit(client, a, name=f"a{i}.pdf") for i in range(3)]
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=a)
    small = await _deposit(client, {"Authorization": f"Bearer {r.json()['access_token']}"}, name="b.pdf")
    async with sessionmaker() as s:
        for i, import_id in enumerate([*big, small]):  # SQLite date à la seconde
            await s.execute(update(ImportBatch).where(ImportBatch.id == import_id)
                            .values(queued_at=datetime.now(UTC) - timedelta(minutes=10 - i)))
        await s.commit()
        order = [(await queue.claim_next(s))[0] for _ in range(4)]
    assert order[:2] == [big[0], small]


async def test_interrupted_import_resumes_without_paying_twice(client, seed, sessionmaker, monkeypatch):
    h = await login(client, "owner@galerie-a.fr")
    import_id = await _deposit(client, h, pages=2)
    async with sessionmaker() as s:
        before = await credits.balance(s, seed["a"])
        first = await queue.claim_next(s)

    class Dies(FakeExtractor):
        """Lit une page puis reste bloqué, comme un processus tué en pleine lecture."""

        async def extract(self, *args, **kwargs):
            if self.calls:
                await asyncio.sleep(3600)
            return await super().extract(*args, **kwargs)

    stored, store = asyncio.Event(), pipeline._store_extraction
    monkeypatch.setattr(pipeline, "_store_extraction", lambda *a: (store(*a), stored.set()))
    work = asyncio.create_task(_work(sessionmaker, Dies([PAGE_DE]), first))
    # Sans interroger la base pendant ce temps : SQLite partage ici une seule connexion entre les sessions.
    await asyncio.wait_for(stored.wait(), 30)
    await asyncio.sleep(0.5)
    assert (await _get(sessionmaker, import_id)).pages_read == 1
    async with sessionmaker() as s:  # l'échéance passe : un autre processus reprend le bon
        await s.execute(update(ImportBatch).values(busy_until=datetime.now(UTC) - timedelta(seconds=1)))
        await s.commit()
        second = await queue.claim_next(s)
        assert second == (import_id, 2)
        assert await queue.renew(s, import_id, 1) is False  # le premier n'a plus la main
    work.cancel()
    await asyncio.gather(work, return_exceptions=True)
    assert (await _get(sessionmaker, import_id)).status == ImportStatus.processing  # et ne le remet pas en file

    reader = FakeExtractor([PAGE_DE])
    await _work(sessionmaker, reader, second)
    batch = await _get(sessionmaker, import_id)
    assert (batch.status, batch.pages_read) == (ImportStatus.done, 2)
    assert reader.calls == 1  # la page déjà lue n'est pas relue
    async with sessionmaker() as s:
        assert await credits.balance(s, seed["a"]) == before - 2


async def test_import_that_keeps_crashing_is_given_up(client, seed, sessionmaker):
    h = await login(client, "owner@galerie-a.fr")
    import_id = await _deposit(client, h)
    await _work(sessionmaker, FakeExtractor([PAGE_DE]), (import_id, queue.MAX_ATTEMPTS + 1))
    batch = await _get(sessionmaker, import_id)
    assert batch.status == ImportStatus.failed and "plusieurs fois" in batch.error
    assert (await client.post(f"/imports/{import_id}/retry", headers=h)).status_code == 200
    assert (await _get(sessionmaker, import_id)).attempts == 0


async def test_normal_stop_gives_the_import_back(client, seed, sessionmaker):
    h = await login(client, "owner@galerie-a.fr")
    import_id = await _deposit(client, h)
    async with sessionmaker() as s:
        taken = await queue.claim_next(s)

    reading = asyncio.Event()

    class Slow(FakeExtractor):
        async def extract(self, *args, **kwargs):
            reading.set()
            await asyncio.sleep(3600)

    work = asyncio.create_task(_work(sessionmaker, Slow([PAGE_DE]), taken))
    await asyncio.wait_for(reading.wait(), 60)  # une durée fixe serait trop courte sur un ordinateur chargé
    work.cancel()
    await asyncio.gather(work, return_exceptions=True)
    batch = await _get(sessionmaker, import_id)
    assert (batch.status, batch.attempts, batch.busy_until) == (ImportStatus.queued, 0, None)
    async with sessionmaker() as s:
        assert await queue.claim_next(s) == (import_id, 1)
        page = await s.scalar(select(ImportPage))
        assert page is None or page.status == PageStatus.pending


async def test_only_one_send_at_a_time(client, seed, sessionmaker, shop_server):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h)
    r = await _upload(client, h, make_pdf(1), shop_id)
    import_id = UUID(r.json()["id"])
    async with sessionmaker() as s:
        taken = await queue.claim_next(s)
    await _work(sessionmaker, FakeExtractor([PAGE_DE]), taken)
    async with sessionmaker() as s:
        assert await queue.hold(s, import_id) and not await queue.hold(s, import_id)
    for call in (client.post(f"/imports/{import_id}/apply", json={"dry_run": True}, headers=h),
                 client.post(f"/imports/{import_id}/decide", headers=h), client.delete(f"/imports/{import_id}", headers=h)):
        r = await call
        assert r.status_code == 409 and "déjà en cours" in r.json()["detail"]
    async with sessionmaker() as s:
        await queue.release(s, import_id)
    assert (await client.post(f"/imports/{import_id}/decide", headers=h)).status_code == 200


async def test_platform_admin_has_unlimited_credits(client, seed, sessionmaker):
    """L'organisation de l'administrateur lit sans crédit ; ses pages restent comptées, ses lots intacts."""
    h = await login(client, "owner@galerie-a.fr")
    async with sessionmaker() as s:
        await s.execute(update(User).where(User.email == "owner@galerie-a.fr").values(is_superadmin=True))
        await s.execute(update(CreditBucket).where(CreditBucket.tenant_id == seed["a"]).values(remaining=1))
        await s.commit()
    import_id = await _deposit(client, h, pages=3)
    async with sessionmaker() as s:
        taken = await queue.claim_next(s)
    await _work(sessionmaker, FakeExtractor([PAGE_DE, ExtractionError("illisible"), PAGE_DE]), taken)
    batch = await _get(sessionmaker, import_id)
    assert (batch.status, batch.pages_read, batch.pages_failed) == (ImportStatus.done, 2, 1)
    billing = (await client.get("/billing", headers=h)).json()
    assert (billing["unlimited"], billing["balance"], billing["used_this_month"]) == (True, 1, 2)
    rows = {r["slug"]: r["unlimited"] for r in (await client.get("/admin/tenants", headers=h)).json()["items"]}
    assert rows == {"galerie-a": True, "boutique-b": False}  # il n'est qu'agent de l'autre organisation

    async with sessionmaker() as s:  # droit retiré : les crédits comptent de nouveau
        await s.execute(update(User).values(is_superadmin=False))
        await s.commit()
    assert (await _upload(client, h, make_pdf(3), None, name="suite.pdf", force=True)).status_code == 402
