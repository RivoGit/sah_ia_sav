"""Retrouver la commande dans la boutique à partir des numéros candidats.

Plusieurs méthodes de recherche sont essayées (ID, référence, champ
marketplace), dans un ordre qui tient compte du score de chaque numéro, du
réglage de la boutique et de ce qui a déjà marché (apprentissage). Une
commande n'est « confirmée » que si elle est unique ET qu'un élément du bon
la recoupe (EAN d'un article, référence d'article, total payé).
"""

import re
from dataclasses import asdict, dataclass, field

from app.connectors.base import (
    ConnectorError,
    ExternalOrder,
    ExternalOrderDetail,
    LookupConfig,
    LookupUnavailable,
    ShopConnector,
)
from app.extraction.identifiers import Candidate, kind_from_format, normalize_value
from app.extraction.schema import PageExtraction
from app.models.imports import MatchStatus
from app.models.shop import LookupMatch, LookupMode, Platform, Shop

MAX_CALLS = 12
MIN_CONTAINS = 5  # « le champ contient 4 » trouverait n'importe quelle commande

# Où chercher le numéro marketplace quand la boutique n'a pas indiqué de champ.
DEFAULT_FIELDS = {
    Platform.prestashop: ["field:note:contains"],
    Platform.woocommerce: ["field:_zalando_order_id:exact", "field:customer_note:contains"],
    Platform.shopify: ["field:note:contains", "field:tags:contains"],
}

# Association naturelle forme du numéro → méthode de recherche.
NATURAL = {
    "shop_order_reference": "reference",
    "shop_order_id": "id",
    "marketplace_order_number": "field",
}


@dataclass
class Attempt:
    value: str
    strategy: str
    found: int = 0
    order_id: str | None = None
    outcome: str = "none"  # none | several | confirmed | probable | mismatch | error
    evidence: list[str] = field(default_factory=list)


@dataclass
class Resolution:
    status: MatchStatus
    order: ExternalOrder | None = None
    candidate: Candidate | None = None
    strategy: str | None = None
    evidence: list[str] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    message: str = ""
    detail: ExternalOrderDetail | None = None  # commande et ses lignes, pour la décision

    def details(self) -> dict:
        return {
            "order": order_snapshot(self.detail, self.order),
            "value": self.candidate.value if self.candidate else None,
            "signature": self.candidate.signature if self.candidate else None,
            "strategy": self.strategy,
            "evidence": self.evidence,
            "message": self.message,
            "attempts": [asdict(a) for a in self.attempts],
        }


def order_snapshot(detail: ExternalOrderDetail | None, order: ExternalOrder | None) -> dict | None:
    """Ce que l'on garde de la commande trouvée : statut actuel, total, articles."""
    base = detail.order if detail else order
    if base is None:
        return None
    return {
        "external_id": base.external_id,
        "reference": base.reference,
        "current_state_id": base.current_state_id,
        "total_paid": base.total_paid,
        "rows": [asdict(r) for r in detail.rows] if detail else None,
    }


def shop_strategies(shop: Shop) -> list[str]:
    """Toujours les trois méthodes : ID, référence et numéro marketplace."""
    if shop.lookup_field:
        return ["id", "reference", f"field:{shop.lookup_field}:{shop.lookup_match.value}"]
    return ["id", "reference", *DEFAULT_FIELDS.get(shop.platform, [])]


def too_short(value: str, strategy: str) -> bool:
    return strategy.endswith(":contains") and len(value) < MIN_CONTAINS


@dataclass
class Search:
    """Recherche d'un seul numéro (saisi à la main) avec toutes les méthodes."""

    found: dict[str, tuple[ExternalOrder, str]] = field(default_factory=dict)
    attempts: list[dict] = field(default_factory=list)


async def search_number(value: str, shop: Shop, connector: ShopConnector) -> Search:
    result = Search()
    last: LookupUnavailable | None = None
    answered = False
    for strategy in shop_strategies(shop):
        if too_short(value, strategy):
            continue
        try:
            orders = await connector.find_orders(value, to_lookup(strategy))
        except LookupUnavailable as exc:
            last = exc
            result.attempts.append({"strategy": strategy, "found": 0, "error": str(exc)})
            continue
        answered = True
        result.attempts.append({"strategy": strategy, "found": len(orders), "error": None})
        for order in orders:
            result.found.setdefault(order.external_id, (order, strategy))
    if last and not answered:  # aucune méthode n'accepte ce numéro
        raise last
    return result


