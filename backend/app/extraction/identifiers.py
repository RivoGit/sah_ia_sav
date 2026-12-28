"""Classement des numéros lus sur une page (règles fixes, sans IA).

Les libellés imprimés sont peu fiables (« Kunden-Nr » au-dessus d'un ID de
commande, « Bestell-Nr » pour deux numéros différents…). On combine donc :
la forme du numéro, sa place sur la page, le libellé et l'avis de l'IA.
"""

import re
import unicodedata
from dataclasses import asdict, dataclass, field

from app.extraction.schema import Identifier, PageExtraction

# Types jamais cherchés dans la boutique.
NOT_SEARCHABLE = {"phone", "company_or_bank", "tracking_number"}

KIND_WEIGHT = {
    "marketplace_order_number": 0.9,
    "shop_order_reference": 0.85,
    "shop_order_id": 0.75,
    "customer_number": 0.4,
    "invoice_number": 0.35,
    "other": 0.3,
    "delivery_number": 0.2,
}
LOCATION_BONUS = {
    "order_table": 0.1,
    "header": 0.05,
    "body_text": 0.05,
    "line_item": -0.4,
    "footer": -0.3,
    "address": -0.5,
    "other": 0.0,
}
# Mots du libellé → type, dans les langues des marketplaces européennes. Le premier qui convient
# l'emporte : du plus précis au plus général. Sans accents (voir _plain).
LABEL_HINTS = [
    (("zalando", "marketplace"), "marketplace_order_number"),
    (("order id", "order-id", "bestell-id", "bestellungs-id", "id commande", "identifiant de commande", "id ordine",
      "id pedido", "id del pedido", "id zamowienia", "id bestelling", "bestel-id", "ordre-id", "tilaus-id",
      "id objednavky", "id comanda", "id encomenda"), "shop_order_id"),
    (("kunden", "client", "customer", "klant", "klient", "kunde", "kund", "asiakas", "zakaznik", "zakaznick",
      "ugyfel", "kupac", "stranka", "πελατ"), "customer_number"),
    (("lieferschein", "livraison", "delivery", "consegna", "albaran", "entrega", "pakbon", "levering", "dostaw",
      "folgeseddel", "foljesedel", "lahete", "dodaci", "livrare"), "delivery_number"),
    (("rechnung", "facture", "invoice", "factuur", "fattura", "factura", "fatura", "faktur", "lasku", "szamla"),
     "invoice_number"),
    (("ref", "riferimento", "viite"), "shop_order_reference"),
    (("bestellnummer", "bestell-nr", "bestelnummer", "numero de commande", "n° commande", "order number", "order no",
      "numero d'ordine", "numero ordine", "numero de pedido", "numero do pedido", "numero da encomenda",
      "numer zamowienia", "nr zamowienia", "ordernummer", "ordrenummer", "tilausnumero", "cislo objednavky",
      "numar comanda", "rendelesszam", "broj narudzbe", "stevilka narocila", "αριθμοσ παραγγελιασ"),
     "marketplace_order_number"),
]
# Un numéro court (boutique récente) n'est gardé que dans l'en-tête ou le tableau de commande.
ORDER_ZONES = {"order_table", "header"}


