"""Inscription, crédits à l'usage, abonnements (simulation et Stripe), console de la plateforme."""

import json
import re
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select, update

from app.billing import stripe
from app.core.config import get_settings
from app.extraction.extractor import ExtractionError
from app.models import CreditMovement, MovementKind, User
from tests.conftest import PASSWORD, login
from tests.fakes import PAGE_MARKETPLACE_ONLY, FakeExtractor, make_pdf
from tests.test_imports import _shop, _upload, shop_server, use_extractor  # noqa: F401




@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "dev_trial_credits", 30)
    return s


async def _signup(client, email="new@client.fr", company="Nouvelle Boutique"):
    r = await client.post("/auth/signup", json={
        "company": company, "full_name": "Nouveau Client", "email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text
    return r.json()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------- Inscription et confirmation de l'adresse ----------

async def test_signup_trial_and_email_verification(client, seed, settings, shop_server):
    out = await _signup(client)
    h = _auth(out["access_token"])
    me = (await client.get("/auth/me", headers=h)).json()
    assert me["role"] == "owner" and me["tenant"]["slug"] == "nouvelle-boutique"
    assert me["user"]["email_verified_at"] is None

    billing = (await client.get("/billing", headers=h)).json()
    assert billing["plan"]["code"] == "trial" and billing["balance"] == 30
    assert billing["provider"] == "simulated" and billing["can_manage"] is True

    # Sans adresse confirmée, pas de lecture (donc pas de crédit consommé).
    shop_id = await _shop(client, h)
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    r = await _upload(client, h, make_pdf(1), shop_id)
    assert r.status_code == 403 and "Confirmez" in r.json()["detail"]

    # Le jeton du lien ne sert pas de jeton de connexion, et inversement.
    token = parse_qs(out["verify_url"].split("?", 1)[1])["token"][0]
    assert (await client.get("/auth/me", headers=_auth(token))).status_code == 401
    assert (await client.post("/auth/verify-email", json={"token": out["access_token"]})).status_code == 400
    assert (await client.post("/auth/verify-email", json={"token": token})).status_code == 204

    r = await _upload(client, h, make_pdf(1), shop_id)
    assert r.status_code == 201, r.text
    assert (await client.get("/billing", headers=h)).json()["balance"] == 29

    # Même adresse : refusé ; le nom d'organisation déjà pris reçoit un suffixe.
    r = await client.post("/auth/signup", json={
        "company": "Autre", "full_name": "Autre client", "email": "NEW@client.fr", "password": PASSWORD})
    assert r.status_code == 409
    other = await _signup(client, email="autre@client.fr")
    me2 = (await client.get("/auth/me", headers=_auth(other["access_token"]))).json()
    assert me2["tenant"]["slug"] == "nouvelle-boutique-2"


async def test_platform_admin_approves_unconfirmed_email(client, seed, settings, shop_server, sessionmaker):
    out = await _signup(client)
    h = _auth(out["access_token"])
    me = (await client.get("/auth/me", headers=h)).json()
    tenant_id, user_id = me["tenant"]["id"], me["user"]["id"]
    shop_id = await _shop(client, h)
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    assert (await _upload(client, h, make_pdf(1), shop_id)).status_code == 403

    # Only the platform admin can approve, and only a member of that organisation.
    approve = f"/admin/tenants/{tenant_id}/members/{user_id}/verify-email"
    admin = await login(client, "owner@galerie-a.fr")
    assert (await client.post(approve, headers=admin)).status_code == 403
    async with sessionmaker() as s:
        await s.execute(update(User).where(User.email == "owner@galerie-a.fr").values(is_superadmin=True))
        await s.commit()
    assert (await client.post(f"/admin/tenants/{seed['a']}/members/{user_id}/verify-email",
                              headers=admin)).status_code == 404

    # The organisation list and its members show the account waiting for approval.
    rows = {row["id"]: row for row in (await client.get("/admin/tenants", headers=admin)).json()["items"]}
    assert rows[tenant_id]["unverified"] == 1 and rows[str(seed["a"])]["unverified"] == 0
    members = (await client.get(f"/admin/tenants/{tenant_id}/members", headers=admin)).json()
    assert [m["email_verified"] for m in members] == [False]

    r = await client.post(approve, headers=admin)
    assert r.status_code == 200 and r.json()["email_verified"] is True
    assert (await client.post(approve, headers=admin)).status_code == 200  # approving twice changes nothing
    rows = {row["id"]: row for row in (await client.get("/admin/tenants", headers=admin)).json()["items"]}
    assert rows[tenant_id]["unverified"] == 0
    assert (await client.get("/auth/me", headers=h)).json()["user"]["email_verified_at"] is not None

    # The account can now have its return slips read.
    r = await _upload(client, h, make_pdf(1), shop_id)
    assert r.status_code == 201, r.text


async def test_trial_limits(client, seed, settings, shop_server):
    h = _auth((await _signup(client))["access_token"])
    await _shop(client, h)
    r = await client.post("/shops", json={"name": "Deux", "base_url": "https://c.exemple.fr",
                                          "api_key": "CLE-TEST-ABCDEFGH12345678"}, headers=h)
    assert r.status_code == 402 and "Essai" in r.json()["detail"]
    r = await client.post("/members", json={"email": "a1@client.fr", "password": PASSWORD}, headers=h)
    assert r.status_code == 402 and "Essai permet 1 utilisateur" in r.json()["detail"]  # le propriétaire seul


# ---------- Crédits consommés à l'usage ----------

async def test_pages_debited_and_failed_pages_refunded(client, seed, shop_server, sessionmaker):
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h)
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY, ExtractionError("illisible"), PAGE_MARKETPLACE_ONLY]))
    r = await _upload(client, h, make_pdf(3), shop_id)
    assert r.status_code == 201, r.text
    imp = r.json()["id"]
    billing = (await client.get("/billing", headers=h)).json()
    assert billing["balance"] == 1000 - 2 and billing["used_this_month"] == 2

    moves = (await client.get("/billing/movements", headers=h)).json()
    kinds = sorted((m["kind"], m["page_number"]) for m in moves if m["import_id"] == imp)
    assert kinds == [("debit", 1), ("debit", 2), ("debit", 3), ("refund", 2)]
    assert all(m["import_filename"] == "bon.pdf" for m in moves if m["import_id"] == imp)

    # Relancer ne débite que la page à relire.
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY] * 3))
    assert (await client.post(f"/imports/{imp}/retry", headers=h)).status_code == 200
    assert (await client.get("/billing", headers=h)).json()["balance"] == 1000 - 3