def preferred_strategy(shop: Shop) -> str:
    if shop.lookup_mode == LookupMode.field and shop.lookup_field:
        return f"field:{shop.lookup_field}:{shop.lookup_match.value}"
    return shop.lookup_mode.value


def to_lookup(strategy: str) -> LookupConfig:
    if strategy.startswith("field:"):
        _, name, match = strategy.split(":", 2)
        return LookupConfig(LookupMode.field, name, LookupMatch(match))
    return LookupConfig(LookupMode(strategy))


def compatible(candidate: Candidate, strategy: str, platform: Platform = Platform.prestashop) -> bool:
    value = candidate.value
    if platform == Platform.shopify:
        # Identifiant interne très long ; le numéro imprimé (#1001) est le « nom » de la commande.
        if strategy == "id":
            return value.isdigit() and 10 <= len(value) <= 20
        if strategy == "reference":
            return bool(re.fullmatch(r"#?[A-Za-z0-9\-]{1,32}", value))
    elif platform == Platform.woocommerce:
        # Le numéro de commande WooCommerce est en général l'identifiant lui-même.
        if strategy == "id":
            return value.isdigit() and len(value) <= 12
        if strategy == "reference":
            return bool(re.fullmatch(r"#?[A-Za-z0-9\-]{1,32}", value))
    if strategy == "id":
        return value.isdigit() and len(value) <= 10
    if strategy == "reference":
        return bool(re.fullmatch(r"[A-Z0-9_\-]{4,32}", value))
    return not too_short(value, strategy)  # champ marketplace : tout numéro peut y figurer


def plan_attempts(
    candidates: list[Candidate], shop: Shop, hints: dict[tuple[str, str], int]
) -> list[tuple[Candidate, str]]:
    preferred = preferred_strategy(shop)
    scored = []
    for cand in candidates:
        for strategy in shop_strategies(shop):
            if not compatible(cand, strategy, shop.platform):
                continue
            priority = cand.score
            learned = hints.get((cand.signature, strategy), 0)
            if learned:
                priority += 0.4 + 0.1 * min(learned, 5)
            if strategy == preferred:
                priority += 0.15
            if NATURAL.get(cand.kind) == strategy.split(":")[0]:
                priority += 0.2
            if strategy == "reference" and cand.value.isdigit() and shop.platform == Platform.prestashop:
                priority -= 0.3  # référence tout en chiffres : rare, donc essayée après le reste
            scored.append((priority, cand, strategy))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [(c, s) for _, c, s in scored[:MAX_CALLS]]


def valid_ean(code: str) -> bool:
    """Clé de contrôle GTIN (EAN-8, UPC-12, EAN-13, GTIN-14)."""
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in code]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits[:-1])))
    return (10 - total % 10) % 10 == digits[-1]