@dataclass
class Candidate:
    value: str
    kind: str
    signature: str
    score: float
    labels: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _plain(text: str) -> str:
    """Minuscules sans accents ; les alphabets grec et cyrillique sont gardés."""
    text = unicodedata.normalize("NFKD", (text or "").lower().replace("’", "'"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.translate(str.maketrans({"ł": "l", "ø": "o", "æ": "ae", "ß": "ss", "đ": "d", "ς": "σ"})).strip()


def normalize_value(value: str) -> str:
    value = (value or "").strip().upper()
    value = re.sub(r"^(#|N°|NO\.?|NR\.?)\s*", "", value)
    return re.sub(r"[\s.]", "", value)


def format_signature(value: str) -> str:
    """Forme du numéro : D = chiffres, A = lettres, X = mélange, suivi de la longueur."""
    if value.isdigit():
        return f"D{len(value)}"
    if value.isalpha():
        return f"A{len(value)}"
    return f"X{len(value)}"


def kind_from_format(value: str) -> tuple[str | None, str]:
    """Type déduit de la seule forme du numéro, et l'explication."""
    if re.fullmatch(r"\d{13,16}", value):
        return "marketplace_order_number", "13 à 16 chiffres : numéro de marketplace"
    if re.fullmatch(r"[A-Z]{9}", value):
        return "shop_order_reference", "9 lettres : référence de commande PrestaShop"
    if re.fullmatch(r"0\d{9}", value):
        return "phone", "10 chiffres commençant par 0 : téléphone"
    if re.fullmatch(r"LI\d{5,}", value):
        return "delivery_number", "« LI » + chiffres : numéro de bon de livraison"
    if re.fullmatch(r"\d{5,8}", value):
        return "shop_order_id", "5 à 8 chiffres : identifiant de commande probable"
    return None, ""


def kind_from_label(label: str) -> str | None:
    text = _plain(label)
    if not text or text in {"-", "—"}:
        return None
    for words, kind in LABEL_HINTS:
        if any(w in text for w in words):
            return kind
    return None


def _is_order_id(ident: Identifier) -> bool:
    value = normalize_value(ident.value)
    if ident.location == "address" or not value.isdigit():
        return False
    return ident.kind_guess == "shop_order_id" or kind_from_format(value)[0] == "shop_order_id"


def rank_candidates(extraction: PageExtraction) -> list[Candidate]:
    # Les bons impriment souvent l'ID de commande sous « Kunden-Nr » ou « Numero cliente ». Sans autre
    # ID sur la page, ce numéro est donc cherché comme ID ; la boutique dira s'il correspond.
    has_order_id = any(_is_order_id(i) for i in extraction.identifiers)
    line_eans = {re.sub(r"\D", "", ln.ean or "") for ln in extraction.lines if ln.ean}
    by_value: dict[str, Candidate] = {}

    for ident in extraction.identifiers:
        value = normalize_value(ident.value)
        fmt_kind, fmt_reason = kind_from_format(value)
        if re.fullmatch(r"\d{1,4}", value) and ident.location in ORDER_ZONES:
            if ident.kind_guess == "shop_order_id":
                fmt_kind = "shop_order_id"
            elif not has_order_id and ident.kind_guess in {"customer_number", "marketplace_order_number", "other"}:
                fmt_kind, fmt_reason = "shop_order_id", "numéro court du tableau de commande : essayé comme ID"
        if not value or (len(value) < 4 and fmt_kind != "shop_order_id") or value in line_eans:
            continue
        label_kind = kind_from_label(ident.label)
        llm_kind = ident.kind_guess

        # La forme du numéro l'emporte quand elle est nette ; sinon l'avis de l'IA.
        # Si l'IA ne sait pas, le libellé imprimé décide, dans toutes les langues connues.
        kind = fmt_kind or (label_kind if llm_kind == "other" and label_kind else llm_kind)
        if kind in NOT_SEARCHABLE or llm_kind in {"phone", "company_or_bank"}:
            continue
        if ident.location == "address":
            continue

        reasons = [fmt_reason] if fmt_reason else []
        score = KIND_WEIGHT.get(kind, 0.3) + LOCATION_BONUS.get(ident.location, 0.0)
        if llm_kind == kind:
            score += 0.1
            reasons.append("l'IA est du même avis")
        if label_kind == kind:
            score += 0.05
            reasons.append(f"libellé « {ident.label} » cohérent")
        score *= 0.5 + 0.5 * ident.confidence
        score = round(max(score, 0.01), 3)

        existing = by_value.get(value)
        if existing is None:
            by_value[value] = Candidate(
                value=value,
                kind=kind,
                signature=f"{kind}:{format_signature(value)}",
                score=score,
                labels=[ident.label] if ident.label else [],
                locations=[ident.location],
                reasons=reasons,
            )
        else:
            # Un même numéro vu plusieurs fois : on garde le meilleur score.
            if ident.label and ident.label not in existing.labels:
                existing.labels.append(ident.label)
            if ident.location not in existing.locations:
                existing.locations.append(ident.location)
            if score > existing.score:
                existing.score, existing.kind, existing.reasons = score, kind, reasons
                existing.signature = f"{kind}:{format_signature(value)}"

    return sorted(by_value.values(), key=lambda c: c.score, reverse=True)
