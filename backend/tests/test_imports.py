"""Étape C : import des PDF, lecture des pages, détection et confirmation des commandes."""

import json
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.connectors import get_connector_factory
from app.connectors.prestashop import PrestaShopConnector
from app.core.crypto import decrypt_secret
from app.extraction.extractor import ExtractionError, OpenAIExtractor, get_extractor
from app.extraction.identifiers import kind_from_label, rank_candidates
from app.main import app
from app.models import LookupHint
from tests.conftest import login
from tests.fakes import (
    API_KEY,
    PAGE_CONTINUATION,
    PAGE_DE,
    PAGE_MARKETPLACE_ONLY,
    FakeExtractor,
    FakePrestaShop,
    ident,
    line,
    make_pdf,
    page,
)


@pytest.fixture
def shop_server():
    fake = FakePrestaShop()

    def factory(shop):
        return PrestaShopConnector(
            shop.base_url, decrypt_secret(shop.api_key_encrypted), transport=httpx.MockTransport(fake)
        )

    app.dependency_overrides[get_connector_factory] = lambda: factory
    yield fake
    app.dependency_overrides.pop(get_connector_factory, None)


def use_extractor(extractor):
    app.dependency_overrides[get_extractor] = lambda: extractor
    return extractor


@pytest.fixture(autouse=True)
def _clear_extractor():
    yield
    app.dependency_overrides.pop(get_extractor, None)


async def _shop(client, h, **settings) -> str:
    r = await client.post(
        "/shops", json={"name": "Boutique", "base_url": "https://b.exemple.fr", "api_key": API_KEY}, headers=h
    )
    shop_id = r.json()["id"]
    if settings:
        r = await client.patch(f"/shops/{shop_id}", json=settings, headers=h)
        assert r.status_code == 200, r.text
    return shop_id


async def _upload(client, h, pdf: bytes, shop_id: str | None, name="bon.pdf", **form):
    data = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in form.items()}
    if shop_id:
        data["shop_id"] = shop_id
    return await client.post(
        "/imports", files={"file": (name, pdf, "application/pdf")}, data=data, headers=h
    )


# ---------- Classement des numéros (sans IA ni boutique) ----------

def test_rank_candidates_ignores_misleading_labels():
    ranked = rank_candidates(PAGE_DE)
    values = [c.value for c in ranked]
    assert "0102030405" not in values  # téléphone
    assert "123456789" not in values  # RCS en pied de page
    assert "4064202298319" not in values  # EAN d'article
    by_value = {c.value: c for c in ranked}
    # « Kunden-Nr » au-dessus d'un numéro à 7 chiffres : la forme l'emporte sur le libellé.
    assert by_value["1000001"].kind == "shop_order_id"
    assert by_value["QWERTYUIO"].kind == "shop_order_reference"
    assert by_value["10100000000001"].kind == "marketplace_order_number"
    assert by_value["L11234567"].score < by_value["1000001"].score


# Bons d'une boutique récente (ID à un chiffre), en trois langues ; données fictives.
SHORT_ID_PAGES = [
    ("Bestell-ID", "6", "shop_order_id"),
    ("Numero cliente:", "5", "customer_number"),
    ("Kunden-Nr", "4", "customer_number"),
    ("Nr klienta", "12", "other"),
]


@pytest.mark.parametrize("label,value,guess", SHORT_ID_PAGES)
def test_short_order_id_under_any_label(label, value, guess):
    ranked = rank_candidates(page([ident(value, label, kind=guess)], []))
    assert [(c.value, c.kind) for c in ranked] == [(value, "shop_order_id")]


def test_short_customer_number_ignored_when_order_id_is_there():
    ranked = rank_candidates(page(
        [ident("1000001", "Order ID", kind="shop_order_id"), ident("57", "Customer No", kind="customer_number")], [],
    ))
    assert [c.value for c in ranked] == ["1000001"]
    # Un numéro court hors du tableau de commande (pied de page, article) n'est pas un ID.
    assert rank_candidates(page([ident("5", "", "footer"), ident("7", "", "line_item")], [])) == []


