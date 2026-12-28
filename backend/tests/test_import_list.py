"""Liste filtrée des imports et historique des actions."""

from datetime import UTC, datetime, timedelta

from uuid import UUID

from sqlalchemy import update

from app.models import ImportBatch, Membership, Role
from tests.conftest import PASSWORD, login
from tests.fakes import PAGE_DE, PAGE_MARKETPLACE_ONLY, FakeExtractor, make_pdf
from tests.test_imports import _shop, _upload, shop_server, use_extractor  # noqa: F401


async def _two_imports(client, h) -> tuple[str, str, str]:
    """Un bon à un article gardé et un remboursé, puis un bon sans marque (total)."""
    shop_id = await _shop(client, h)
    await client.post(f"/shops/{shop_id}/sync-states", headers=h)
    r = await client.patch(f"/shops/{shop_id}", json={"status_total_id": 7, "status_partial_id": 21}, headers=h)
    assert r.status_code == 200, r.text
    use_extractor(FakeExtractor([PAGE_DE]))
    first = (await _upload(client, h, make_pdf(1), shop_id, name="bon-a_1.pdf")).json()["id"]
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    second = (await _upload(client, h, make_pdf(1), shop_id, force=True, name="retour-b.pdf")).json()["id"]
    return shop_id, first, second


async def _search(client, h, **params) -> dict:
    r = await client.get("/imports/search", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _history(client, h, **params) -> dict:
    r = await client.get("/imports/history", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def test_search_filters_sort_and_pages(client, seed, shop_server, sessionmaker):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    assert (await _search(client, h))["any_import"] is False
    shop_id, first, second = await _two_imports(client, h)
    async with sessionmaker() as s:  # SQLite date à la seconde : on sépare les deux dépôts
        await s.execute(update(ImportBatch).where(ImportBatch.id == UUID(first))
                        .values(created_at=datetime.now(UTC) - timedelta(hours=1)))
        await s.commit()

    out = await _search(client, h)
    assert [i["id"] for i in out["items"]] == [second, first] and out["total"] == 2
    assert out["counts"]["all"] == 2 and out["counts"]["running"] == 0
    assert [p["name"] for p in out["people"]] == ["Owner A"]
    ids = lambda o: {i["id"] for i in o["items"]}  # noqa: E731

    assert ids(await _search(client, h, q="BON-A")) == {first}
    assert ids(await _search(client, h, q="a_1")) == {first}
    assert ids(await _search(client, h, q="a%1")) == set()  # « % » n'est pas un joker
    assert ids(await _search(client, h, q="1000001")) == {first}
    assert ids(await _search(client, h, q="#1000002")) == {second}
    assert ids(await _search(client, h, q="asdf")) == {second}  # début de la référence
    assert ids(await _search(client, h, q="10100000000001")) == {first}  # numéro Zalando lu sur le bon
    assert ids(await _search(client, h, shop_id=shop_id)) == {first, second}
    assert ids(await _search(client, h, user_id=str(seed["agent"]))) == set()
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert ids(await _search(client, h, since=tomorrow)) == set()
    assert ids(await _search(client, h, until=tomorrow)) == {first, second}

    assert [i["id"] for i in (await _search(client, h, sort="oldest"))["items"]] == [first, second]
    assert [i["id"] for i in (await _search(client, h, sort="name"))["items"]] == [first, second]
    page_2 = await _search(client, h, page=2, page_size=1)
    assert [i["id"] for i in page_2["items"]] == [first] and page_2["total"] == 2
    assert (await _search(client, h, page=9, page_size=1))["page"] == 2  # dernière page existante
    assert (await client.get("/imports/search", params={"state": "x"}, headers=h)).status_code == 422


async def test_situations_follow_the_work(client, seed, shop_server):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    _, _, second = await _two_imports(client, h)
    ready = await _search(client, h, state="to_validate")
    assert second in {i["id"] for i in ready["items"]}

    await client.post(f"/imports/{second}/orders/approve-ready", headers=h)
    assert [i["id"] for i in (await _search(client, h, state="to_apply"))["items"]] == [second]
    r = await client.post(f"/imports/{second}/apply", json={"dry_run": False}, headers=h)
    assert r.status_code == 200, r.text
    done = await _search(client, h, state="done")
    assert [i["id"] for i in done["items"]] == [second] and done["counts"]["to_apply"] == 0


async def test_history_keeps_status_changes_and_deleted_imports(client, seed, shop_server):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    _, first, second = await _two_imports(client, h)
    await client.post(f"/imports/{second}/orders/approve-ready", headers=h)
    await client.post(f"/imports/{second}/apply", json={"dry_run": True}, headers=h)
    await client.post(f"/imports/{second}/apply", json={"dry_run": False}, headers=h)
    await client.delete(f"/imports/{second}", headers=h)

    out = await _history(client, h)
    assert sorted(e["action"] for e in out["items"]) == [
        "import.applied", "import.created", "import.created", "import.deleted", "import.orders_approved",
    ]  # l'essai à blanc n'y est pas : il ne change rien
    assert out["counts"] == {"all": 5, "status": 1, "review": 1, "import": 3}

    # L'import n'existe plus, mais on sait encore quel fichier, quelle commande et quels statuts.
    applied = (await _history(client, h, kind="status"))["items"][0]
    assert applied["filename"] == "retour-b.pdf" and applied["import_exists"] is False
    assert applied["user_name"] == "Owner A" and applied["shop_name"]
    change = applied["changes"][0]
    assert (change["order_id"], change["reference"], change["result"]) == ("1000002", "ASDFGHJKL", "changed")
    assert change["from_status_name"] == "Paiement accepté" and change["to_status_id"] == 7

    assert (await _history(client, h, import_id=first))["total"] == 1
    assert {e["action"] for e in (await _history(client, h, q="1000002"))["items"]} == {"import.applied"}
    assert (await _history(client, h, q="ASDFGHJKL"))["total"] == 1
    assert (await _history(client, h, q="retour-b"))["total"] == 4


async def test_failed_status_change_is_explained(client, seed, shop_server):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    _, _, second = await _two_imports(client, h)
    await client.post(f"/imports/{second}/orders/approve-ready", headers=h)
    shop_server.fail_writes = True
    await client.post(f"/imports/{second}/apply", json={"dry_run": False}, headers=h)
    change = (await _history(client, h, kind="status"))["items"][0]["changes"][0]
    assert change["result"] == "failed" and "500" in change["message"]


async def test_list_and_history_respect_access(client, seed, shop_server):  # noqa: F811
    owner = await login(client, "owner@galerie-a.fr")
    shop_1, first, _ = await _two_imports(client, owner)
    r = await client.post("/shops", json={"name": "Boutique 2", "base_url": "https://b2.exemple.fr",
                                          "api_key": "CLE-TEST-ABCDEFGH12345678"}, headers=owner)
    shop_2 = r.json()["id"]
    r = await client.post("/members", json={"email": "limite@galerie-a.fr", "password": PASSWORD,
                                            "all_shops": False, "shop_ids": [shop_2]}, headers=owner)
    assert r.status_code == 201, r.text
    h = await login(client, "limite@galerie-a.fr")
    out = await _search(client, h)
    assert out["items"] == [] and out["counts"]["all"] == 0 and out["people"] == []
    assert (await _history(client, h))["items"] == []
    assert (await _history(client, h, import_id=first))["items"] == []
    assert (await _history(client, h, q="bon-a"))["items"] == []

    # Une autre organisation ne voit rien non plus.
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=owner)
    hb = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await _search(client, hb))["any_import"] is False
    assert (await _history(client, hb))["total"] == 0