async def test_not_enough_credits(client, seed, shop_server, sessionmaker):
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h)
    from app.models import CreditBucket
    async with sessionmaker() as s:
        await s.execute(update(CreditBucket).values(remaining=1))
        await s.commit()
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    r = await _upload(client, h, make_pdf(2), shop_id)
    assert r.status_code == 402 and "il en reste 1" in r.json()["detail"]
    assert (await _upload(client, h, make_pdf(1), shop_id)).status_code == 201
    assert (await client.get("/billing", headers=h)).json()["balance"] == 0


# ---------- Abonnement et recharges (simulation de développement) ----------

async def _trial_owner(client) -> dict:
    out = await _signup(client)
    return _auth(out["access_token"])


async def test_simulated_subscription_lifecycle(client, seed, settings):
    h = await _trial_owner(client)
    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "starter"}, headers=h)
    assert r.status_code == 200, r.text
    checkout = r.json()
    assert checkout["url"].endswith(f"/abonnement/simulation/{checkout['id']}")
    assert (await client.get("/billing", headers=h)).json()["plan"]["code"] == "trial"  # rien avant paiement

    r = await client.post(f"/billing/simulated/{checkout['id']}/complete", headers=h)
    out = r.json()
    assert (out["plan"]["code"], out["status"], out["balance"]) == ("starter", "active", 30 + 500)
    assert out["max_shops"] == 3 and out["current_period_end"]
    assert (await client.post(f"/billing/simulated/{checkout['id']}/complete", headers=h)).status_code == 409

    # Passage à Pro en cours de mois : on complète jusqu'à 1 500 pages, une seule fois.
    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "pro"}, headers=h)
    assert r.json()["url"] is None
    assert (await client.get("/billing", headers=h)).json()["balance"] == 30 + 1500
    await client.post("/billing/checkout", json={"kind": "plan", "plan": "starter"}, headers=h)
    await client.post("/billing/checkout", json={"kind": "plan", "plan": "pro"}, headers=h)
    out = (await client.get("/billing", headers=h)).json()
    assert out["balance"] == 30 + 1500 and out["plan"]["code"] == "pro"

    # Recharge.
    r = await client.post("/billing/checkout", json={"kind": "pack", "quantity": 2}, headers=h)
    out = (await client.post(f"/billing/simulated/{r.json()['id']}/complete", headers=h)).json()
    assert out["balance"] == 30 + 1500 + 1000

    # Mois suivant : nouvelles pages. Après résiliation, retour aux limites de l'essai.
    out = (await client.post("/billing/simulated/renew", headers=h)).json()
    assert out["balance"] == 30 + 1500 + 1000 + 1500
    out = (await client.post("/billing/cancel", json={"cancel": True}, headers=h)).json()
    assert out["cancel_at_period_end"] is True
    out = (await client.post("/billing/simulated/renew", headers=h)).json()
    assert out["status"] == "canceled" and out["max_shops"] == 1