@pytest.mark.parametrize("label,kind", [
    ("Numero d’ordine", "marketplace_order_number"), ("Número de pedido", "marketplace_order_number"),
    ("Nr zamówienia", "marketplace_order_number"), ("Číslo objednávky", "marketplace_order_number"),
    ("Tilausnumero", "marketplace_order_number"), ("Αριθμός παραγγελίας", "marketplace_order_number"),
    ("Riferimento ordine", "shop_order_reference"), ("ID zamówienia", "shop_order_id"),
    ("Numero cliente", "customer_number"), ("Følgeseddel", "delivery_number"), ("Fattura", "invoice_number"),
])
def test_labels_in_many_languages(label, kind):
    assert kind_from_label(label) == kind


async def test_short_ids_find_orders_but_never_confirm_alone(client, seed, shop_server):
    """L'ID court mène à une commande ; si le reste diffère, un humain doit la confirmer."""
    shop_server.orders[1].update(id=5)  # référence ASDFGHJKL, total 42,50
    use_extractor(FakeExtractor([page(
        [ident("5", "Numero cliente:", kind="customer_number"),
         ident("BZOPTXNXB", "Riferimento ordine", kind="shop_order_reference")],
        [line(1, None, None, "G", "G"), line(2, None, None, "R", "R")], total=42.50,  # total identique par hasard
    )]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(1), await _shop(client, h))).json()
    p = (await client.get(f"/imports/{imp['id']}/pages/1", headers=h)).json()
    assert (p["match_status"], p["matched_order_id"]) == ("probable", "5")
    order = (await client.get(f"/imports/{imp['id']}", headers=h)).json()["orders"][0]
    assert order["state"] == "to_review"
    assert "Différence avec le bon : référence de commande différente." in order["reasons"]

    # « Oui, c'est la bonne commande » : le rattachement par l'ID suffit ensuite.
    r = await client.post(f"/imports/{imp['id']}/pages/1/order", json={"value": "5"}, headers=h)
    assert r.status_code == 200 and r.json()["orders"][0]["match_status"] == "confirmed"


def test_rank_candidates_merges_duplicates():
    p = page(
        [ident("#10100000000002", "Bestellnummer Zalando", kind="marketplace_order_number"),
         ident("10100000000002", "Bestell-Nr:", "body_text", "marketplace_order_number")],
        [],
    )
    ranked = rank_candidates(p)
    assert len(ranked) == 1
    assert ranked[0].labels == ["Bestellnummer Zalando", "Bestell-Nr:"]


# ---------- Parcours complet ----------

