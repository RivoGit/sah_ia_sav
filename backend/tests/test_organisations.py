"""Organisations créées selon la formule, et utilisateurs rattachés à celles qu'ils voient."""

import uuid

import pytest_asyncio
from sqlalchemy import select

from app.models import (
    CreditSource,
    ImportBatch,
    ImportPage,
    Membership,
    PlanCode,
    Platform,
    Role,
    Shop,
    Subscription,
    SubscriptionStatus,
    Tenant,
    User,
)
from app.services import credits
from tests.conftest import PASSWORD, login

NEW = {"email": "nouveau@exemple.fr", "full_name": "Nouveau", "password": PASSWORD, "role": "agent"}


@pytest_asyncio.fixture
async def boss(client, seed, sessionmaker):
    """owner@a devient administrateur de la plateforme (toujours simple agent de B)."""
    async with sessionmaker() as s:
        (await s.get(User, seed["owner"])).is_superadmin = True
        await s.commit()
    return await login(client, "owner@galerie-a.fr")


@pytest_asyncio.fixture
async def shops(seed, sessionmaker):
    async with sessionmaker() as s:
        rows = [Shop(tenant_id=seed[k], name=f"Boutique {n}", platform=Platform.prestashop, base_url="https://x.test",
                     api_key_encrypted="x", api_key_hint="x") for k, n in (("a", "A1"), ("a", "A2"), ("b", "B1"))]
        s.add_all(rows)
        await s.commit()
        return {r.name[-2:]: str(r.id) for r in rows}


async def test_platform_admin_has_no_maximum(client, seed, boss, sessionmaker):
    await _plan(sessionmaker, seed["a"], PlanCode.trial)
    for _ in range(12):  # même nom accepté, aucun plafond
        r = await client.post("/tenant/organisations", json={"name": " Galerie Neuve "}, headers=boss)
        assert r.status_code == 201, r.text
    async with sessionmaker() as s:
        tenant = await s.get(Tenant, uuid.UUID(r.json()["id"]))
        assert (tenant.name, tenant.slug) == ("Galerie Neuve", "galerie-neuve-12")
        assert await credits.is_unlimited(s, tenant.id)
    me = (await client.get("/auth/me", headers=boss)).json()
    assert len(me["memberships"]) == 14
    assert (await client.post("/auth/switch-tenant", json={"tenant_id": r.json()["id"]}, headers=boss)).status_code == 200
    assert (await client.post("/tenant/organisations", json={"name": "   "}, headers=boss)).status_code == 400


async def test_user_sees_only_chosen_organisations(client, seed, boss, shops, sessionmaker):
    choices = (await client.get("/members/organisations", headers=boss)).json()
    assert [(c["name"], len(c["shops"])) for c in choices["items"]] == [("Galerie A", 2), ("Boutique B", 1)]
    found = (await client.get("/members/organisations?q=BOUTIQUE", headers=boss)).json()
    assert (found["total"], found["items"][0]["name"]) == (1, "Boutique B")
    assert (await client.get("/members/organisations?q=%25", headers=boss)).json()["total"] == 0

    r = await client.post("/members", headers=boss, json=NEW | {
        "tenant_ids": [str(seed["a"]), str(seed["b"])], "all_shops": False, "shop_ids": [shops["A2"], shops["B1"]]})
    assert r.status_code == 201 and r.json()["existing"] is False
    assert r.json()["shop_ids"] == [shops["A2"]]
    his = await login(client, NEW["email"])
    assert {m["tenant"]["name"] for m in (await client.get("/auth/me", headers=his)).json()["memberships"]} == {
        "Galerie A", "Boutique B"}
    for tenant, shop in (("a", "A2"), ("b", "B1")):
        token = (await client.post("/auth/switch-tenant", json={"tenant_id": str(seed[tenant])}, headers=his)).json()
        seen = await client.get("/shops", headers={"Authorization": f"Bearer {token['access_token']}"})
        assert [x["id"] for x in seen.json()] == [shops[shop]]

    # Rattachée à B seulement : A lui reste fermée.
    r = await client.post("/members", headers=boss, json=NEW | {"email": "b@exemple.fr", "tenant_ids": [str(seed["b"])]})
    assert r.status_code == 201
    his = await login(client, "b@exemple.fr")
    assert (await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["a"])}, headers=his)).status_code == 403


async def test_attach_existing_account(client, seed, boss):
    body = NEW | {"email": "agent@galerie-a.fr", "password": "Un-Autre-Mot-De-Passe"}
    r = await client.post("/members", json=body | {"tenant_ids": [str(seed["b"])]}, headers=boss)
    assert r.status_code == 201 and r.json()["existing"] is True
    await login(client, "agent@galerie-a.fr")  # son mot de passe n'a pas changé
    r = await client.post("/members", json=body | {"tenant_ids": [str(seed["a"]), str(seed["b"])]},
                          headers=boss | {"Accept-Language": "en"})
    assert (r.status_code, r.json()["detail"]) == (409, "This user is already a member of “Boutique B”")


