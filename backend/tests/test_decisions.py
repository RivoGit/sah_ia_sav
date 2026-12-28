"""Étape D : décision total / partiel par commande."""

import pytest

from app.models import Mark, Outcome
from app.services.decisions import LineInput, decide_lines, missing_rows, parse_returned
from tests.conftest import login
from tests.fakes import (
    PAGE_CONTINUATION,
    PAGE_DE,
    PAGE_MARKETPLACE_ONLY,
    FakeExtractor,
    ident,
    line,
    make_pdf,
    page,
)
from tests.test_imports import _shop, _upload, shop_server, use_extractor  # noqa: F401


def L(mark: str, conf: float = 0.95, qty: str = "1", returned: str | None = None, ean: str | None = None) -> LineInput:
    digits = qty.rstrip("*")
    return LineInput(
        page=1, position=1, mark=Mark(mark), confidence=conf, quantity_text=qty,
        quantity=int(digits) if digits.isdigit() else None, returned_quantity_text=returned, ean=ean,
    )


# ---------- Règles ----------

@pytest.mark.parametrize(
    ("marks", "expected"),
    [
        (["R", "R"], Outcome.total),
        (["R", "G"], Outcome.partial),
        (["R", "OK"], Outcome.partial),
        (["G", "OK"], Outcome.none),
        (["NONE", "NONE"], Outcome.total),  # aucune marque sur le bon = total
    ],
)
def test_basic_rules(marks, expected):
    decision = decide_lines([L(m) for m in marks])
    assert decision.outcome == expected and decision.certain


def test_doubt_that_changes_the_decision_goes_to_review():
    # R sûr + G peu sûr : total si c'était un R, partiel si c'est bien un G.
    decision = decide_lines([L("R"), L("G", conf=0.6)])
    assert decision.outcome == Outcome.undetermined
    assert "total ou partiel" in decision.reasons[-1]
    assert [v.verdict for v in decision.lines] == ["refund", "doubt"]


def test_doubt_without_effect_keeps_the_decision():
    # Déjà un R et un G sûrs : la troisième ligne, quelle qu'elle soit, laisse « partiel ».
    decision = decide_lines([L("R"), L("G"), L("OTHER")])
    assert decision.outcome == Outcome.partial and decision.certain
    assert "sans effet" in decision.reasons[-1]


def test_unmarked_line_next_to_r_is_kept():
    # Règle métier : « vide et R = partiel ».
    decision = decide_lines([L("R"), L("NONE")])
    assert decision.outcome == Outcome.partial and decision.certain
    assert [v.verdict for v in decision.lines] == ["refund", "keep"]
    # Tout R : total ; tout vide : total aussi (bon sans marque).
    assert decide_lines([L("R"), L("R")]).outcome == Outcome.total
    # Une ligne vide lue sans certitude (une marque pâle a pu échapper) reste à vérifier.
    assert decide_lines([L("R"), L("NONE", conf=0.5)]).outcome == Outcome.undetermined


def test_handwriting_without_attached_mark_is_not_an_automatic_total():
    decision = decide_lines([L("NONE"), L("NONE")], handwriting=True)
    assert decision.outcome == Outcome.undetermined


def test_quantities():
    assert parse_returned("1/2", 2) == (1, 2)
    assert parse_returned("retour - 1", 2) == (1, 2)
    assert parse_returned("retour les 2", 2) == (2, 2)
    assert parse_returned(None, 2) is None
    # 1 article sur 2 revient : partiel, même si c'est la seule ligne.
    assert decide_lines([L("R", qty="2*", returned="1/2")]).outcome == Outcome.partial
    assert decide_lines([L("R", qty="2*", returned="2/2")]).outcome == Outcome.total
    # « 2* » marqué R sans fraction : on ne sait pas combien reviennent.
    assert decide_lines([L("R", qty="2*")]).outcome == Outcome.undetermined


def test_article_of_the_order_missing_from_the_note():
    rows = [{"ean": "4064202298319", "reference": "A", "name": "Botte"},
            {"ean": "4064199613737", "reference": "B", "name": "Sac"}]
    lines = [L("R", ean="4064202298319")]
    assert [r["name"] for r in missing_rows(lines, rows)] == ["Sac"]
    # Que des R sur le bon : total, l'article absent est seulement signalé.
    decision = decide_lines(lines, order_rows=rows)
    assert decision.outcome == Outcome.total and decision.certain
    assert any("absent" in r for r in decision.reasons)
    # Que des G : l'article absent peut changer la décision.
    assert decide_lines([L("G", ean="4064202298319")], order_rows=rows).outcome == Outcome.undetermined
    # EAN lu en partie : le début suffit à reconnaître l'article.
    assert missing_rows([L("R", ean="4064202298319"), L("G", ean="406419961")], rows) == []


def test_only_r_is_total():
    rows = [{"ean": None, "reference": "demo_5", "name": "Affiche"}]
    assert decide_lines([L("R"), L("R"), L("R")]).outcome == Outcome.total
    assert decide_lines([L("R"), L("R"), L("R")], order_rows=rows).outcome == Outcome.total
    assert decide_lines([L("R"), L("G"), L("R")], order_rows=rows).outcome == Outcome.partial