async def test_import_detects_and_confirms_orders(client, seed, shop_server, sessionmaker):
    use_extractor(FakeExtractor([PAGE_DE, PAGE_CONTINUATION]))
    h = await login(client, "agent@galerie-a.fr")
    owner = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, owner)  # recherche non réglée : les autres méthodes sont essayées

    r = await _upload(client, h, make_pdf(2), shop_id)
    assert r.status_code == 201, r.text
    import_id = r.json()["id"]

    r = await client.get(f"/imports/{import_id}", headers=h)
    data = r.json()
    assert data["status"] == "done", data
    assert data["page_count"] == 2 and data["pages_read"] == 2
    p1, p2 = data["pages"]
    assert p1["match_status"] == "confirmed"
    assert p1["matched_order_id"] == "1000001" and p1["matched_reference"] == "QWERTYUIO"
    assert (p1["marks_r"], p1["marks_kept"]) == (1, 1)
    assert p1["low_confidence"] is True  # marque G lue avec 60 % de certitude
    assert p2["match_status"] == "continuation" and p2["matched_order_id"] == "1000001"
    assert data["orders_found"] == 2 and data["input_tokens"] == 2000

    r = await client.get(f"/imports/{import_id}/pages/1", headers=h)
    detail = r.json()
    assert "EAN" in " ".join(detail["match_details"]["evidence"])
    assert [ln["mark"] for ln in detail["line_items"]] == ["R", "G"]
    assert detail["candidates"][0]["value"] in {"QWERTYUIO", "1000001", "10100000000001"}

    r = await client.get(f"/imports/{import_id}/pages/1/image", headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"

    async with sessionmaker() as s:
        hints = (await s.scalars(select(LookupHint))).all()
        assert len(hints) == 1 and hints[0].success_count == 1


async def test_zoom_of_right_half_is_sent(client, seed, shop_server):
    extractor = use_extractor(FakeExtractor([PAGE_DE]))
    h = await login(client, "owner@galerie-a.fr")
    await _upload(client, h, make_pdf(1), await _shop(client, h))
    assert extractor.zooms == 1


async def test_partial_ean_still_confirms(client, seed, shop_server):
    # EAN lu à moitié (seconde ligne de la cellule manquée) : le début suffit à recouper.
    use_extractor(FakeExtractor([page(
        [ident("1000002", "Order ID", kind="shop_order_id")],
        [line(1, "ZZ", "366291551")],
    )]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(1), await _shop(client, h))).json()
    p = (await client.get(f"/imports/{imp['id']}/pages/1", headers=h)).json()
    assert p["match_status"] == "confirmed"
    assert "début d'EAN" in p["match_details"]["evidence"][0]


def test_ean_check_digit():
    from app.extraction.resolver import valid_ean

    assert valid_ean("3662915433419")
    assert valid_ean("4064202298319")
    assert not valid_ean("3662915433418")
    assert not valid_ean("366291543")


async def test_marketplace_number_via_configured_field_and_learning(client, seed, shop_server):
    extractor = use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h, lookup_mode="field", lookup_field="note", lookup_match="contains")

    first = (await _upload(client, h, make_pdf(1), shop_id)).json()
    page1 = (await client.get(f"/imports/{first['id']}/pages/1", headers=h)).json()
    assert page1["match_status"] == "confirmed" and page1["matched_order_id"] == "1000002"
    assert page1["match_details"]["strategy"] == "field:note:contains"

    # Le même type de numéro, la fois suivante : la méthode apprise passe en premier.
    second = (await _upload(client, h, make_pdf(1), shop_id, force=True)).json()
    page2 = (await client.get(f"/imports/{second['id']}/pages/1", headers=h)).json()
    assert page2["match_details"]["attempts"][0]["strategy"] == "field:note:contains"
    assert extractor.calls == 2


async def test_marketplace_number_without_any_setting(client, seed, shop_server):
    """Boutique réglée sur « référence », aucun champ indiqué : le numéro Zalando est quand même cherché."""
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h, lookup_mode="reference")
    imp = (await _upload(client, h, make_pdf(1), shop_id)).json()
    p = (await client.get(f"/imports/{imp['id']}/pages/1", headers=h)).json()
    assert p["match_status"] == "confirmed" and p["matched_order_id"] == "1000002"


async def test_ambiguous_when_several_orders_and_nothing_to_cross_check(client, seed, shop_server):
    use_extractor(FakeExtractor([page(
        [ident("10100000000001", "Bestellnummer", kind="marketplace_order_number")],
        [line(1, None, None)],
    )]))
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h, lookup_mode="field", lookup_field="note", lookup_match="contains")
    imp = (await _upload(client, h, make_pdf(1), shop_id)).json()
    p = (await client.get(f"/imports/{imp['id']}/pages/1", headers=h)).json()
    assert p["match_status"] == "ambiguous"
    assert (await client.get(f"/imports/{imp['id']}", headers=h)).json()["orders_to_check"] == 1


async def test_found_order_with_other_articles_is_rejected(client, seed, shop_server):
    # Le numéro existe, mais les EAN du bon ne sont pas ceux de la commande.
    use_extractor(FakeExtractor([page(
        [ident("1000002", "Order ID", kind="shop_order_id")],
        [line(1, "ZZ", "4000000000001")],
    )]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(1), await _shop(client, h))).json()
    p = (await client.get(f"/imports/{imp['id']}/pages/1", headers=h)).json()
    assert p["match_status"] == "not_found"
    assert "ne correspondent pas" in p["match_details"]["message"]