async def test_only_owner_buys(client, seed):
    agent = await login(client, "agent@galerie-a.fr")
    r = await client.post("/billing/checkout", json={"kind": "pack"}, headers=agent)
    assert r.status_code == 403
    assert (await client.get("/billing", headers=agent)).json()["can_manage"] is False
    assert (await client.get("/billing/movements", headers=agent)).status_code == 403


async def test_business_plan_is_not_self_serve(client, seed, settings):
    h = await _trial_owner(client)
    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "business"}, headers=h)
    assert r.status_code == 400 and "contactez" in r.json()["detail"]


# ---------- Stripe (faux serveur) ----------

class FakeStripe:
    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.prices: dict[str, dict] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.calls.append((request.method, request.url.path, form))
        assert request.headers["authorization"].startswith("Basic ")
        if request.url.path == "/v1/checkout/sessions":
            return httpx.Response(200, json={"id": "cs_test_1", "url": "https://checkout.stripe.test/cs_test_1"})
        if request.url.path == "/v1/billing_portal/sessions":
            return httpx.Response(200, json={"url": "https://billing.stripe.test/p/1"})
        if request.url.path.startswith("/v1/prices/"):
            price = self.prices.get(request.url.path.rsplit("/", 1)[1])
            return (httpx.Response(200, json={"currency": "eur", "active": True, **price}) if price
                    else httpx.Response(404, json={"error": {"message": "No such price"}}))
        if request.url.path == "/v1/subscriptions/sub_1" and request.method == "GET":
            return httpx.Response(200, json={"id": "sub_1", "items": {"data": [{"id": "si_1"}]}})
        if request.url.path == "/v1/subscriptions/sub_1":
            return httpx.Response(200, json={"id": "sub_1"})
        return httpx.Response(404, json={"error": {"message": "inconnu"}})


@pytest.fixture
def stripe_api(monkeypatch, settings):
    for key, value in {"billing_provider": "stripe", "stripe_secret_key": "sk_test_x",
                       "stripe_webhook_secret": "whsec_test", "stripe_price_starter": "price_starter",
                       "stripe_price_pro": "price_pro", "stripe_price_pack": "price_pack"}.items():
        monkeypatch.setattr(settings, key, value)
    fake = FakeStripe()
    monkeypatch.setattr(stripe, "TRANSPORT", httpx.MockTransport(fake))
    return fake


async def _webhook(client, event: dict, secret="whsec_test"):
    payload = json.dumps(event).encode()
    return await client.post("/billing/webhooks/stripe", content=payload,
                             headers={"Stripe-Signature": stripe.sign(payload, secret)})


def _invoice(event_id, tenant_id, reason="subscription_create", price="price_starter", inv="in_1"):
    return {"id": event_id, "type": "invoice.paid", "data": {"object": {
        "id": inv, "customer": "cus_1", "billing_reason": reason,
        "parent": {"subscription_details": {"subscription": "sub_1", "metadata": {"tenant_id": tenant_id}}},
        "lines": {"data": [{"period": {"start": 1_900_000_000, "end": 1_902_592_000},
                            "pricing": {"price_details": {"price": price}}}]},
    }}}


async def test_stripe_checkout_and_webhooks(client, seed, stripe_api):
    h = await _trial_owner(client)
    tenant_id = (await client.get("/auth/me", headers=h)).json()["tenant"]["id"]

    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "starter"}, headers=h)
    assert r.json()["url"] == "https://checkout.stripe.test/cs_test_1"
    _, path, form = stripe_api.calls[0]
    assert form["mode"] == "subscription" and form["line_items[0][price]"] == "price_starter"
    assert form["subscription_data[metadata][tenant_id]"] == tenant_id
    assert form["customer_email"] == "new@client.fr"

    # Signature fausse : refusé, rien n'est crédité.
    r = await _webhook(client, _invoice("evt_1", tenant_id), secret="mauvais")
    assert r.status_code == 400

    r = await _webhook(client, {"id": "evt_0", "type": "checkout.session.completed", "data": {"object": {
        "id": "cs_test_1", "mode": "subscription", "customer": "cus_1", "subscription": "sub_1",
        "metadata": {"tenant_id": tenant_id, "kind": "plan"}}}})
    assert r.json()["outcome"] == "abonnement relié"
    r = await _webhook(client, _invoice("evt_1", tenant_id))
    assert r.status_code == 200 and "crédits du mois" in r.json()["outcome"]
    # Le même événement (ou la même facture) reçu deux fois ne crédite qu'une fois.
    assert (await _webhook(client, _invoice("evt_1", tenant_id))).json()["outcome"] == "déjà traité"
    await _webhook(client, _invoice("evt_1b", tenant_id))
    out = (await client.get("/billing", headers=h)).json()
    assert (out["plan"]["code"], out["status"], out["balance"]) == ("starter", "active", 30 + 500)
    assert out["portal_available"] is True

    # Changement de formule : appel à Stripe, crédits à la confirmation.
    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "pro"}, headers=h)
    assert r.json()["url"] is None
    method, path, form = stripe_api.calls[-1]
    assert path == "/v1/subscriptions/sub_1" and form["items[0][price]"] == "price_pro"
    await _webhook(client, _invoice("evt_2", tenant_id, reason="subscription_update", price="price_pro", inv="in_2"))
    out = (await client.get("/billing", headers=h)).json()
    assert out["plan"]["code"] == "pro" and out["balance"] == 30 + 1500

    # Recharge payée.
    await _webhook(client, {"id": "evt_3", "type": "checkout.session.completed", "data": {"object": {
        "id": "cs_pack", "mode": "payment", "payment_status": "paid", "customer": "cus_1",
        "metadata": {"tenant_id": tenant_id, "kind": "pack", "quantity": "1"}}}})
    assert (await client.get("/billing", headers=h)).json()["balance"] == 30 + 1500 + 500

    # Paiement en échec, puis fin de l'abonnement.
    await _webhook(client, {"id": "evt_4", "type": "invoice.payment_failed", "data": {"object": {
        "id": "in_3", "customer": "cus_1", "subscription": "sub_1"}}})
    assert (await client.get("/billing", headers=h)).json()["status"] == "past_due"
    await _webhook(client, {"id": "evt_5", "type": "customer.subscription.deleted", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "canceled", "metadata": {}}}})
    out = (await client.get("/billing", headers=h)).json()
    assert out["status"] == "canceled" and out["max_shops"] == 1

    r = await client.post("/billing/portal", headers=h)
    assert r.json()["url"] == "https://billing.stripe.test/p/1"