async def test_ordinary_admin_stays_in_his_organisations(client, seed, shops, sessionmaker):
    owner = await login(client, "owner@galerie-a.fr")  # propriétaire de A, simple agent de B
    choices = (await client.get("/members/organisations", headers=owner)).json()
    assert [c["name"] for c in choices["items"]] == ["Galerie A"]
    both = {"tenant_ids": [str(seed["a"]), str(seed["b"])]}
    assert (await client.post("/members", json=NEW | both, headers=owner)).status_code == 403
    # Une boutique d'une organisation non choisie est refusée, et rien n'est créé.
    r = await client.post("/members", json=NEW | {"all_shops": False, "shop_ids": [shops["B1"]]}, headers=owner)
    assert r.status_code == 400
    assert (await client.post("/auth/login", json={"email": NEW["email"], "password": PASSWORD})).status_code == 401
    # Administrateur de B : il peut y ajouter un agent, jamais un administrateur.
    async with sessionmaker() as s:
        m = await s.scalar(select(Membership).where(Membership.user_id == seed["owner"],
                                                    Membership.tenant_id == seed["b"]))
        m.role = Role.admin
        await s.commit()
    assert (await client.post("/members", json=NEW | both | {"role": "admin"}, headers=owner)).status_code == 403
    assert (await client.post("/members", json=NEW | both, headers=owner)).status_code == 201


async def test_user_limit_names_the_organisation(client, seed, boss, sessionmaker):
    await _plan(sessionmaker, seed["b"], PlanCode.starter)
    codes = []
    for n in range(4):
        r = await client.post("/members", headers=boss, json=NEW | {
            "email": f"u{n}@exemple.fr", "tenant_ids": [str(seed["a"]), str(seed["b"])]})
        codes.append(r.status_code)
    assert codes[0] == 201 and codes[-1] == 402
    assert r.json()["detail"].startswith("Organisation « Boutique B » : Votre formule Starter permet")
    members = (await client.get("/members", headers=boss)).json()
    assert len(members) == 2 + codes.count(201)  # le refus n'a rien ajouté dans A non plus


async def _plan(sessionmaker, tenant_id, code: PlanCode) -> None:
    async with sessionmaker() as s:
        sub = await credits.get_subscription(s, tenant_id)
        sub.plan, sub.status, sub.provider = code, SubscriptionStatus.active, "manual"
        await s.commit()


async def _switch(client, headers, tenant_id) -> dict:
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(tenant_id)}, headers=headers)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_organisations_follow_the_plan(client, seed, sessionmaker):
    owner = await login(client, "owner@galerie-a.fr")
    # Essai : aucune.
    await _plan(sessionmaker, seed["a"], PlanCode.trial)
    r = await client.post("/tenant/organisations", json={"name": "Deux"}, headers=owner)
    assert r.status_code == 402 and "à partir de la formule Starter" in r.json()["detail"]
    r = await client.post("/tenant/organisations", json={"name": "Deux"}, headers=owner | {"Accept-Language": "en"})
    assert r.json()["detail"].startswith("You can create more organizations from the Starter plan")
    # Starter : autant que d'utilisateurs, soit 3.
    await _plan(sessionmaker, seed["a"], PlanCode.starter)
    codes = [(await client.post("/tenant/organisations", json={"name": f"Org {n}"}, headers=owner)).status_code
             for n in range(4)]
    assert codes == [201, 201, 201, 402]
    billing = (await client.get("/billing", headers=owner)).json()
    assert (billing["max_organisations"], billing["organisations_used"], billing["users_used"]) == (3, 3, 2)
    assert {p["code"]: p["max_organisations"] for p in billing["plans"]} == {
        "trial": 0, "starter": 3, "pro": 10, "business": None}
    # Pro : 10. Réservé au propriétaire.
    await _plan(sessionmaker, seed["a"], PlanCode.pro)
    assert (await client.post("/tenant/organisations", json={"name": "Org 4"}, headers=owner)).status_code == 201
    agent = await login(client, "agent@galerie-a.fr")
    assert (await client.post("/tenant/organisations", json={"name": "Non"}, headers=agent)).status_code == 403


