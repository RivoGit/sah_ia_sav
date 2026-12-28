"""Deux lecteurs séparés se partagent les bons ; l'un est tué en plein travail. Demande PostgreSQL (vrais verrous)."""

import asyncio
import os
import subprocess
import sys
import time

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import CreditMovement, ImportBatch, ImportOrder, ImportPage, ImportStatus, MovementKind
from app.services import credits
from tests.conftest import login
from tests.fakes import make_pdf
from tests.test_imports import _upload

URL = os.environ.get("TEST_DATABASE_URL")
IMPORTS, PAGES = 30, 3


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL non fourni")
async def test_a_killed_reader_loses_and_charges_nothing(client, seed, sessionmaker, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "worker_mode", "external")
    h = await login(client, "owner@galerie-a.fr")
    async with sessionmaker() as s:
        before = await credits.balance(s, seed["a"])
    for i in range(IMPORTS):
        assert (await _upload(client, h, make_pdf(PAGES), None, name=f"{i}.pdf", force=True)).status_code == 201

    env = os.environ | {"DATABASE_URL": URL, "WORKER_IMPORTS": "3", "STORAGE_DIR": str(get_settings().storage_dir)}
    calls = [tmp_path / "a", tmp_path / "b"]
    readers = [subprocess.Popen([sys.executable, "-m", "tests.lecteur", str(c)], env=env) for c in calls]

    async def finished() -> int:
        async with sessionmaker() as s:
            return await s.scalar(select(func.count()).where(ImportBatch.status == ImportStatus.done))

    try:
        limit = time.monotonic() + 150
        while not (calls[0].exists() and await finished() >= 3):
            assert time.monotonic() < limit, "aucun bon lu"
            await asyncio.sleep(0.3)
        started = calls[0].stat().st_size
        while calls[0].stat().st_size == started:  # une lecture commence : elle dure 0,6 s
            assert time.monotonic() < limit, "le premier lecteur ne prend plus de bon"
            await asyncio.sleep(0.02)
        readers[0].kill()  # sans prévenir, comme une panne
        while await finished() < IMPORTS:
            assert time.monotonic() < limit, "des bons sont restés bloqués"
            await asyncio.sleep(0.5)
    finally:
        for r in readers:
            r.kill()
            r.wait()
    assert calls[1].exists()  # les deux ont travaillé

    async with sessionmaker() as s:
        assert await credits.balance(s, seed["a"]) == before - IMPORTS * PAGES
        assert await s.scalar(select(func.count()).select_from(ImportPage)) == IMPORTS * PAGES
        assert await s.scalar(select(func.count()).select_from(ImportOrder)) == IMPORTS * PAGES  # sans boutique : une par page
        assert await s.scalar(select(func.count()).where(CreditMovement.kind == MovementKind.debit)) == IMPORTS * PAGES
        assert set(await s.scalars(select(ImportBatch.pages_read))) == {PAGES}
        assert max(await s.scalars(select(ImportBatch.attempts))) == 2  # au moins un bon a été repris
