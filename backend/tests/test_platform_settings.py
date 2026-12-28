"""Réglages de la plateforme : formules, recharge, inscriptions, limites d'import."""

import uuid

from sqlalchemy import select, update

from app.core.config import get_settings
from app.models import AuditLog, ImportPage, User
from app.services import platform
from tests.conftest import login
from tests.fakes import PAGE_MARKETPLACE_ONLY, FakeExtractor, make_pdf
from tests.test_billing import (  # noqa: F401
    _auth, _invoice, _signup, _webhook, settings, stripe_api,
)
from tests.test_imports import _shop, _upload, shop_server, use_extractor  # noqa: F401


async def _admin(client, sessionmaker) -> dict:
    async with sessionmaker() as s:
        await s.execute(update(User).where(User.email == "owner@galerie-a.fr").values(is_superadmin=True))
        await s.commit()
    return await login(client, "owner@galerie-a.fr")


async def _plan(client, h, code: str) -> dict:
    out = (await client.get("/admin/settings", headers=h)).json()
    return next(p for p in out["plans"] if p["code"] == code)


async def _set_plan(client, h, code: str, **changes):
    body = {**await _plan(client, h, code), **changes}
    return await client.put(f"/admin/settings/plans/{code}", json=body, headers=h)


async def test_reserved_to_platform_admin(client, seed):
    owner = await login(client, "owner@galerie-a.fr")
    assert (await client.get("/admin/settings", headers=owner)).status_code == 403
    for path in ("plans/starter", "pack", "general"):
        assert (await client.put(f"/admin/settings/{path}", json={}, headers=owner)).status_code == 403
    assert (await client.get("/admin/settings")).status_code == 401


async def test_plan_change_is_applied_everywhere(client, seed, sessionmaker, settings):  # noqa: F811
    h = await _admin(client, sessionmaker)
    customer = _auth((await _signup(client))["access_token"])
    r = await _set_plan(client, h, "starter", name_fr="Découverte", name_en="Discovery", price_eur=45,
                        pages_per_month=600, max_shops=4, featured=True)
    assert r.status_code == 200, r.text

    offer = (await client.get("/billing/offer")).json()
    starter = next(p for p in offer["plans"] if p["code"] == "starter")
    assert (starter["name"], starter["price_eur"], starter["pages_per_month"]) == ("Découverte", 45, 600)
    assert [p["code"] for p in offer["plans"] if p["featured"]] == ["starter"]  # une seule mise en avant
    en = (await client.get("/billing/offer", headers={"Accept-Language": "en"})).json()
    assert {p["code"]: p["name"] for p in en["plans"]}["starter"] == "Discovery"
    # Les textes saisis ne sont pas traduits dans l'écran de réglage.
    raw = (await client.get("/admin/settings", headers={**h, "Accept-Language": "en"})).json()
    assert [p["name_fr"] for p in raw["plans"]][:2] == ["Essai", "Découverte"]

    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "starter"}, headers=customer)
    detail = (await client.get(f"/billing/simulated/{r.json()['id']}", headers=customer)).json()
    assert detail["amount_eur"] == 45
    out = (await client.post(f"/billing/simulated/{r.json()['id']}/complete", headers=customer)).json()
    assert out["balance"] == 30 + 600 and out["max_shops"] == 4
    assert "Découverte" in out["buckets"][0]["note"] or "Découverte" in out["buckets"][1]["note"]
    assert (await _plan(client, h, "starter"))["subscribers"] == 1

    # Limites tout de suite, pages au mois suivant.
    assert (await _set_plan(client, h, "starter", pages_per_month=700, max_shops=5)).status_code == 200
    out = (await client.get("/billing", headers=customer)).json()
    assert out["max_shops"] == 5 and out["balance"] == 30 + 600
    assert (await client.post("/billing/simulated/renew", headers=customer)).json()["balance"] == 30 + 600 + 700

    # Un client paie cette formule : on ne peut pas retirer ses pages.
    r = await _set_plan(client, h, "starter", pages_per_month=None, self_serve=False)
    assert r.status_code == 400 and "payants" in r.json()["detail"]

    async with sessionmaker() as s:
        logs = list(await s.scalars(select(AuditLog).where(AuditLog.action == "admin.settings_updated")))
        assert logs[0].entity_id == "plan.starter" and logs[0].data["price_eur"] == [39, 45]