async def test_failed_page_then_retry(client, seed, shop_server):
    use_extractor(FakeExtractor([PAGE_DE, ExtractionError("Quota OpenAI dépassé")]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(2), await _shop(client, h))).json()
    data = (await client.get(f"/imports/{imp['id']}", headers=h)).json()
    assert data["status"] == "done" and data["pages_failed"] == 1
    assert "Quota" in data["error"]

    extractor = use_extractor(FakeExtractor([PAGE_DE, PAGE_MARKETPLACE_ONLY]))
    r = await client.post(f"/imports/{imp['id']}/retry", headers=h)
    assert r.status_code == 200
    data = (await client.get(f"/imports/{imp['id']}", headers=h)).json()
    assert data["pages_failed"] == 0 and data["error"] is None
    assert extractor.calls == 1  # seule la page en échec est relue


async def test_missing_openai_key_fails_cleanly(client, seed):
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(1), None)).json()  # sans boutique ni clé
    data = (await client.get(f"/imports/{imp['id']}", headers=h)).json()
    assert data["status"] == "failed"
    assert "OPENAI_API_KEY" in data["error"]


async def test_upload_checks(client, seed, shop_server):
    use_extractor(FakeExtractor([PAGE_DE]))
    h = await login(client, "owner@galerie-a.fr")
    r = await _upload(client, h, b"pas un pdf", None)
    assert r.status_code == 400

    shop_id = await _shop(client, h)
    r = await _upload(client, h, make_pdf(1), None)
    assert r.status_code == 400 and "boutique" in r.json()["detail"]

    pdf = make_pdf(1)
    assert (await _upload(client, h, pdf, shop_id)).status_code == 201
    r = await _upload(client, h, pdf, shop_id)
    assert r.status_code == 409 and "déjà été importé" in r.json()["detail"]
    assert (await _upload(client, h, pdf, shop_id, force=True)).status_code == 201


async def test_imports_isolated_between_tenants(client, seed, shop_server):
    use_extractor(FakeExtractor([PAGE_DE]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(1), await _shop(client, h))).json()
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=h)
    hb = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get("/imports", headers=hb)).json() == []
    assert (await client.get(f"/imports/{imp['id']}", headers=hb)).status_code == 404
    assert (await client.get(f"/imports/{imp['id']}/pages/1/image", headers=hb)).status_code == 404


async def test_delete_import_removes_files(client, seed, shop_server, storage):
    use_extractor(FakeExtractor([PAGE_DE]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(1), await _shop(client, h))).json()
    assert any(storage.rglob("*.jpg"))
    assert (await client.delete(f"/imports/{imp['id']}", headers=h)).status_code == 204
    assert not any(storage.rglob("*.jpg"))


# ---------- Appel OpenAI (client simulé) ----------

class _FakeCompletions:
    def __init__(self, content):
        self.content = content
        self.params = None

    async def create(self, **params):
        self.params = params
        message = SimpleNamespace(content=self.content, refusal=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=1500, completion_tokens=300),
            model="gpt-test",
        )


async def test_openai_extractor_sends_image_and_strict_schema():
    completions = _FakeCompletions(json.dumps(PAGE_DE.model_dump(mode="json")))
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    extractor = OpenAIExtractor("cle", "gpt-test", "low", client=client)
    result = await extractor.extract(b"\xff\xd8jpeg", "image/jpeg", zoom=b"\xff\xd8zoom")

    assert result.data.lines[0].mark == "R"
    assert (result.input_tokens, result.output_tokens, result.model) == (1500, 300, "gpt-test")
    params = completions.params
    assert params["reasoning_effort"] == "low"
    assert params["response_format"]["json_schema"]["strict"] is True
    content = params["messages"][1]["content"]
    assert len(content) == 3  # consigne, page entière, zoom
    image = content[1]["image_url"]
    assert image["url"].startswith("data:image/jpeg;base64,") and image["detail"] == "high"


async def test_openai_extractor_rejects_invalid_json():
    client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions("{pas du json")))
    with pytest.raises(ExtractionError):
        await OpenAIExtractor("cle", "gpt-test", client=client).extract(b"x")
