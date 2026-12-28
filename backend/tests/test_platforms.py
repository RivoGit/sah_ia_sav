"""Boutiques WooCommerce et Shopify : connecteurs et parcours complet (lecture → statut)."""

import httpx
import pytest

from app.connectors import get_connector_factory
from app.connectors.base import ConnectorError, LookupConfig
from app.connectors.shopify import TAG_TOTAL, ShopifyConnector
from app.connectors.woocommerce import WooCommerceConnector, state_id
from app.core.crypto import decrypt_secret
from app.main import app
from app.models import LookupMatch, LookupMode, Platform
from tests.conftest import login
from tests.fakes import PAGE_MARKETPLACE_ONLY, FakeExtractor, make_pdf
from tests.fakes_platforms import SHOPIFY_TOKEN, WOO_KEY, WOO_SECRET, FakeShopify, FakeWoo
from tests.test_imports import _upload, use_extractor


def woo(fake=None, key=WOO_KEY):
    return WooCommerceConnector("https://woo.exemple.fr/wp-json/wc/v3/", key, WOO_SECRET,
                                transport=httpx.MockTransport(fake or FakeWoo()))


def shopify(fake=None, token=SHOPIFY_TOKEN):
    return ShopifyConnector("boutique.myshopify.com", token, transport=httpx.MockTransport(fake or FakeShopify()))


# ---------- WooCommerce ----------

async def test_woocommerce_connector():
    fake = FakeWoo()
    c = woo(fake)
    assert c.base_url == "https://woo.exemple.fr"
    report = await c.test_connection()
    assert report.ok and report.checks == {"orders": True, "order_states": True}
    states = await c.list_order_states()
    refunded = next(s for s in states if s.code == "refunded")
    assert refunded.name == "Remboursée" and refunded.external_id == state_id("wc-refunded")

    by_meta = await c.find_orders("10100000000002", LookupConfig(LookupMode.field, "_zalando_order"))
    assert [o.external_id for o in by_meta] == ["501"] and by_meta[0].matched_value == "10100000000002"
    assert await c.find_orders("1010000000000", LookupConfig(LookupMode.field, "_zalando_order")) == []
    partial = await c.find_orders("1010000000000", LookupConfig(LookupMode.field, "_zalando_order",
                                                                LookupMatch.contains))
    assert len(partial) == 2
    assert [o.external_id for o in await c.find_orders("#502", LookupConfig(LookupMode.reference))] == ["502"]
    assert await c.find_orders("999", LookupConfig(LookupMode.id)) == []

    detail = await c.get_order_detail("502")
    assert detail.rows[0].ean == "4064202298319" and detail.order.total_paid == "159.90"
    assert (await c.get_order_detail("501")).rows[0].ean == "3662915515740"  # EAN de la fiche produit

    assert await c.get_order_state("501") == state_id("processing")
    await c.set_order_state("501", refunded.external_id)
    assert fake.updates == [("501", {"status": "refunded"})]
    assert await c.get_order_state("501") == refunded.external_id
    with pytest.raises(ConnectorError, match="Statut inconnu"):
        await c.set_order_state("501", 12345)
    await c.aclose()

    bad = await woo(key="ck_mauvais").test_connection()
    assert not bad.ok and "invalide" in bad.message


# ---------- Shopify ----------

async def test_shopify_connector():
    fake = FakeShopify()
    c = shopify(fake)
    assert c.base_url == "https://boutique.myshopify.com"
    report = await c.test_connection()
    assert report.ok and "Boutique Shopify" in report.message

    states = await c.list_order_states()
    assert [s.code for s in states] == [None, TAG_TOTAL, "SAV-Remboursement-partiel"]
    assert [o.external_id for o in await c.find_orders("#1001", LookupConfig(LookupMode.reference))] == ["5550001"]
    found = await c.find_orders("10100000000002", LookupConfig(LookupMode.field, "zalando"))
    assert [o.reference for o in found] == ["#1001"]
    found = await c.find_orders("10100000000002", LookupConfig(LookupMode.field, "note", LookupMatch.contains))
    assert len(found) == 1
    assert (await c.find_orders("5550001", LookupConfig(LookupMode.id)))[0].reference == "#1001"

    detail = await c.get_order_detail("5550001")
    assert detail.rows[0].ean == "3662915515740" and detail.order.total_paid == "42.5"

    assert await c.get_order_state("5550001") == 1
    await c.set_order_state("5550001", 2)
    assert fake.orders[0]["tags"] == [TAG_TOTAL]
    await c.set_order_state("5550001", 3)
    assert fake.orders[0]["tags"] == ["SAV-Remboursement-partiel"]
    assert await c.get_order_state("5550001") == 3

    missing_scope = await shopify(FakeShopify(scopes=("read_orders",))).test_connection()
    assert not missing_scope.ok and "write_orders" in missing_scope.message
    assert not (await shopify(token="shpat_mauvais").test_connection()).ok