async def test_shared_subscription_and_credits(client, seed, sessionmaker, shops):
    await _plan(sessionmaker, seed["a"], PlanCode.starter)
    owner = await login(client, "owner@galerie-a.fr")
    child = (await client.post("/tenant/organisations", json={"name": "Filiale"}, headers=owner)).json()["id"]
    child_id = uuid.UUID(child)
    async with sessionmaker() as s:
        before = await credits.balance(s, seed["a"])
        await credits.grant(s, seed["a"], 20, CreditSource.manual)
        s.add(Shop(tenant_id=child_id, name="Boutique F1", platform=Platform.prestashop, base_url="https://x.test",
                   api_key_encrypted="x", api_key_hint="x"))  # la troisième : 2 dans A, 1 ici
        batch = ImportBatch(tenant_id=child_id, filename="x.pdf", file_sha256="0" * 64, file_size=1, page_count=1,
                            created_by=seed["owner"])
        page = ImportPage(page_number=1)
        batch.pages.append(page)
        s.add(batch)
        await s.flush()
        assert await credits.debit_page(s, batch, page)
        assert await credits.balance(s, child_id) == await credits.balance(s, seed["a"]) == before + 19
        await credits.refund_page(s, batch, page, "Rendu")
        assert await credits.balance(s, seed["a"]) == before + 20
        assert await credits.debit_page(s, batch, page)
        await s.commit()
    there = await _switch(client, owner, child)
    seen = (await client.get("/billing", headers=there)).json()
    assert (seen["managed_by"], seen["can_manage"], seen["buckets"]) == ("Galerie A", False, [])
    assert (seen["plan"]["code"], seen["balance"], seen["used_this_month"]) == ("starter", before + 19, 1)
    # Rien ne s'achète ni ne se crée depuis l'organisation rattachée.
    assert (await client.post("/tenant/organisations", json={"name": "Encore"}, headers=there)).status_code == 403
    assert (await client.post("/billing/checkout", json={"kind": "pack", "quantity": 1}, headers=there)).status_code == 403
    # Le journal nomme l'organisation, pas le bon.
    moves = (await client.get("/billing/movements", headers=owner)).json()
    debit = next(m for m in moves if m["kind"] == "debit")
    assert (debit["note"], debit["import_id"], debit["import_filename"]) == ("Filiale", None, None)
    # Boutiques et utilisateurs se comptent sur tout l'abonnement ; la même personne, une seule fois.
    r = await client.post("/shops", headers=there, json={"name": "Trop", "platform": "prestashop",
                                                          "base_url": "https://x.test", "api_key": "k" * 32})
    assert r.status_code == 402
    both = {"tenant_ids": [str(seed["a"]), child]}
    assert (await client.post("/members", json=NEW | both, headers=owner)).status_code == 201
    r = await client.post("/members", json=NEW | {"email": "agent@galerie-a.fr", "tenant_ids": [child]}, headers=owner)
    assert r.status_code == 201, r.text
    r = await client.post("/members", json=NEW | {"email": "quatre@exemple.fr", "tenant_ids": [child]}, headers=owner)
    assert r.status_code == 402


async def test_platform_view_of_attached_organisation(client, seed, sessionmaker):
    await _plan(sessionmaker, seed["b"], PlanCode.starter)
    async with sessionmaker() as s:
        child = Tenant(name="Filiale B", slug="filiale-b", parent_id=seed["b"])
        s.add(child)
        (await s.get(User, seed["owner"])).is_superadmin = True
        await s.commit()
    boss = await login(client, "owner@galerie-a.fr")
    rows = {t["name"]: t for t in (await client.get("/admin/tenants", headers=boss)).json()["items"]}
    assert (rows["Filiale B"]["parent_name"], rows["Filiale B"]["plan"]) == ("Boutique B", "starter")
    assert rows["Boutique B"]["parent_name"] is None
    r = await client.patch(f"/admin/tenants/{child.id}", json={"plan": "pro"}, headers=boss)
    assert r.status_code == 400
    # Bloquer celle qui porte l'abonnement bloque aussi celles qui l'utilisent.
    assert (await client.patch(f"/admin/tenants/{seed['b']}", json={"is_active": False}, headers=boss)).status_code == 200
    async with sessionmaker() as s:
        assert (await s.get(Tenant, child.id)).is_active is False


async def test_deletion_keeps_a_used_subscription(client, seed, sessionmaker):
    """On ne supprime pas l'organisation qui paie pour une autre, encore utilisée."""
    async with sessionmaker() as s:
        await s.delete(await s.scalar(select(Membership).where(Membership.user_id == seed["agent"])))
        child = Tenant(name="Filiale", slug="filiale", parent_id=seed["a"])
        s.add(child)
        await s.flush()
        s.add_all([Membership(tenant_id=child.id, user_id=seed[k], role=Role.owner) for k in ("owner", "agent")])
        await s.commit()
    owner = await login(client, "owner@galerie-a.fr")
    blockers = (await client.get("/auth/account-deletion", headers=owner)).json()["blockers"]
    assert len(blockers) == 1 and "porte l'abonnement de « Filiale »" in blockers[0]
