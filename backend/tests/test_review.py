"""Étape E : revue (corrections, rattachement manuel, validation)."""

from sqlalchemy import select

from app.models import AuditLog
from tests.conftest import login
from tests.fakes import PAGE_CONTINUATION, PAGE_DE, PAGE_MARKETPLACE_ONLY, FakeExtractor, ident, line, make_pdf, page
from tests.test_decisions import _configured_shop
from tests.test_imports import _upload, shop_server, use_extractor  # noqa: F401

FIELD = {"lookup_mode": "field", "lookup_field": "note", "lookup_match": "contains"}


async def _import(client, h, pages, **lookup) -> tuple[str, dict]:
    use_extractor(FakeExtractor(pages))
    shop_id = await _configured_shop(client, h, **lookup)
    imp = (await _upload(client, h, make_pdf(len(pages)), shop_id)).json()
    return imp["id"], (await client.get(f"/imports/{imp['id']}", headers=h)).json()


async def test_correction_settles_the_doubt_then_approval(client, seed, shop_server, sessionmaker):
    h = await login(client, "agent@galerie-a.fr")
    owner = await login(client, "owner@galerie-a.fr")
    use_extractor(FakeExtractor([PAGE_DE, PAGE_CONTINUATION]))
    shop_id = await _configured_shop(client, owner)
    imp = (await _upload(client, h, make_pdf(2), shop_id)).json()["id"]
    url = f"/imports/{imp}"
    [order] = (await client.get(url, headers=h)).json()["orders"]
    assert order["outcome"] == "undetermined"

    # Valider une décision incertaine sans trancher est refusé.
    r = await client.post(f"{url}/orders/1/review", json={"action": "approve"}, headers=h)
    assert r.status_code == 409 and "incertaine" in r.json()["detail"]

    # L'agent confirme que la 2e ligne est bien un G : la décision devient « partiel ».
    r = await client.patch(f"{url}/pages/1/lines/2", json={"mark": "G"}, headers=h)
    assert r.status_code == 200, r.text
    [order] = r.json()["orders"]
    assert (order["outcome"], order["state"]) == ("partial", "ready")
    assert order["lines"][1]["corrected"] is True and order["lines"][1]["read_mark"] == "G"
    assert order["target_status_id"] == 21

    r = await client.post(f"{url}/orders/1/review", json={"action": "approve", "note": "vu sur le bon"}, headers=h)
    [order] = r.json()["orders"]
    assert order["state"] == "approved" and order["reviewed_by_name"] == "Agent A"
    assert r.json()["decisions_approved"] == 1

    # Une correction qui change la décision annule la validation.
    r = await client.patch(f"{url}/pages/1/lines/2", json={"mark": "R"}, headers=h)
    [order] = r.json()["orders"]
    assert (order["outcome"], order["state"]) == ("total", "ready")
    assert "Validation annulée" in order["reasons"][0]

    # Annuler la correction rend la lecture de l'IA.
    r = await client.patch(f"{url}/pages/1/lines/2", json={"mark": None}, headers=h)
    assert r.json()["orders"][0]["outcome"] == "undetermined"
    page1 = (await client.get(f"{url}/pages/1", headers=h)).json()
    assert page1["line_items"][1]["corrected_mark"] is None

    async with sessionmaker() as s:
        actions = [a.action for a in await s.scalars(select(AuditLog).order_by(AuditLog.created_at))]
    assert actions.count("import.line_corrected") == 3 and "import.order_approve" in actions


