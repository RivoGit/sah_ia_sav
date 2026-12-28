import os
from datetime import UTC, datetime

# Base SQLite en mémoire pour les tests : avant tout import de l'application.
os.environ["DATABASE_URL"] = "sqlite+aiosqlite://"
os.environ.setdefault("SECRET_KEY", "cle-de-test-suffisamment-longue-0123456789")
os.environ["ENCRYPTION_KEY"] = "pQ2lXWb2m3Jc8kqYbGQ7m0mY7tq3cJq0p8lVxXy0b2E="
os.environ["OPENAI_API_KEY"] = ""  # jamais d'appel réel à OpenAI pendant les tests

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from pwdlib import PasswordHash  # noqa: E402
from pwdlib.hashers.argon2 import Argon2Hasher  # noqa: E402

from app.core import security  # noqa: E402
from app.core.security import hash_password  # noqa: E402

# Calcul volontairement lent en réel : allégé ici, avant le chargement de l'application.
security._password_hash = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1),))

from app.db.base import Base  # noqa: E402
from app.db.session import get_session, get_sessionmaker  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    CreditSource,
    Membership,
    PlanCode,
    Role,
    Subscription,
    SubscriptionStatus,
    Tenant,
    User,
)
from app.services import credits  # noqa: E402

PASSWORD = "MotDePasse-Test-123"


@pytest_asyncio.fixture
async def sessionmaker():
    # TEST_DATABASE_URL : base PostgreSQL vide réservée aux tests (elle est effacée), pour essayer les vrais verrous.
    if url := os.environ.get("TEST_DATABASE_URL"):
        if not url.rsplit("/", 1)[-1].endswith("_test"):
            raise RuntimeError("TEST_DATABASE_URL doit désigner une base dont le nom finit par _test")
        engine = create_async_engine(url)
    else:
        engine = create_async_engine(
            "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
    async with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest_asyncio.fixture
async def seed(sessionmaker):
    """Deux organisations ; owner@a est propriétaire de A et agent de B."""
    async with sessionmaker() as s:
        a = Tenant(name="Galerie A", slug="galerie-a")
        b = Tenant(name="Boutique B", slug="boutique-b")
        verified = datetime.now(UTC)
        owner = User(email="owner@galerie-a.fr", full_name="Owner A", password_hash=hash_password(PASSWORD),
                     email_verified_at=verified)
        agent = User(email="agent@galerie-a.fr", full_name="Agent A", password_hash=hash_password(PASSWORD),
                     email_verified_at=verified)
        s.add_all([a, b, owner, agent])
        await s.flush()
        s.add_all(
            [
                Membership(tenant_id=a.id, user_id=owner.id, role=Role.owner),
                Membership(tenant_id=b.id, user_id=owner.id, role=Role.agent),
                Membership(tenant_id=a.id, user_id=agent.id, role=Role.agent),
                # Formule sans limite et crédits pour les tests existants.
                Subscription(tenant_id=a.id, plan=PlanCode.business, status=SubscriptionStatus.active),
                Subscription(tenant_id=b.id, plan=PlanCode.business, status=SubscriptionStatus.active),
            ]
        )
        await s.flush()
        for tenant in (a, b):
            await credits.grant(s, tenant.id, 1000, CreditSource.manual, note="tests")
        await s.commit()
        return {"a": a.id, "b": b.id, "owner": owner.id, "agent": agent.id}


@pytest_asyncio.fixture
async def client(sessionmaker):
    async def _session():
        async with sessionmaker() as s:
            yield s

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_sessionmaker] = lambda: sessionmaker
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as c:
        yield c
    app.dependency_overrides.clear()


async def login(client, email: str) -> dict:
    r = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest_asyncio.fixture(autouse=True)
async def storage(tmp_path):
    """Fichiers importés dans un dossier temporaire propre à chaque test."""
    settings = get_settings()
    previous = settings.storage_dir
    settings.storage_dir = tmp_path / "storage"
    yield settings.storage_dir
    settings.storage_dir = previous