async def test_hidden_plan_and_trial_rules(client, seed, sessionmaker, settings):  # noqa: F811
    h = await _admin(client, sessionmaker)
    customer = _auth((await _signup(client))["access_token"])
    assert (await _set_plan(client, h, "pro", visible=False)).status_code == 200
    assert "pro" not in {p["code"] for p in (await client.get("/billing/offer")).json()["plans"]}
    assert "pro" not in {p["code"] for p in (await client.get("/billing", headers=customer)).json()["plans"]}
    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "pro"}, headers=customer)
    assert r.status_code == 400

    # L'essai reste gratuit, visible et non vendu.
    r = await _set_plan(client, h, "trial", price_eur=10, self_serve=True, visible=False, signup_pages=80)
    trial = r.json()["plans"][0]
    assert (trial["price_eur"], trial["self_serve"], trial["visible"], trial["signup_pages"]) == (0, False, True, 80)
    assert (await client.get("/billing/offer")).json()["trial_pages"] == 80

    # Business peut être vendue en ligne si elle a un prix et des pages.
    assert (await _set_plan(client, h, "business", self_serve=True)).status_code == 400
    assert (await _set_plan(client, h, "business", self_serve=True, price_eur=290,
                            pages_per_month=6000)).status_code == 200
    r = await client.post("/billing/checkout", json={"kind": "plan", "plan": "business"}, headers=customer)
    assert r.status_code == 200 and r.json()["url"]


async def test_trial_pages_given_in_production(client, seed, sessionmaker, monkeypatch):
    h = await _admin(client, sessionmaker)
    await _set_plan(client, h, "trial", signup_pages=80)
    monkeypatch.setattr(get_settings(), "environment", "production")
    customer = _auth((await _signup(client))["access_token"])
    assert (await client.get("/billing", headers=customer)).json()["balance"] == 80


async def test_pack_settings(client, seed, sessionmaker, settings):  # noqa: F811
    h = await _admin(client, sessionmaker)
    customer = _auth((await _signup(client))["access_token"])
    r = await client.put("/admin/settings/pack", json={"pages": 200, "price_eur": 18, "validity_days": 90}, headers=h)
    assert r.status_code == 200, r.text
    r = await client.post("/billing/checkout", json={"kind": "pack", "quantity": 2}, headers=customer)
    detail = (await client.get(f"/billing/simulated/{r.json()['id']}", headers=customer)).json()
    assert detail["amount_eur"] == 36
    out = (await client.post(f"/billing/simulated/{r.json()['id']}/complete", headers=customer)).json()
    assert out["balance"] == 30 + 400
    r = await client.put("/admin/settings/pack", json={"pages": 0, "price_eur": 18, "validity_days": 90}, headers=h)
    assert r.status_code == 422


async def test_general_settings(client, seed, sessionmaker, shop_server):  # noqa: F811
    h = await _admin(client, sessionmaker)
    general = (await client.get("/admin/settings", headers=h)).json()["general"]
    body = {**general, "signup_open": False, "contact_email": "aide@exemple.fr", "max_pages": 1,
            "low_credit_alert": 50, "openai_model": "gpt-test"}
    assert (await client.put("/admin/settings/general", json=body, headers=h)).status_code == 200
    offer = (await client.get("/billing/offer")).json()
    assert offer["signup_open"] is False and offer["contact_email"] == "aide@exemple.fr"
    r = await client.post("/auth/signup", json={
        "company": "Entreprise", "full_name": "Yann Zed", "email": "x@y.fr", "password": "MotDePasse-Test-123"})
    assert r.status_code == 403
    assert (await client.get("/billing", headers=h)).json()["low_credit_alert"] == 50

    shop_id = await _shop(client, h)
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    assert (await _upload(client, h, make_pdf(2), shop_id)).status_code == 400
    assert (await _upload(client, h, make_pdf(1), shop_id)).status_code == 201
    async with sessionmaker() as s:
        assert (await platform.load(s)).general.openai_model == "gpt-test"

    for bad in ({"contact_email": "pas-une-adresse"}, {"max_upload_mb": 0}, {"openai_model": "a b"}):
        r = await client.put("/admin/settings/general", json={**body, **bad}, headers=h)
        assert r.status_code == 422, bad