def test_no_mark_at_all_is_total():
    # Liste de produits sans R ni G : total, même si un article de la commande n'est pas sur le bon.
    rows = [{"ean": None, "reference": "demo_5", "name": "Affiche"}]
    for lines in ([L("NONE")], [L("NONE"), L("NONE"), L("NONE")], [L("NONE", qty="2*")]):
        for order_rows in (None, rows):
            decision = decide_lines(lines, order_rows=order_rows)
            assert decision.outcome == Outcome.total and decision.certain
            assert {v.verdict for v in decision.lines} == {"refund"}
    # Une marque a pu échapper à la lecture : une personne vérifie.
    assert decide_lines([L("NONE", conf=0.5)], order_rows=rows).outcome == Outcome.undetermined
    assert decide_lines([L("NONE")], handwriting=True, order_rows=rows).outcome == Outcome.undetermined


def test_no_line_read():
    assert decide_lines([]).outcome == Outcome.undetermined


# ---------- Parcours complet ----------

async def _configured_shop(client, h, **lookup) -> str:
    shop_id = await _shop(client, h, **lookup)
    await client.post(f"/shops/{shop_id}/sync-states", headers=h)
    r = await client.patch(f"/shops/{shop_id}", json={"status_total_id": 7, "status_partial_id": 21}, headers=h)
    assert r.status_code == 200, r.text
    return shop_id


async def test_ready_decision_with_target_status(client, seed, shop_server):
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _configured_shop(client, h, lookup_mode="field", lookup_field="note", lookup_match="contains")

    imp = (await _upload(client, h, make_pdf(1), shop_id)).json()
    data = (await client.get(f"/imports/{imp['id']}", headers=h)).json()
    [order] = data["orders"]
    assert order["matched_order_id"] == "1000002"
    assert (order["outcome"], order["state"]) == ("total", "ready")
    assert (order["target_status_id"], order["target_status_name"]) == (7, "Remboursé")
    assert (order["current_status_id"], order["current_status_name"]) == (2, "Paiement accepté")
    assert data["decisions_ready"] == 1 and data["decisions_to_review"] == 0

    # Le même bon importé une deuxième fois : la commande est signalée, pas traitée deux fois.
    again = (await _upload(client, h, make_pdf(1), shop_id, force=True)).json()
    [dup] = (await client.get(f"/imports/{again['id']}", headers=h)).json()["orders"]
    assert dup["state"] == "to_review" and "déjà présente" in dup["reasons"][0]


async def test_continuation_pages_are_one_order(client, seed, shop_server):
    use_extractor(FakeExtractor([PAGE_DE, PAGE_CONTINUATION]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(2), await _configured_shop(client, h))).json()
    [order] = (await client.get(f"/imports/{imp['id']}", headers=h)).json()["orders"]
    assert order["page_numbers"] == [1, 2]
    assert len(order["lines"]) == 3
    # Le G de la page 1 n'est lu qu'à 60 % : total ou partiel selon ce qu'il est vraiment.
    assert (order["outcome"], order["state"]) == ("undetermined", "to_review")
    assert [ln["verdict"] for ln in order["lines"]] == ["refund", "doubt", "refund"]


async def test_missing_status_mapping_and_recompute(client, seed, shop_server):
    use_extractor(FakeExtractor([PAGE_MARKETPLACE_ONLY]))
    h = await login(client, "owner@galerie-a.fr")
    shop_id = await _shop(client, h, lookup_mode="field", lookup_field="note", lookup_match="contains")
    imp = (await _upload(client, h, make_pdf(1), shop_id)).json()
    [order] = (await client.get(f"/imports/{imp['id']}", headers=h)).json()["orders"]
    assert order["state"] == "to_review"
    assert "non choisi" in order["reasons"][0]

    # Une fois les statuts choisis, le recalcul rend la commande prête.
    await client.post(f"/shops/{shop_id}/sync-states", headers=h)
    await client.patch(f"/shops/{shop_id}", json={"status_total_id": 7, "status_partial_id": 21}, headers=h)
    r = await client.post(f"/imports/{imp['id']}/decide", headers=h)
    assert r.status_code == 200
    assert r.json()["orders"][0]["state"] == "ready"


async def test_kept_articles_need_no_action_and_unfound_order_is_reviewed(client, seed, shop_server):
    use_extractor(FakeExtractor([
        page([ident("1000002", "Order ID", kind="shop_order_id")],
             [line(1, "A2021-M", "3662915515740", "G", "G")], total=42.50),
        page([ident("9999999", "Order ID", kind="shop_order_id")],
             [line(1, "ZZ", "4000000000001", "R", "R")]),
    ]))
    h = await login(client, "owner@galerie-a.fr")
    imp = (await _upload(client, h, make_pdf(2), await _configured_shop(client, h))).json()
    kept, unknown = (await client.get(f"/imports/{imp['id']}", headers=h)).json()["orders"]
    assert (kept["outcome"], kept["state"]) == ("none", "no_action")
    assert (unknown["outcome"], unknown["state"]) == ("total", "to_review")
    assert "introuvable" in unknown["reasons"][0]
