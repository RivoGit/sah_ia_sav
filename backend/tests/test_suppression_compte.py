"""Suppression de son propre compte : ce qui part, ce qui reste, ce qui est refusé."""

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from app.billing import stripe
from app.core.config import get_settings
from app.core.security import hash_password
from app.models import (
    AuditLog,
    CheckoutKind,
    CheckoutSession,
    CreditBucket,
    ImportBatch,
    ImportStatus,
    Membership,
    Platform,
    Role,
    Shop,
    Subscription,
    Tenant,
    User,
)
from tests.conftest import PASSWORD, login

OWNER, AGENT = "owner@galerie-a.fr", "agent@galerie-a.fr"


@pytest_asyncio.fixture(autouse=True)
async def cascades(sessionmaker):
    """SQLite n'applique les suppressions en chaîne que sur demande ; PostgreSQL toujours."""
    async with sessionmaker() as s:
        if s.get_bind().dialect.name == "sqlite":
            await s.execute(text("PRAGMA foreign_keys=ON"))


async def remove(client, headers, password=PASSWORD):
    return await client.post("/auth/delete-account", json={"password": password}, headers=headers)


async def count(sessionmaker, model, *where) -> int:
    async with sessionmaker() as s:
        return await s.scalar(select(func.count()).select_from(model).where(*where))


async def change(sessionmaker, statement_model, where, **values):
    async with sessionmaker() as s:
        for row in await s.scalars(select(statement_model).where(where)):
            for key, value in values.items():
                setattr(row, key, value)
        await s.commit()


async def alone(sessionmaker, seed):
    """L'agent ne travaille plus dans l'organisation A : son compte y reste, désactivé."""
    await change(sessionmaker, Membership, Membership.user_id == seed["agent"], is_active=False)


async def add_import(sessionmaker, tenant_id, user_id, storage, status=ImportStatus.done):
    async with sessionmaker() as s:
        shop = Shop(tenant_id=tenant_id, name="Boutique", platform=Platform.prestashop, base_url="https://x.test",
                    api_key_encrypted="x", api_key_hint="x")
        s.add(shop)
        await s.flush()
        batch = ImportBatch(tenant_id=tenant_id, shop_id=shop.id, created_by=user_id, filename="bon.pdf",
                            file_sha256="0" * 64, file_size=1, page_count=1, status=status)
        s.add(batch)
        await s.flush()
        s.add(AuditLog(tenant_id=tenant_id, user_id=user_id, action="import.created", entity_type="import",
                       entity_id=str(batch.id), import_id=batch.id, filename="bon.pdf", ip_address="10.0.0.1"))
        await s.commit()
    folder = storage / "imports" / str(tenant_id) / str(batch.id)
    folder.mkdir(parents=True)
    (folder / "page-1.jpg").write_bytes(b"image")
    return batch.id


async def test_agent_leaves_and_his_work_stays(client, seed, sessionmaker, storage):
    import_id = await add_import(sessionmaker, seed["a"], seed["agent"], storage)
    headers = await login(client, AGENT)
    plan = (await client.get("/auth/account-deletion", headers=headers)).json()
    assert plan == {"blockers": [], "closing": [], "leaving": ["Galerie A"]}

    assert (await remove(client, headers)).status_code == 204
    assert (await client.get("/auth/me", headers=headers)).status_code == 401
    assert (await client.post("/auth/login", json={"email": AGENT, "password": PASSWORD})).status_code == 401
    async with sessionmaker() as s:
        batch = await s.get(ImportBatch, import_id)
        assert batch.created_by is None
        line = await s.scalar(select(AuditLog).where(AuditLog.import_id == import_id))
        assert (line.user_id, line.ip_address, line.filename) == (None, None, "bon.pdf")
        assert await s.scalar(select(AuditLog.tenant_id).where(AuditLog.action == "account.deleted")) == seed["a"]
    assert (storage / "imports" / str(seed["a"])).exists()
    # L'adresse est libre : on peut se réinscrire.
    r = await client.post("/auth/signup", json={"company": "Neuve", "full_name": "Moi", "email": AGENT,
                                                "password": PASSWORD})
    assert r.status_code == 201, r.text


async def test_email_leaves_the_journal(client, seed, sessionmaker):
    owner = await login(client, OWNER)
    r = await client.post("/members", headers=owner, json={
        "email": "nouveau@exemple.fr", "full_name": "N", "password": PASSWORD, "role": "agent"})
    assert r.status_code == 201, r.text
    assert (await remove(client, await login(client, "nouveau@exemple.fr"))).status_code == 204
    async with sessionmaker() as s:
        rows = list(await s.scalars(select(AuditLog)))
        assert not any("nouveau@exemple.fr" in str(row.data) for row in rows)


async def test_wrong_password_changes_nothing(client, seed, sessionmaker):
    r = await remove(client, await login(client, AGENT), "pas-le-bon")
    assert (r.status_code, r.json()["detail"]) == (400, "Mot de passe actuel incorrect")
    assert await count(sessionmaker, User) == 2