async def test_admin_clears_history(client, seed, shop_server):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    shop_id, first, second = await _two_imports(client, h)
    await client.post(f"/imports/{second}/orders/approve-ready", headers=h)
    await client.post(f"/imports/{second}/apply", json={"dry_run": False}, headers=h)
    await client.delete(f"/imports/{second}", headers=h)

    # Un agent ne peut rien effacer ; une autre organisation n'atteint pas ces lignes.
    agent = await login(client, "agent@galerie-a.fr")
    assert (await client.delete("/imports/history", params={"expected": 5}, headers=agent)).status_code == 403
    event = (await _history(client, h, kind="status"))["items"][0]
    assert (await client.delete(f"/imports/history/{event['id']}", headers=agent)).status_code == 403

    # Le nombre annoncé doit être le bon, sinon rien n'est effacé.
    r = await client.delete("/imports/history", params={"expected": 99}, headers=h)
    assert r.status_code == 409 and (await _history(client, h))["total"] == 5
    assert (await client.delete("/imports/history", headers=h)).status_code == 422

    # Seulement les lignes filtrées : les autres gardent le nom et la boutique du bon supprimé.
    out = await _history(client, h, kind="import", q="retour-b")
    r = await client.delete("/imports/history", params={"kind": "import", "q": "retour-b",
                                                        "expected": out["clearable"]}, headers=h)
    assert r.json() == {"deleted": 2}
    left = await _history(client, h)
    assert sorted(e["action"] for e in left["items"]) == [
        "import.applied", "import.created", "import.history_cleared", "import.orders_approved"]
    applied = next(e for e in left["items"] if e["action"] == "import.applied")
    assert applied["filename"] == "retour-b.pdf" and applied["shop_name"]
    assert (await _history(client, h, shop_id=shop_id))["total"] == 3

    # Une ligne, puis tout. La trace de l'effacement reste et ne s'efface pas.
    assert (await client.delete(f"/imports/history/{applied['id']}", headers=h)).json() == {"deleted": 1}
    assert (await client.delete(f"/imports/history/{applied['id']}", headers=h)).status_code == 404
    out = await _history(client, h)
    r = await client.delete("/imports/history", params={"expected": out["clearable"]}, headers=h)
    assert r.status_code == 200
    out = await _history(client, h)
    assert {e["action"] for e in out["items"]} == {"import.history_cleared"} and out["clearable"] == 0
    assert out["items"][0]["user_name"] == "Owner A"
    r = await client.delete(f"/imports/history/{out['items'][0]['id']}", headers=h)
    assert r.status_code == 404
    # Les bons eux-mêmes ne bougent pas.
    assert [i["id"] for i in (await _search(client, h))["items"]] == [first]


async def test_clearing_stays_inside_the_organisation(client, seed, shop_server, sessionmaker):  # noqa: F811
    h = await login(client, "owner@galerie-a.fr")
    await _two_imports(client, h)
    event = (await _history(client, h))["items"][0]
    async with sessionmaker() as s:  # propriétaire de l'autre organisation : le rôle ne suffit pas
        await s.execute(update(Membership).where(Membership.tenant_id == seed["b"]).values(role=Role.owner))
        await s.commit()
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=h)
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.delete(f"/imports/history/{event['id']}", headers=other)).status_code == 404
    assert (await client.delete("/imports/history", params={"expected": 2}, headers=other)).status_code == 409
    assert (await _history(client, h))["total"] == 2