# ---------- Parcours complet par l'API ----------

@pytest.fixture
def platforms():
    fakes = {"woo": FakeWoo(), "shopify": FakeShopify()}

    def factory(shop):
        if shop.platform == Platform.woocommerce:
            return WooCommerceConnector(shop.base_url, decrypt_secret(shop.api_key_encrypted),
                                        decrypt_secret(shop.api_secret_encrypted),
                                        transport=httpx.MockTransport(fakes["woo"]))
        return ShopifyConnector(shop.base_url, decrypt_secret(shop.api_key_encrypted),
                                transport=httpx.MockTransport(fakes["shopify"]))

    app.dependency_overrides[get_connector_factory] = lambda: factory
    yield fakes
    app.dependency_overrides.pop(get_connector_factory, None)


async def _full_flow(client, h, shop_body: dict, lookup: dict, total_code: str, partial_code: str) -> str:
    r = await client.post("/shops", json=shop_body, headers=h)
    assert r.status_code == 201, r.text
    shop = r.json()
    assert shop["api_secret_set"] is (shop_body["platform"] == "woocommerce")
    assert (await client.post(f"/shops/{shop['id']}/test", headers=h)).json()["ok"] is True
    states = (await client.post(f"/shops/{shop['id']}/sync-states", headers=h)).json()["states"]
    ids = {s["code"]: s["external_id"] for s in states}
    r = await client.patch(f"/shops/{shop['id']}", json={
        **lookup, "status_total_id": ids[total_code], "status_partial_id": ids[partial_code]}, headers=h)
    assert r.status_code == 200, r.text

    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    imp = (await _upload(client, h, make_pdf(1), shop["id"], force=True)).json()["id"]
    [order] = (await client.get(f"/imports/{imp}", headers=h)).json()["orders"]
    assert (order["match_status"], order["outcome"], order["state"]) == ("confirmed", "total", "ready"), order
    await client.post(f"/imports/{imp}/orders/approve-ready", headers=h)
    out = (await client.post(f"/imports/{imp}/apply", json={"dry_run": False}, headers=h)).json()
    assert [x["action"] for x in out["results"]] == ["changed"], out["results"]
    return order["matched_order_id"]


async def test_woocommerce_shop_end_to_end(client, seed, platforms):
    h = await login(client, "owner@galerie-a.fr")
    r = await client.post("/shops", json={"name": "Woo", "platform": "woocommerce",
                                          "base_url": "https://woo.exemple.fr", "api_key": WOO_KEY}, headers=h)
    assert r.status_code == 422  # le secret client est obligatoire
    order_id = await _full_flow(
        client, h,
        {"name": "Woo", "platform": "woocommerce", "base_url": "https://woo.exemple.fr/wp-json",
         "api_key": WOO_KEY, "api_secret": WOO_SECRET},
        {"lookup_mode": "field", "lookup_field": "_zalando_order", "lookup_match": "exact"},
        "refunded", "rembourse-partiel",
    )
    assert order_id == "501"
    assert platforms["woo"].updates == [("501", {"status": "refunded"})]


async def test_shopify_shop_end_to_end(client, seed, platforms):
    h = await login(client, "owner@galerie-a.fr")
    order_id = await _full_flow(
        client, h,
        {"name": "Shopify", "platform": "shopify", "base_url": "boutique.myshopify.com/admin",
         "api_key": SHOPIFY_TOKEN},
        {"lookup_mode": "field", "lookup_field": "zalando", "lookup_match": "exact"},
        TAG_TOTAL, "SAV-Remboursement-partiel",
    )
    assert order_id == "5550001"
    assert platforms["shopify"].orders[0]["tags"] == [TAG_TOTAL]
