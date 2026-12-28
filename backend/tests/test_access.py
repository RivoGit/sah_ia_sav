"""Chaque utilisateur ne voit que ses données : son organisation, et ses boutiques si l'accès est restreint."""

from sqlalchemy import update

from app.models import User
from tests.conftest import PASSWORD, login
from tests.fakes import PAGE_MARKETPLACE_ONLY, FakeExtractor, make_pdf
from tests.test_imports import _shop, _upload, shop_server, use_extractor  # noqa: F401


async def test_restricted_agent_sees_only_assigned_shops(client, seed, shop_server):
    owner = await login(client, "owner@galerie-a.fr")
    shop_1 = await _shop(client, owner)
    r = await client.post("/shops", json={"name": "Boutique 2", "base_url": "https://b2.exemple.fr",
                                          "api_key": "CLE-TEST-ABCDEFGH12345678"}, headers=owner)
    shop_2 = r.json()["id"]
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    imp_1 = (await _upload(client, owner, make_pdf(1), shop_1)).json()["id"]
    imp_2 = (await _upload(client, owner, make_pdf(1), shop_2, force=True)).json()["id"]

    r = await client.post("/members", json={"email": "limite@galerie-a.fr", "password": PASSWORD,
                                            "all_shops": False, "shop_ids": [shop_1]}, headers=owner)
    assert r.status_code == 201, r.text
    member = r.json()
    assert (member["all_shops"], member["shop_ids"]) == (False, [shop_1])
    h = await login(client, "limite@galerie-a.fr")

    assert [s["id"] for s in (await client.get("/shops", headers=h)).json()] == [shop_1]
    assert (await client.get(f"/shops/{shop_2}", headers=h)).status_code == 404
    assert [i["id"] for i in (await client.get("/imports", headers=h)).json()] == [imp_1]
    assert (await client.get(f"/imports/{imp_2}", headers=h)).status_code == 404
    assert (await client.get(f"/imports/{imp_2}/pages/1/image", headers=h)).status_code == 404
    assert (await client.post(f"/imports/{imp_2}/orders/approve-ready", headers=h)).status_code == 404
    r = await _upload(client, h, make_pdf(1), shop_2, force=True)
    assert r.status_code == 404
    r = await _upload(client, h, make_pdf(1), None, force=True)
    assert r.status_code == 400

    # L'administrateur élargit l'accès.
    r = await client.patch(f"/members/{member['user_id']}", json={"all_shops": True}, headers=owner)
    assert r.json()["all_shops"] is True
    assert len((await client.get("/imports", headers=h)).json()) == 2

    # Une boutique d'une autre organisation n'est pas acceptée dans la liste.
    r = await client.patch(f"/members/{member['user_id']}",
                           json={"shop_ids": ["00000000-0000-0000-0000-000000000000"]}, headers=owner)
    assert r.status_code == 400


async def test_admin_restriction_has_no_effect(client, seed, shop_server, sessionmaker):  # noqa: F811
    owner = await login(client, "owner@galerie-a.fr")
    shop_1 = await _shop(client, owner)
    await _make_superadmin(sessionmaker, "owner@galerie-a.fr")
    r = await client.post("/members", json={"email": "adm@galerie-a.fr", "password": PASSWORD, "role": "admin",
                                            "all_shops": False, "shop_ids": []}, headers=owner)
    assert r.status_code == 201
    h = await login(client, "adm@galerie-a.fr")
    assert [s["id"] for s in (await client.get("/shops", headers=h)).json()] == [shop_1]


async def test_other_organisation_data_is_invisible(client, seed, shop_server):
    owner = await login(client, "owner@galerie-a.fr")
    shop_a = await _shop(client, owner)
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    imp_a = (await _upload(client, owner, make_pdf(1), shop_a)).json()["id"]

    # Même personne, autre organisation (B) : rien de A n'est accessible.
    me = (await client.get("/auth/me", headers=owner)).json()
    b = next(m["tenant"]["id"] for m in me["memberships"] if m["tenant"]["slug"] == "boutique-b")
    token = (await client.post("/auth/switch-tenant", json={"tenant_id": b}, headers=owner)).json()["access_token"]
    hb = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/imports", headers=hb)).json() == []
    assert (await client.get("/shops", headers=hb)).json() == []
    for url in (f"/imports/{imp_a}", f"/imports/{imp_a}/pages/1", f"/shops/{shop_a}"):
        assert (await client.get(url, headers=hb)).status_code == 404, url
    assert (await client.post(f"/imports/{imp_a}/apply", json={}, headers=hb)).status_code == 404
    moves = (await client.get("/billing", headers=hb)).json()
    assert moves["balance"] == 1000  # les pages lues par A ne sont pas débitées à B


async def _make_superadmin(sessionmaker, email: str) -> None:
    async with sessionmaker() as s:
        await s.execute(update(User).where(User.email == email).values(is_superadmin=True))
        await s.commit()


async def test_only_platform_admin_grants_admin_role(client, seed, sessionmaker):
    owner = await login(client, "owner@galerie-a.fr")
    # Le propriétaire de l'organisation ne peut ni créer ni promouvoir un administrateur…
    for role in ("admin", "owner"):
        r = await client.post("/members", json={"email": f"{role}@galerie-a.fr", "password": PASSWORD,
                                                "role": role}, headers=owner)
        assert r.status_code == 403 and "plateforme" in r.json()["detail"]
    r = await client.patch(f"/members/{seed['agent']}", json={"role": "admin"}, headers=owner)
    assert r.status_code == 403 and "plateforme" in r.json()["detail"]
    # … mais gère toujours les agents et les lectures seules.
    r = await client.patch(f"/members/{seed['agent']}", json={"role": "viewer"}, headers=owner)
    assert r.status_code == 200 and r.json()["role"] == "viewer"

    # La console de la plateforme est réservée à son administrateur.
    url = f"/admin/tenants/{seed['a']}/members"
    assert (await client.get(url, headers=owner)).status_code == 403
    await _make_superadmin(sessionmaker, "owner@galerie-a.fr")
    members = (await client.get(url, headers=owner)).json()
    assert {m["email"] for m in members} == {"owner@galerie-a.fr", "agent@galerie-a.fr"}
    r = await client.patch(f"{url}/{seed['agent']}", json={"role": "admin"}, headers=owner)
    assert r.status_code == 200 and r.json()["role"] == "admin"

    # Un administrateur promu ne peut pas, à son tour, nommer un autre administrateur.
    admin = await login(client, "agent@galerie-a.fr")
    r = await client.post("/members", json={"email": "x@galerie-a.fr", "password": PASSWORD, "role": "admin"},
                          headers=admin)
    assert r.status_code == 403
    r = await client.post("/members", json={"email": "x@galerie-a.fr", "password": PASSWORD, "role": "agent"},
                          headers=admin)
    assert r.status_code == 201

    # Le dernier propriétaire reste protégé.
    r = await client.patch(f"{url}/{seed['owner']}", json={"role": "agent"}, headers=owner)
    assert r.status_code == 400
