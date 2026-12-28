"""Étape F : changement du statut des commandes validées dans la boutique."""

from tests.conftest import login
from tests.fakes import PAGE_MARKETPLACE_ONLY, FakeExtractor, ident, line, make_pdf, page
from tests.test_decisions import _configured_shop
from tests.test_imports import _upload, shop_server, use_extractor  # noqa: F401

FIELD = {"lookup_mode": "field", "lookup_field": "note", "lookup_match": "contains"}
PARTIAL_1000001 = page(
    [ident("1000001", "Order ID", kind="shop_order_id")],
    [line(1, "1-22409-45 359", "4064202298319", "R", "R"), line(2, "1-22409-45-001", "4064199613737", "G", "G")],
    total=159.90,
)


async def _approved_import(client, h, pages=None) -> str:
    pages = pages or [PAGE_MARKETPLACE_ONLY]
    use_extractor(FakeExtractor(pages))
    shop_id = await _configured_shop(client, h, **FIELD)
    imp = (await _upload(client, h, make_pdf(len(pages)), shop_id)).json()["id"]
    r = await client.post(f"/imports/{imp}/orders/approve-ready", headers=h)
    assert all(o["state"] == "approved" for o in r.json()["orders"]), r.json()
    return imp


def _order(fake, order_id):
    return next(o for o in fake.orders if str(o["id"]) == order_id)


async def test_dry_run_then_apply(client, seed, shop_server):
    h = await login(client, "agent@galerie-a.fr")
    owner = await login(client, "owner@galerie-a.fr")
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY, PARTIAL_1000001]))
    shop_id = await _configured_shop(client, owner, **FIELD)
    imp = (await _upload(client, h, make_pdf(2), shop_id)).json()["id"]
    await client.post(f"/imports/{imp}/orders/approve-ready", headers=h)

    # Essai à blanc (par défaut) : rien n'est écrit dans la boutique.
    r = await client.post(f"/imports/{imp}/apply", json={}, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["dry_run"] is True and shop_server.histories == []
    assert [(x["order_id"], x["action"], x["to_status_name"]) for x in out["results"]] == [
        ("1000002", "would_change", "Remboursé"),
        ("1000001", "would_change", "Remboursement partiel"),
    ]
    assert out["results"][0]["from_status_name"] == "Paiement accepté"
    assert all(o["state"] == "approved" for o in out["detail"]["orders"])

    r = await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)
    out = r.json()
    assert [x["action"] for x in out["results"]] == ["changed", "changed"]
    assert shop_server.histories == [
        {"order": "1000002", "state": "7", "email": False, "content_type": "application/xml"},
        {"order": "1000001", "state": "21", "email": False, "content_type": "application/xml"},
    ]
    assert _order(shop_server, "1000002")["current_state"] == "7"
    orders = out["detail"]["orders"]
    assert [o["state"] for o in orders] == ["applied", "applied"]
    assert orders[0]["apply_result"] == "applied" and orders[0]["applied_by_name"] == "Agent A"
    assert (orders[0]["current_status_name"], orders[0]["target_status_name"]) == ("Paiement accepté", "Remboursé")
    assert out["detail"]["decisions_applied"] == 2

    # Une commande appliquée est figée : ni correction, ni revue, ni nouvel envoi.
    assert (await client.patch(f"/imports/{imp}/pages/1/lines/1", json={"mark": "G"}, headers=h)).status_code == 409
    r = await client.post(f"/imports/{imp}/orders/1/review", json={"action": "reset"}, headers=h)
    assert r.status_code == 409
    r = await client.post(f"/imports/{imp}/decide", headers=h)
    assert [o["state"] for o in r.json()["orders"]] == ["applied", "applied"]
    r = await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)
    assert r.status_code == 400 and len(shop_server.histories) == 2


async def test_already_at_target_status(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    imp = await _approved_import(client, h)
    _order(shop_server, "1000002")["current_state"] = "7"  # quelqu'un l'a déjà fait dans la boutique
    out = (await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)).json()
    assert out["results"][0]["action"] == "already"
    assert shop_server.histories == []
    assert out["detail"]["orders"][0]["state"] == "applied"


async def test_status_changed_since_decision_needs_new_review(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    imp = await _approved_import(client, h)
    _order(shop_server, "1000002")["current_state"] = "6"  # annulée entre-temps
    out = (await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)).json()
    assert out["results"][0]["action"] == "state_changed"
    assert "Annulé" in out["results"][0]["message"]
    assert shop_server.histories == []
    [order] = out["detail"]["orders"]
    assert order["state"] == "ready" and order["review"] is None
    assert "Statut modifié" in order["reasons"][0]
    assert order["current_status_name"] == "Annulé"


async def test_failure_is_kept_and_can_be_retried(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    imp = await _approved_import(client, h)
    shop_server.fail_writes = True
    out = (await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)).json()
    assert out["results"][0]["action"] == "failed" and "500" in out["results"][0]["message"]
    [order] = out["detail"]["orders"]
    assert order["state"] == "approved" and order["apply_result"] == "failed"
    assert "Échec" in order["reasons"][0]

    shop_server.fail_writes = False
    out = (await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)).json()
    assert out["results"][0]["action"] == "changed"
    assert out["detail"]["orders"][0]["apply_result"] == "applied"
    assert not any("Échec" in r for r in out["detail"]["orders"][0]["reasons"])


async def test_customer_email_is_opt_in(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    imp = await _approved_import(client, h)
    shop_id = (await client.get(f"/imports/{imp}", headers=h)).json()["shop_id"]
    r = await client.patch(f"/shops/{shop_id}", json={"notify_customer": True}, headers=h)
    assert r.json()["notify_customer"] is True
    out = (await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)).json()
    assert out["notify_customer"] is True and shop_server.histories[0]["email"] is True


async def test_nothing_to_apply(client, seed, shop_server):
    h = await login(client, "owner@galerie-a.fr")
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    shop_id = await _configured_shop(client, h, **FIELD)
    imp = (await _upload(client, h, make_pdf(1), shop_id)).json()["id"]
    r = await client.post(f"/imports/{imp}/apply", json={"dry_run": True}, headers=h)
    assert r.status_code == 400 and "validée" in r.json()["detail"]