async def test_forced_outcome_when_the_note_is_not_enough(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    imp, data = await _import(client, h, [PAGE_DE, PAGE_CONTINUATION])
    r = await client.post(f"/imports/{imp}/orders/1/review", json={"action": "approve", "outcome": "total"}, headers=h)
    assert r.status_code == 200, r.text
    [order] = r.json()["orders"]
    assert (order["state"], order["outcome"], order["forced_outcome"]) == ("approved", "total", "total")
    assert order["target_status_id"] == 7
    assert "imposée" in order["reasons"][-1]

    # La décision imposée tient même si les décisions sont recalculées.
    r = await client.post(f"/imports/{imp}/decide", headers=h)
    assert r.json()["orders"][0]["state"] == "approved"

    r = await client.post(f"/imports/{imp}/orders/1/review", json={"action": "reset"}, headers=h)
    assert r.json()["orders"][0]["state"] == "to_review"


async def test_manual_order_assignment(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    unknown = page([ident("9999999", "Order ID", kind="shop_order_id")],
                   [line(1, "A2021-M", "3662915515740", "R", "R")])
    imp, data = await _import(client, h, [unknown], **FIELD)
    [order] = data["orders"]
    assert order["match_status"] == "not_found" and order["state"] == "to_review"

    r = await client.post(f"/imports/{imp}/orders/1/review", json={"action": "approve", "outcome": "total"}, headers=h)
    assert r.status_code == 409 and "introuvable" in r.json()["detail"]

    r = await client.post(f"/imports/{imp}/pages/1/order", json={"value": "NEXISTEPAS"}, headers=h)
    assert r.status_code == 404
    # Ce numéro marketplace mène à deux commandes : il faut préciser.
    r = await client.post(f"/imports/{imp}/pages/1/order", json={"value": "10100000000001"}, headers=h)
    assert r.status_code == 409 and "#1000001" in r.json()["detail"]

    r = await client.post(f"/imports/{imp}/pages/1/order", json={"value": "ASDFGHJKL"}, headers=h)
    assert r.status_code == 200, r.text
    [order] = r.json()["orders"]
    assert order["matched_order_id"] == "1000002" and order["match_status"] == "confirmed"
    assert (order["outcome"], order["state"]) == ("total", "ready")
    p = (await client.get(f"/imports/{imp}/pages/1", headers=h)).json()
    assert p["match_details"]["manual"] is True and "à la main" in p["match_details"]["message"]
    assert "EAN" in " ".join(p["match_details"]["evidence"])


async def test_bulk_approval_ignore_and_duplicates(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    kept_partly = page([ident("1000001", "Order ID", kind="shop_order_id")],
                       [line(1, "1-22409-45 359", "4064202298319", "R", "R"),
                        line(2, "1-22409-45-001", "4064199613737", "G", "G")], total=159.90)
    imp, data = await _import(client, h, [PAGE_MARKETPLACE_ONLY, kept_partly], **FIELD)
    assert [o["state"] for o in data["orders"]] == ["ready", "ready"]

    r = await client.post(f"/imports/{imp}/orders/approve-ready", headers=h)
    assert [o["state"] for o in r.json()["orders"]] == ["approved", "approved"]

    r = await client.post(f"/imports/{imp}/orders/2/review", json={"action": "ignore"}, headers=h)
    assert [o["state"] for o in r.json()["orders"]] == ["approved", "ignored"]

    # Nouveau bon pour les mêmes commandes : celle validée est un doublon, celle écartée ne l'est pas.
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY, kept_partly]))
    shop_id = data["shop_id"]
    again = (await _upload(client, h, make_pdf(2), shop_id, force=True)).json()
    dup, free = (await client.get(f"/imports/{again['id']}", headers=h)).json()["orders"]
    assert dup["state"] == "to_review" and "déjà présente" in dup["blockers"][0]
    assert free["state"] == "ready"


async def test_correction_checks(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    imp, _ = await _import(client, h, [PAGE_DE])
    url = f"/imports/{imp}/pages/1/lines/1"
    assert (await client.patch(url, json={"mark": "R", "returned": "3/2"}, headers=h)).status_code == 422
    assert (await client.patch(url, json={"mark": "G", "returned": "1/2"}, headers=h)).status_code == 400
    assert (await client.patch(f"/imports/{imp}/pages/1/lines/9", json={"mark": "R"}, headers=h)).status_code == 404
    r = await client.patch(url, json={"mark": "R", "returned": " 1 / 2 "}, headers=h)
    assert r.json()["orders"][0]["lines"][0]["returned"] == "1/2"