async def test_only_owner_with_a_team_is_refused(client, seed, sessionmaker):
    headers = await login(client, OWNER)
    plan = (await client.get("/auth/account-deletion", headers=headers)).json()
    assert "Galerie A" in plan["blockers"][0]
    r = await remove(client, headers | {"Accept-Language": "en"})
    assert r.status_code == 409 and r.json()["detail"].startswith("You are the only owner of “Galerie A”")
    assert await count(sessionmaker, User) == 2 and await count(sessionmaker, Tenant) == 2

    # Un second propriétaire est nommé : le premier peut partir, l'organisation reste.
    await change(sessionmaker, Membership, Membership.user_id == seed["agent"], role=Role.owner)
    assert (await remove(client, headers)).status_code == 204
    assert await count(sessionmaker, Tenant) == 2
    assert (await client.get("/members", headers=await login(client, AGENT))).status_code == 200


async def test_alone_the_organisation_goes_too(client, seed, sessionmaker, storage):
    await alone(sessionmaker, seed)
    await add_import(sessionmaker, seed["a"], seed["owner"], storage)
    other = await add_import(sessionmaker, seed["b"], seed["owner"], storage)
    headers = await login(client, OWNER)
    plan = (await client.get("/auth/account-deletion", headers=headers)).json()
    assert plan["closing"] == [{"name": "Galerie A", "imports": 1, "shops": 1, "disabled_accounts": 1, "paid": False}]
    assert plan["leaving"] == ["Boutique B"]

    assert (await remove(client, headers)).status_code == 204
    assert await count(sessionmaker, User) == 0
    for model in (ImportBatch, Shop, CreditBucket, Subscription, AuditLog):
        assert await count(sessionmaker, model, model.tenant_id == seed["a"]) == 0
        assert await count(sessionmaker, model, model.tenant_id == seed["b"]) >= 1
    assert not (storage / "imports" / str(seed["a"])).exists()
    assert (storage / "imports" / str(seed["b"]) / str(other) / "page-1.jpg").exists()


async def test_reading_in_progress_is_refused(client, seed, sessionmaker, storage):
    await alone(sessionmaker, seed)
    await add_import(sessionmaker, seed["a"], seed["owner"], storage, ImportStatus.processing)
    r = await remove(client, await login(client, OWNER))
    assert r.status_code == 409 and "en cours de traitement" in r.json()["detail"]
    assert await count(sessionmaker, ImportBatch) == 1


async def test_last_platform_admin_is_refused(client, seed, sessionmaker):
    await change(sessionmaker, User, User.id == seed["agent"], is_superadmin=True)
    headers = await login(client, AGENT)
    r = await remove(client, headers)
    assert r.status_code == 409 and "seul administrateur de la plateforme" in r.json()["detail"]
    async with sessionmaker() as s:
        s.add(User(email="autre@exemple.fr", password_hash=hash_password(PASSWORD), is_superadmin=True))
        await s.commit()
    assert (await remove(client, headers)).status_code == 204


@pytest.mark.parametrize("answer", [200, 404, 500])
async def test_stripe_subscription_is_stopped(client, seed, sessionmaker, monkeypatch, storage, answer):
    """Arrêté (ou déjà arrêté) : le compte part. Stripe en panne : rien n'est effacé."""
    calls = []

    def fake(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/expire"):
            return httpx.Response(400, json={"error": {"message": "déjà fermée"}})
        return httpx.Response(answer, json={} if answer == 200 else {"error": {"message": "panne"}})

    monkeypatch.setattr(get_settings(), "stripe_secret_key", "sk_test_x")
    monkeypatch.setattr(stripe, "TRANSPORT", httpx.MockTransport(fake))
    await alone(sessionmaker, seed)
    await change(sessionmaker, Subscription, Subscription.tenant_id == seed["a"],
                 provider="stripe", provider_subscription_id="sub_1")
    async with sessionmaker() as s:
        s.add(CheckoutSession(tenant_id=seed["a"], provider="stripe", provider_session_id="cs_1",
                              kind=CheckoutKind.pack))
        await s.commit()
    await add_import(sessionmaker, seed["a"], seed["owner"], storage)
    headers = await login(client, OWNER)
    assert (await client.get("/auth/account-deletion", headers=headers)).json()["closing"][0]["paid"] is True

    r = await remove(client, headers)
    assert calls == [("POST", "/v1/checkout/sessions/cs_1/expire"), ("DELETE", "/v1/subscriptions/sub_1")]
    if answer == 500:
        assert r.status_code == 502 and "n'a pas été supprimé" in r.json()["detail"]
        assert await count(sessionmaker, User) == 2 and await count(sessionmaker, ImportBatch) == 1
        assert (storage / "imports" / str(seed["a"])).exists()
    else:
        assert r.status_code == 204, r.text
        assert await count(sessionmaker, User) == 0
