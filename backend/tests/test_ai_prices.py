"""Prix d'OpenAI relevés chaque mois : lecture de la page, changements, échecs. Aucun accès à Internet."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.models import AuditLog, PlatformSetting
from app.services import ai_prices
from tests.conftest import login
from tests.test_platform_settings import _admin

PAGE = """# Pricing
### Standard pricing data

| Model | Short context input | Short context output | Short context cached input | Long context input |
| --- | --- | --- | --- | --- |
| gpt-6.3-astra | $8.00 | $40.00 | $0.40 | $16.00 |
| gpt-6.2-sol | $2.00 | $10.00 | $0.10 | $4.00 |
| gpt-6.1-terra | {terra} | $0.05 | $2.00 |
| gpt-6-luna | $0.10 | $0.50 | $0.01 | $0.20 |
| gpt-5.5 (<272K context length) | $5.00 | $30.00 | $0.50 | $10.00 |
| gpt-5.5-pro | - | - | - | - |

| Model | Input | Output | Cached input |
| --- | --- | --- | --- |
| gpt-4.1 | $2.00 | $1,008.00 | $0.50 |

### Fast pricing data

| Model | Short context input | Short context output |
| --- | --- | --- |
| gpt-6.1-terra | $99.00 | $99.00 |
"""
RATE = "<Cube time='2026-12-24'><Cube currency='USD' rate='{rate}'/><Cube currency='JPY' rate='173.21'/></Cube>"


class Web:
    """Faux sites d'OpenAI et de la BCE."""

    def __init__(self) -> None:
        self.page, self.rate, self.calls = PAGE.replace("{terra}", "$1.00 | $5.00"), RATE.format(rate="1.0695"), 0

    def price(self, terra: str) -> None:
        self.page = PAGE.replace("{terra}", terra)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if request.url.host == "developers.openai.com":
            self.calls += 1
            return httpx.Response(200, text=self.page) if self.page else httpx.Response(503)
        assert request.url.host == "www.ecb.europa.eu"
        return httpx.Response(200, text=self.rate)


@pytest.fixture
def web(monkeypatch):
    fake = Web()
    monkeypatch.setattr(ai_prices, "TRANSPORT", httpx.MockTransport(fake))
    return fake


def test_reads_the_standard_table_only():
    prices = ai_prices.parse_prices(PAGE.replace("{terra}", "$1.00 | $5.00"))
    assert prices == {
        "gpt-6.3-astra": (8, 40), "gpt-6.2-sol": (2, 10), "gpt-6.1-terra": (1, 5), "gpt-6-luna": (0.1, 0.5),
        "gpt-5.5": (5, 30), "gpt-4.1": (2, 1008),
    }
    # Colonnes déplacées : le titre fait foi. Page d'une autre forme : rien, plutôt qu'un prix faux.
    moved = "### Standard pricing data\n| Model | Cached input | Output | Input |\n| gpt-6-luna | $9 | $0.50 | $0.10 |"
    assert ai_prices.parse_prices(moved) == {"gpt-6-luna": (0.1, 0.5)}
    assert ai_prices.parse_prices("<html>Tarifs</html>") == {}
    assert ai_prices.parse_rate(RATE.format(rate="1.0695")) == 1.0695
    with pytest.raises(ai_prices.PricesUnavailable):
        ai_prices.parse_rate("<html></html>")


def test_due_once_a_month_and_every_day_after_a_failure():
    at = datetime(2027, 1, 15, tzinfo=UTC)
    done = {"checked_at": at.isoformat(), "attempted_at": at.isoformat(), "failed": False}
    assert ai_prices.is_due({}, at)
    assert not ai_prices.is_due(done, datetime(2027, 1, 31, 23, tzinfo=UTC))
    assert ai_prices.is_due(done, datetime(2027, 2, 1, tzinfo=UTC))
    assert ai_prices.is_due(done, datetime(2028, 1, 20, tzinfo=UTC))
    failed = done | {"failed": True}
    assert not ai_prices.is_due(failed, at + timedelta(hours=23))
    assert ai_prices.is_due(failed, at + timedelta(hours=25))