async def test_stripe_price_must_match(client, seed, sessionmaker, stripe_api):  # noqa: F811
    h = await _admin(client, sessionmaker)
    customer = _auth((await _signup(client))["access_token"])
    tenant_id = (await client.get("/auth/me", headers=customer)).json()["tenant"]["id"]
    monthly = {"recurring": {"interval": "month", "interval_count": 1}}
    stripe_api.prices = {"price_starter": {"unit_amount": 3900, **monthly},
                         "price_new": {"unit_amount": 4900, **monthly},
                         "price_once": {"unit_amount": 4900}}
    # Prix changé sans changer le tarif Stripe : refusé, le client paierait un autre montant.
    r = await _set_plan(client, h, "starter", price_eur=49)
    assert r.status_code == 400 and "ne correspond pas" in r.json()["detail"]
    assert (await _set_plan(client, h, "starter", price_eur=49, stripe_price="price_once")).status_code == 400
    assert (await _set_plan(client, h, "starter", price_eur=49, stripe_price="price_absent")).status_code == 400
    assert (await _set_plan(client, h, "starter", price_eur=49, stripe_price="")).status_code == 400
    assert (await _set_plan(client, h, "starter", price_eur=49, stripe_price="price_new")).status_code == 200

    await client.post("/billing/checkout", json={"kind": "plan", "plan": "starter"}, headers=customer)
    assert stripe_api.calls[-1][2]["line_items[0][price]"] == "price_new"
    # Une facture à l'ancien tarif (abonné de longue date) reste rattachée à Starter.
    await _webhook(client, _invoice("evt_old", tenant_id, price="price_starter"))
    out = (await client.get("/billing", headers=customer)).json()
    assert out["plan"]["code"] == "starter" and out["balance"] == 30 + 500


async def test_defaults_without_any_setting(sessionmaker):
    async with sessionmaker() as s:
        current = await platform.load(s)
        assert current == platform.defaults()


async def test_ai_models_show_price_and_reject_unusable_ones(client, seed, sessionmaker, shop_server):  # noqa: F811
    h = await _admin(client, sessionmaker)
    out = (await client.get("/admin/settings", headers=h)).json()
    models = {m["id"]: m for m in out["ai"]["models"]}
    assert [m["id"] for m in out["ai"]["models"] if m["recommended"]] == ["gpt-6.1-terra"]
    # Sans page lue : 7 100 jetons envoyés, 650 reçus, convertis en euros.
    terra = models["gpt-6.1-terra"]
    assert terra["measured_pages"] == 0
    assert terra["credit_cost_eur"] == round((7100 * 1 + 650 * 5) / 1e6 / 1.07, 5)

    async def save(model: str, effort: str = "low", lang: str = "fr"):
        body = {**out["general"], "openai_model": model, "openai_reasoning_effort": effort}
        return await client.put("/admin/settings/general", json=body, headers={**h, "Accept-Language": lang})

    for retired in ("gpt-5", "gpt-5-2025-08-07"):
        r = await save(retired)
        assert r.status_code == 400 and "arrêté" in r.json()["detail"]
    assert "shut down" in (await save("gpt-5", lang="en")).json()["detail"]
    assert (await save("gpt-6.2-sol", "none")).status_code == 400
    assert (await save("gpt-6.1-terra", "none")).status_code == 200
    assert (await save("gpt-5.4-mini")).status_code == 200  # hors liste mais toujours en service
    r = await save("gpt-6.2-sol")
    assert r.json()["general"]["openai_model"] == "gpt-6.2-sol"

    # Assez de pages lues : le coût vient des jetons réellement consommés.
    shop_id = await _shop(client, h)
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    batch = (await _upload(client, h, make_pdf(1), shop_id)).json()
    async with sessionmaker() as s:
        s.add_all(
            ImportPage(import_id=uuid.UUID(batch["id"]), page_number=100 + n, model="gpt-6.2-sol-2026-11-01",
                       input_tokens=1000, output_tokens=1000)
            for n in range(20)
        )
        await s.commit()
    models = {m["id"]: m for m in (await client.get("/admin/settings", headers=h)).json()["ai"]["models"]}
    assert models["gpt-6.2-sol"]["measured_pages"] == 20
    assert models["gpt-6.2-sol"]["credit_cost_eur"] == round(0.012 / 1.07, 5)