# ---------- Console de la plateforme ----------

async def test_superadmin_console(client, seed, sessionmaker, settings):
    owner = await login(client, "owner@galerie-a.fr")
    assert (await client.get("/admin/tenants", headers=owner)).status_code == 403
    async with sessionmaker() as s:
        await s.execute(update(User).where(User.email == "owner@galerie-a.fr").values(is_superadmin=True))
        await s.commit()

    rows = (await client.get("/admin/tenants", headers=owner)).json()["items"]
    assert {r["slug"] for r in rows} == {"galerie-a", "boutique-b"}
    b = next(r for r in rows if r["slug"] == "boutique-b")
    assert b["balance"] == 1000 and b["plan"] == "business"

    found = (await client.get("/admin/tenants", params={"q": "BOUT", "page_size": 1}, headers=owner)).json()
    assert [r["slug"] for r in found["items"]] == ["boutique-b"] and found["total"] == 1

    out = (await client.post(f"/admin/tenants/{b['id']}/credits",
                             json={"amount": 250, "note": "Geste commercial"}, headers=owner)).json()
    assert out["balance"] == 1250
    out = (await client.patch(f"/admin/tenants/{b['id']}",
                              json={"plan": "pro", "custom_max_shops": 12}, headers=owner)).json()
    assert out["plan"]["code"] == "pro" and out["max_shops"] == 12 and out["max_users"] == 10
    r = await client.patch(f"/admin/tenants/{b['id']}", json={"is_active": False}, headers=owner)
    assert r.status_code == 200
    rows = (await client.get("/admin/tenants", headers=owner)).json()["items"]
    assert next(r for r in rows if r["slug"] == "boutique-b")["is_active"] is False

    async with sessionmaker() as s:
        grants = await s.scalars(select(CreditMovement).where(CreditMovement.kind == MovementKind.grant,
                                                               CreditMovement.note == "Geste commercial"))
        assert len(list(grants)) == 1


def test_stripe_signature_format():
    payload = b'{"id": "evt"}'
    header = stripe.sign(payload, "whsec_x")
    assert re.fullmatch(r"t=\d+,v1=[0-9a-f]{64}", header)
    assert stripe.verify_webhook(payload, header, "whsec_x")["id"] == "evt"
    with pytest.raises(stripe.StripeError):
        stripe.verify_webhook(payload, header.replace("v1=", "v1=0"), "whsec_x")


async def test_offer_is_public(client):
    """La page d'accueil lit les prix sans connexion, et rien d'autre."""
    r = await client.get("/billing/offer")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"plans", "pack", "trial_pages", "signup_open", "contact_email"}
    assert {p["code"]: p["price_eur"] for p in body["plans"]} == {
        "trial": 0, "starter": 39, "pro": 99, "business": None,
    }
    assert body["pack"]["price_eur"] == 35
    assert {p["code"]: (p["max_shops"], p["max_users"]) for p in body["plans"]} == {
        "trial": (1, 1), "starter": (3, 3), "pro": (8, 10), "business": (None, None),
    }
    assert body["trial_pages"] == 50  # offre publique, pas les crédits de développement