async def test_monthly_check_updates_the_displayed_cost(client, seed, sessionmaker, web):
    h = await _admin(client, sessionmaker)
    assert await ai_prices.refresh_if_due(sessionmaker) is True
    assert await ai_prices.refresh_if_due(sessionmaker) is False  # déjà fait ce mois-ci
    assert web.calls == 1
    out = (await client.get("/admin/settings", headers=h)).json()["ai"]
    assert out["usd_per_eur"] == 1.0695 and out["failed"] is False
    assert all(m["listed"] and m["changed_on"] is None for m in out["models"])

    # Le mois suivant, OpenAI a doublé un prix.
    async with sessionmaker() as s:
        row = await s.get(PlatformSetting, ai_prices.KEY)
        row.value = row.value | {"checked_at": "2026-11-02T00:00:00+00:00", "attempted_at": "2026-11-02T00:00:00+00:00"}
        await s.commit()
    web.price("$2.00 | $10.00")
    assert await ai_prices.refresh_if_due(sessionmaker) is True
    out = (await client.get("/admin/settings", headers=h)).json()["ai"]
    terra = next(m for m in out["models"] if m["id"] == "gpt-6.1-terra")
    assert (terra["input_usd"], terra["previous_input_usd"], terra["previous_output_usd"]) == (2, 1, 5)
    assert terra["changed_on"] == out["checked_on"] == datetime.now(UTC).date().isoformat()
    assert terra["credit_cost_eur"] == round((7100 * 2 + 650 * 10) / 1e6 / 1.0695, 7)
    async with sessionmaker() as s:
        logs = list(await s.scalars(select(AuditLog).where(AuditLog.action == "admin.ai_prices_updated")))
        assert [x.data for x in logs] == [{"gpt-6.1-terra": [[1.0, 5.0], [2.0, 10.0]]}]


async def test_admin_is_told_once_about_a_price_change(client, seed, sessionmaker, web):
    h = await _admin(client, sessionmaker)
    await client.post("/admin/settings/ai-prices", headers=h)
    assert (await client.get("/admin/price-alert", headers=h)).json() == {"at": None, "models": []}
    web.price("$2.00 | $10.00")
    await client.post("/admin/settings/ai-prices", headers=h)
    alert = (await client.get("/admin/price-alert", headers=h)).json()
    assert [m["id"] for m in alert["models"]] == ["gpt-6.1-terra"]
    assert alert["models"][0]["cost_after"] == pytest.approx(2 * alert["models"][0]["cost_before"], abs=1e-6)
    # Un relevé sans changement ne fait pas disparaître l'annonce.
    await client.post("/admin/settings/ai-prices", headers=h)
    assert (await client.get("/admin/price-alert", headers=h)).json() == alert

    r = await client.post("/admin/price-alert/seen", headers=h, json={"at": alert["at"]})
    assert r.status_code == 204
    assert (await client.get("/admin/price-alert", headers=h)).json()["at"] is None
    # Nouveau changement : nouvelle annonce, même si l'ancienne est marquée vue après coup.
    web.price("$3.00 | $15.00")
    await client.post("/admin/settings/ai-prices", headers=h)
    await client.post("/admin/price-alert/seen", headers=h, json={"at": alert["at"]})
    assert (await client.get("/admin/price-alert", headers=h)).json()["at"] > alert["at"]


async def test_failure_keeps_the_last_prices(client, seed, sessionmaker, web):
    h = await _admin(client, sessionmaker)
    web.price("$2.00 | $10.00")
    r = await client.post("/admin/settings/ai-prices", headers=h)
    assert r.status_code == 200 and r.json()["ai"]["models"][1]["input_usd"] == 2
    for page in ("", "<html>Nouvelle page</html>"):
        web.page = page
        r = await client.post("/admin/settings/ai-prices", headers=h | {"Accept-Language": "en"})
        assert r.status_code == 502 and "last known prices" in r.json()["detail"]
    ai = (await client.get("/admin/settings", headers=h)).json()["ai"]
    assert ai["failed"] is True and ai["models"][1]["input_usd"] == 2
    # Taux illisible : les prix sont pris, l'ancien taux reste, et on réessaiera.
    web.price("$3.00 | $15.00")
    web.rate = "<html></html>"
    ai = (await client.post("/admin/settings/ai-prices", headers=h)).json()["ai"]
    assert (ai["models"][1]["input_usd"], ai["usd_per_eur"], ai["failed"]) == (3, 1.0695, True)


async def test_model_removed_from_the_page_is_flagged(client, seed, sessionmaker, web):
    h = await _admin(client, sessionmaker)
    web.page = web.page.replace("| gpt-6.2-sol |", "| gpt-7-sol |")
    models = {m["id"]: m for m in (await client.post("/admin/settings/ai-prices", headers=h)).json()["ai"]["models"]}
    assert models["gpt-6.2-sol"]["listed"] is False and models["gpt-6.2-sol"]["input_usd"] == 2
    assert models["gpt-6-luna"]["listed"] is True


async def test_reserved_to_platform_admin(client, seed, web):
    owner = await login(client, "owner@galerie-a.fr")
    assert (await client.post("/admin/settings/ai-prices", headers=owner)).status_code == 403
    assert (await client.get("/admin/price-alert", headers=owner)).status_code == 403
    seen = {"at": "2027-01-01T00:00:00+00:00"}
    assert (await client.post("/admin/price-alert/seen", headers=owner, json=seen)).status_code == 403
    assert (await client.get("/admin/price-alert")).status_code == 401
    assert web.calls == 0
