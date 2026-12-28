import unicodedata

from app.models.shop import ShopOrderState


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return text.lower()


def suggest_statuses(states: list[ShopOrderState]) -> tuple[int | None, int | None]:
    """Propose les statuts « remboursement total » et « partiel » d'après leur nom."""
    total = partial = None
    for st in states:
        name = _norm(st.name)
        refund = "rembours" in name or "refund" in name or "erstatt" in name
        if not refund:
            continue
        if "partiel" in name or "partial" in name or "teil" in name:
            partial = partial or st.external_id
        else:
            total = total or st.external_id
    return total, partial
