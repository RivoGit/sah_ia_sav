from app.core.i18n import parse_accept_language, translate, translate_payload
from tests.conftest import login


def test_accept_language():
    assert parse_accept_language(None) == "fr"
    assert parse_accept_language("fr-FR,fr;q=0.9,en;q=0.8") == "fr"
    assert parse_accept_language("en-GB,en;q=0.9") == "en"
    assert parse_accept_language("de") == "fr"


def test_translate_exact_and_patterns():
    assert translate("Boutique introuvable", "en") == "Shop not found"
    assert translate("Boutique introuvable", "fr") == "Boutique introuvable"
    # Variables gardées, et traduites quand elles sont elles-mêmes connues.
    assert translate("Aucune commande ne correspond à « 1234 ».", "en") == "No order matches “1234”."
    assert (
        translate("Échec : Boutique injoignable : vérifiez l'adresse.", "en")
        == "Failed: Shop unreachable: check the address."
    )
    assert (
        translate("2 ligne(s) incertaine(s) : la décision peut être total ou partiel.", "en")
        == "2 uncertain line(s): the decision could be full or partial."
    )
    # Texte inconnu (saisi par un utilisateur) : rendu tel quel.
    assert translate("Geste commercial", "en") == "Geste commercial"
    # Variable numérique : « Statut perso » (nom de statut d'une boutique) n'est pas traduit.
    assert translate("Statut 12", "en") == "Status 12"
    assert translate("Statut perso", "en") == "Statut perso"


def test_payload_translates_messages_only():
    payload = {
        "name": "Boutique introuvable",  # nom saisi par l'utilisateur : intact
        "reasons": ["Commande confirmée.", "texte libre"],
        "plan": {"name": "Essai", "pages_per_month": None, "description": "Volumes et limites sur mesure, sur devis."},
    }
    out = translate_payload(payload)
    assert out["name"] == "Boutique introuvable"
    assert out["reasons"] == ["Order confirmed.", "texte libre"]
    assert out["plan"]["name"] == "Trial"
    assert out["plan"]["description"] == "Custom volumes and limits, on quote."


async def test_error_messages_follow_accept_language(client, seed):
    bad = {"email": "owner@galerie-a.fr", "password": "faux"}
    r = await client.post("/auth/login", json=bad)
    assert r.json()["detail"] == "E-mail ou mot de passe incorrect"
    r = await client.post("/auth/login", json=bad, headers={"Accept-Language": "en"})
    assert r.status_code == 401
    assert r.json()["detail"] == "Incorrect email or password"
    assert int(r.headers["content-length"]) == len(r.content)

    headers = await login(client, "owner@galerie-a.fr")
    r = await client.get("/billing", headers={**headers, "Accept-Language": "en-US"})
    assert r.status_code == 200
    plans = {p["code"]: p for p in r.json()["plans"]}
    assert plans["trial"]["name"] == "Trial"
    assert plans["pro"]["description"] == "For customer service teams with several shops."
    # Les données de l'organisation ne sont pas traduites.
    me = (await client.get("/auth/me", headers={**headers, "Accept-Language": "en"})).json()
    assert me["tenant"]["name"] == "Galerie A"
