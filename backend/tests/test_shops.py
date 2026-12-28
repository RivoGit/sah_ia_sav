"""Étape B : boutiques PrestaShop, statuts et recherche de commande (faux serveur)."""

import json

import httpx
import pytest
from sqlalchemy import select

from app.connectors import get_connector_factory
from app.connectors.prestashop import PrestaShopConnector
from app.core.crypto import decrypt_secret
from app.main import app
from app.models import AuditLog, Shop
from tests.conftest import login

from tests.fakes import API_KEY, ORDERS, STATES, FakePrestaShop  # noqa: E402,F401


@pytest.fixture
def fake_shop():
    fake = FakePrestaShop()

    def factory(shop):
        return PrestaShopConnector(
            shop.base_url, decrypt_secret(shop.api_key_encrypted), transport=httpx.MockTransport(fake)
        )

    app.dependency_overrides[get_connector_factory] = lambda: factory
    yield fake
    app.dependency_overrides.pop(get_connector_factory, None)


async def _create(client, headers, **extra) -> dict:
    body = {"name": "Galerie-Chic", "base_url": "https://boutique.exemple.fr/api/", "api_key": API_KEY}
    r = await client.post("/shops", json=body | extra, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


async def test_create_shop_encrypts_key(client, seed, sessionmaker):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    assert shop["base_url"] == "https://boutique.exemple.fr"
    assert shop["api_key_hint"] == "…5678"
    assert API_KEY not in json.dumps(shop)

    async with sessionmaker() as s:
        row = await s.scalar(select(Shop))
        assert API_KEY not in row.api_key_encrypted
        assert decrypt_secret(row.api_key_encrypted) == API_KEY
        logs = (await s.scalars(select(AuditLog).where(AuditLog.action == "shop.created"))).all()
        assert logs and API_KEY not in json.dumps(logs[0].data)


async def test_agent_cannot_create_shop(client, seed):
    h = await login(client, "agent@galerie-a.fr")
    r = await client.post(
        "/shops", json={"name": "X", "base_url": "https://x.fr", "api_key": API_KEY}, headers=h
    )
    assert r.status_code == 403


async def test_invalid_url_rejected(client, seed):
    h = await login(client, "owner@galerie-a.fr")
    r = await client.post(
        "/shops", json={"name": "X", "base_url": "ftp://x.fr", "api_key": API_KEY}, headers=h
    )
    assert r.status_code == 422


async def test_connection_ok_and_key_sent_in_header(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    r = await client.post(f"/shops/{shop['id']}/test", headers=h)
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert all(r.json()["checks"].values())
    for req in fake_shop.requests:
        assert API_KEY not in str(req.url)  # jamais dans l'URL
    r = await client.get(f"/shops/{shop['id']}", headers=h)
    assert r.json()["last_check_ok"] is True


async def test_connection_bad_key(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h, api_key="MAUVAISE-CLE-0000")
    r = await client.post(f"/shops/{shop['id']}/test", headers=h)
    assert r.json()["ok"] is False
    assert "clé API" in r.json()["message"]


async def test_sync_states_and_suggestions(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    r = await client.post(f"/shops/{shop['id']}/sync-states", headers=h)
    assert r.status_code == 200, r.text
    data = r.json()
    assert [s["external_id"] for s in data["states"]] == [2, 6, 7, 21]  # statut supprimé ignoré
    assert data["states"][2]["name"] == "Remboursé"
    assert data["suggested_total_id"] == 7
    assert data["suggested_partial_id"] == 21
    assert data["status_total_id"] is None  # rien n'est choisi sans validation


async def test_status_mapping_must_exist_and_differ(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    url = f"/shops/{shop['id']}"
    r = await client.patch(url, json={"status_total_id": 7}, headers=h)
    assert r.status_code == 400  # statuts pas encore importés
    await client.post(f"{url}/sync-states", headers=h)
    r = await client.patch(url, json={"status_total_id": 7, "status_partial_id": 7}, headers=h)
    assert r.status_code == 400
    r = await client.patch(url, json={"status_total_id": 7, "status_partial_id": 21}, headers=h)
    assert r.status_code == 200
    assert (r.json()["status_total_id"], r.json()["status_partial_id"]) == (7, 21)


async def test_sync_clears_status_removed_from_shop(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    url = f"/shops/{shop['id']}"
    await client.post(f"{url}/sync-states", headers=h)
    await client.patch(url, json={"status_partial_id": 21}, headers=h)
    removed = STATES["order_states"].pop(3)
    try:
        r = await client.post(f"{url}/sync-states", headers=h)
    finally:
        STATES["order_states"].insert(3, removed)
    assert r.json()["status_partial_id"] is None
    assert 21 not in [s["external_id"] for s in r.json()["states"]]


async def test_lookup_by_marketplace_number_in_field(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    url = f"/shops/{shop['id']}"
    await client.post(f"{url}/sync-states", headers=h)

    # Sans aucun réglage, le numéro marketplace est cherché dans le champ « note ».
    r = await client.get(f"{url}/lookup", params={"number": "10100000000002"}, headers=h)
    assert [(o["external_id"], o["strategy"]) for o in r.json()["orders"]] == [("1000002", "field:note:contains")]

    await client.patch(
        url, json={"lookup_mode": "field", "lookup_field": "note", "lookup_match": "contains"}, headers=h
    )
    agent = await login(client, "agent@galerie-a.fr")  # un agent peut tester la recherche
    r = await client.get(f"{url}/lookup", params={"number": "10100000000002"}, headers=agent)
    assert r.status_code == 200, r.text
    orders = r.json()["orders"]
    assert len(orders) == 1
    assert orders[0]["external_id"] == "1000002"
    assert orders[0]["current_state_name"] == "Paiement accepté"


async def test_lookup_by_id_and_reference(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    url = f"/shops/{shop['id']}"
    await client.patch(url, json={"lookup_mode": "id"}, headers=h)
    r = await client.get(f"{url}/lookup", params={"number": "1000002"}, headers=h)
    assert [o["reference"] for o in r.json()["orders"]] == ["ASDFGHJKL"]

    await client.patch(url, json={"lookup_mode": "reference"}, headers=h)
    r = await client.get(f"{url}/lookup", params={"number": "QWERTYUIO"}, headers=h)
    assert [o["external_id"] for o in r.json()["orders"]] == ["1000001"]
    r = await client.get(f"{url}/lookup", params={"number": "INCONNU"}, headers=h)
    assert r.json()["orders"] == [] and "Aucune" in r.json()["message"]


@pytest.mark.parametrize("mode", ["id", "reference", "field"])
async def test_lookup_always_tries_the_three_methods(client, seed, fake_shop, mode):
    h = await login(client, "owner@galerie-a.fr")
    url = f"/shops/{(await _create(client, h))['id']}"
    await client.patch(url, json={"lookup_mode": mode, "lookup_match": "contains"}, headers=h)
    for number, strategy in (
        ("1000002", "id"), ("#1000002", "id"), ("ASDFGHJKL", "reference"), ("10100000000002", "field:note:contains"),
    ):
        r = await client.get(f"{url}/lookup", params={"number": number}, headers=h)
        assert [(o["external_id"], o["strategy"]) for o in r.json()["orders"]] == [("1000002", strategy)], number


async def test_lookup_short_id_and_missing_field(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    url = f"/shops/{(await _create(client, h))['id']}"
    fake_shop.orders[0]["id"] = 4  # boutique récente
    r = await client.get(f"{url}/lookup", params={"number": "4"}, headers=h)
    assert [o["external_id"] for o in r.json()["orders"]] == ["4"]
    # « contient 4 » trouverait n'importe quoi : pas essayé avec un numéro aussi court.
    assert [a["strategy"] for a in r.json()["attempts"]] == ["id", "reference"]

    # Un champ absent de la boutique n'empêche pas les autres méthodes.
    fake_shop.unknown_fields = {"note"}
    r = await client.get(f"{url}/lookup", params={"number": "1000002"}, headers=h)
    assert r.status_code == 200 and [o["external_id"] for o in r.json()["orders"]] == ["1000002"]
    assert "400" in r.json()["attempts"][2]["error"]


async def test_lookup_rejects_filter_injection(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    url = f"/shops/{shop['id']}"
    await client.patch(url, json={"lookup_mode": "reference"}, headers=h)
    r = await client.get(f"{url}/lookup", params={"number": "]|[%"}, headers=h)
    assert r.status_code == 400
    r = await client.patch(url, json={"lookup_field": "note]&x="}, headers=h)
    assert r.status_code == 422


async def test_shops_isolated_between_tenants(client, seed, fake_shop):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=h)
    hb = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get("/shops", headers=hb)).json() == []
    assert (await client.get(f"/shops/{shop['id']}", headers=hb)).status_code == 404


async def test_replace_key_and_delete(client, seed, fake_shop, sessionmaker):
    h = await login(client, "owner@galerie-a.fr")
    shop = await _create(client, h)
    url = f"/shops/{shop['id']}"
    r = await client.patch(url, json={"api_key": "NOUVELLE-CLE-9999"}, headers=h)
    assert r.json()["api_key_hint"] == "…9999"
    assert (await client.delete(url, headers=h)).status_code == 204
    assert (await client.get(url, headers=h)).status_code == 404
