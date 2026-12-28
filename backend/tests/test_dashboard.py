"""Tableau de bord : compteurs calculés à partir des imports visibles par l'utilisateur."""

from tests.conftest import login
from tests.fakes import PAGE_CONTINUATION, PAGE_DE, FakeExtractor, make_pdf
from tests.test_decisions import _configured_shop
from tests.test_imports import _upload, shop_server, use_extractor  # noqa: F401


async def test_empty_dashboard(client, seed):
    h = await login(client, "owner@galerie-a.fr")
    r = await client.get("/dashboard", headers=h)
    assert r.status_code == 200, r.text
    data = r.json()
    assert (data["shops"], data["imports"], data["recent"]) == (0, 0, [])
    assert data["todo"] == {"reading": 0, "to_validate": 0, "to_review": 0, "to_apply": 0, "apply_issues": 0}
    assert data["month"]["orders"] == 0


async def test_dashboard_counts_imports_and_decisions(client, seed, shop_server):  # noqa: F811
    owner = await login(client, "owner@galerie-a.fr")
    use_extractor(FakeExtractor([PAGE_DE, PAGE_CONTINUATION]))
    shop_id = await _configured_shop(client, owner)
    imp = (await _upload(client, owner, make_pdf(2), shop_id)).json()["id"]

    data = (await client.get("/dashboard", headers=owner)).json()
    assert (data["shops"], data["imports"]) == (1, 1)
    assert data["todo"]["to_review"] == 1
    assert data["month"] | {"since": None} == {
        "since": None, "imports": 1, "pages": 2, "orders": 1,
        "total": 0, "partial": 0, "kept": 0, "undetermined": 1, "applied": 0,
    }
    [recent] = data["recent"]
    assert (recent["id"], recent["orders"], recent["pending"], recent["shop_name"]) == (imp, 1, 1, "Boutique")

    # Une correction tranche la décision : elle devient « partiel », prête à valider.
    await client.patch(f"/imports/{imp}/pages/1/lines/2", json={"mark": "G"}, headers=owner)
    data = (await client.get("/dashboard", headers=owner)).json()
    assert (data["todo"]["to_review"], data["todo"]["to_validate"]) == (0, 1)
    assert (data["month"]["partial"], data["month"]["undetermined"]) == (1, 0)

    # L'autre organisation ne voit rien.
    r = await client.post("/auth/switch-tenant", json={"tenant_id": str(seed["b"])}, headers=owner)
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    data = (await client.get("/dashboard", headers=other)).json()
    assert (data["imports"], data["recent"]) == (0, [])