def _digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def _plain_ref(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def cross_check(detail: ExternalOrderDetail, page: PageExtraction) -> tuple[str, list[str]]:
    """Compare la commande trouvée avec le bon : confirmed, probable ou mismatch."""
    evidence: list[str] = []
    conflicts: list[str] = []

    page_eans = {_digits(ln.ean) for ln in page.lines if len(_digits(ln.ean)) >= 8}
    order_eans = {_digits(r.ean) for r in detail.rows if len(_digits(r.ean)) >= 8}
    if page_eans and order_eans:
        common = page_eans & order_eans
        # EAN lu en partie (cellule sur deux lignes) : le début doit correspondre.
        partial = {
            p for p in page_eans - common
            if len(p) >= 9 and not valid_ean(p) and any(o.startswith(p) for o in order_eans)
        }
        if common:
            evidence.append(f"EAN des articles : {len(common)}/{len(page_eans)} identiques")
        elif partial:
            evidence.append(f"début d'EAN identique ({len(partial)} article(s))")
        else:
            conflicts.append("aucun EAN commun")

    order_refs = {_plain_ref(r.reference) for r in detail.rows if len(_plain_ref(r.reference)) >= 4}
    page_refs = {_plain_ref(ln.article_ref) for ln in page.lines if len(_plain_ref(ln.article_ref)) >= 4}
    if order_refs and page_refs:
        if any(o in p or p in o for o in order_refs for p in page_refs):
            evidence.append("référence d'article identique")

    if page.total_amount is not None and detail.order.total_paid:
        try:
            gap = abs(float(detail.order.total_paid) - page.total_amount)
        except ValueError:
            gap = None
        if gap is not None and gap <= 0.05:
            evidence.append(f"total payé identique ({page.total_amount:.2f})")
        elif gap is not None:
            conflicts.append("total différent")

    # Référence de la boutique imprimée sur le bon (9 lettres), autre que celle de la commande.
    printed = {normalize_value(i.value) for i in page.identifiers}
    printed = {v for v in printed if kind_from_format(v)[0] == "shop_order_reference"}
    reference = normalize_value(detail.order.reference or "")
    if printed and kind_from_format(reference)[0] == "shop_order_reference" and reference not in printed:
        conflicts.append("référence de commande différente")
        # Un total identique peut être un hasard : il ne suffit plus.
        evidence = [e for e in evidence if not e.startswith("total payé")]

    if evidence:
        return "confirmed", evidence
    if "aucun EAN commun" in conflicts:
        return "mismatch", conflicts
    return "probable", conflicts


async def resolve(
    page: PageExtraction,
    candidates: list[Candidate],
    shop: Shop,
    connector: ShopConnector,
    hints: dict[tuple[str, str], int],
) -> Resolution:
    attempts: list[Attempt] = []
    details: dict[str, ExternalOrderDetail | None] = {}
    probable: dict[str, tuple[Candidate, str, ExternalOrder, set[str]]] = {}
    several = False

    for cand, strategy in plan_attempts(candidates, shop, hints):
        attempt = Attempt(value=cand.value, strategy=strategy)
        attempts.append(attempt)
        try:
            found = await connector.find_orders(cand.value, to_lookup(strategy))
        except LookupUnavailable as exc:
            attempt.outcome = "error"
            attempt.evidence = [str(exc)]
            continue
        except ConnectorError as exc:
            attempt.outcome = "error"
            attempt.evidence = [str(exc)]
            return Resolution(MatchStatus.error, attempts=attempts, message=str(exc))

        attempt.found = len(found)
        if not found:
            continue
        if len(found) > 1:
            attempt.outcome = "several"
            several = True
            continue

        order = found[0]
        attempt.order_id = order.external_id
        if order.external_id not in details:
            details[order.external_id] = await connector.get_order_detail(order.external_id)
        detail = details[order.external_id]
        if detail is None:
            outcome, evidence = "probable", []
        else:
            outcome, evidence = cross_check(detail, page)
        attempt.outcome, attempt.evidence = outcome, evidence

        if outcome == "confirmed":
            return Resolution(
                MatchStatus.confirmed, order=detail.order if detail else order, candidate=cand,
                strategy=strategy, evidence=evidence, attempts=attempts,
                message="Commande confirmée.", detail=detail,
            )
        if outcome == "probable":
            entry = probable.setdefault(order.external_id, (cand, strategy, order, set()))
            entry[3].add(cand.value)
            if len(entry[3]) >= 2:  # deux numéros différents mènent à la même commande
                return Resolution(
                    MatchStatus.confirmed, order=order, candidate=entry[0], strategy=entry[1],
                    evidence=[f"{len(entry[3])} numéros du bon mènent à cette commande"],
                    attempts=attempts, message="Commande confirmée par deux numéros.",
                    detail=details.get(order.external_id),
                )

    if len(probable) == 1:
        cand, strategy, order, _ = next(iter(probable.values()))
        return Resolution(
            MatchStatus.probable, order=order, candidate=cand, strategy=strategy, attempts=attempts,
            evidence=next((a.evidence for a in attempts if a.order_id == order.external_id), []),
            message="Une seule commande trouvée, mais rien sur le bon ne permet de la recouper.",
            detail=details.get(order.external_id),
        )
    if len(probable) > 1 or several:
        return Resolution(
            MatchStatus.ambiguous, attempts=attempts,
            message="Plusieurs commandes possibles : à choisir lors de la revue.",
        )
    if not candidates:
        message = "Aucun numéro de commande lisible sur la page."
    elif any(a.outcome == "mismatch" for a in attempts):
        message = "Une commande a été trouvée mais ses articles ne correspondent pas au bon."
    else:
        message = "Aucun numéro du bon ne correspond à une commande de la boutique."
    return Resolution(MatchStatus.not_found, attempts=attempts, message=message)
