"""Connecteur WooCommerce (API REST wc/v3, clé client + secret en HTTP Basic).

Les statuts WooCommerce sont des codes (« processing », « refunded », ou des
statuts ajoutés par une extension) : on leur donne un numéro stable, calculé
à partir du code, pour qu'ils se rangent comme ceux de PrestaShop.
"""

import re
import zlib
from typing import Any

import httpx

from app.connectors.base import (
    ConnectionReport,
    ConnectorError,
    ExternalOrder,
    ExternalOrderDetail,
    ExternalOrderRow,
    ExternalOrderState,
    LookupConfig,
    LookupUnavailable,
    ShopConnector,
)
from app.core.network import shop_client_options
from app.models.shop import LookupMatch, LookupMode

_NUMBER_RE = re.compile(r"^[A-Za-z0-9._\-#]{1,64}$")
_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]{0,63}$")
_EAN_KEYS = ("global_unique_id", "_global_unique_id", "ean", "_ean", "gtin", "_gtin", "_alg_ean", "_wpm_gtin_code")

# Statuts de base de WooCommerce, pour les couleurs et les indicateurs.
_CORE = {
    "pending": ("#a0a0a0", False, False),
    "processing": ("#5b841b", True, False),
    "on-hold": ("#94660c", False, False),
    "completed": ("#2e4453", True, True),
    "cancelled": ("#777777", False, False),
    "refunded": ("#777777", True, False),
    "failed": ("#761919", False, False),
}


def normalize_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    for suffix in ("/wp-json/wc/v3", "/wp-json"):
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)]
    return url


def state_id(slug: str) -> int:
    """Numéro stable d'un statut WooCommerce, tiré de son code."""
    slug = slug.removeprefix("wc-")
    return zlib.crc32(slug.encode()) % 2_000_000_000 + 1000


class WooCommerceConnector(ShopConnector):
    def __init__(
        self,
        base_url: str,
        consumer_key: str,
        consumer_secret: str,
        *,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self._client = httpx.AsyncClient(
            base_url=self.base_url + "/wp-json/wc/v3",
            auth=(consumer_key, consumer_secret),
            timeout=timeout,
            **shop_client_options(transport),
            headers={"Accept": "application/json", "User-Agent": "SAH-IA-SAV/0.1"},
            follow_redirects=False,
        )
        self._states: dict[int, str] | None = None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, **kwargs) -> Any:
        try:
            r = await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException:
            raise ConnectorError("La boutique ne répond pas (délai dépassé).") from None
        except httpx.HTTPError:
            raise ConnectorError("Boutique injoignable : vérifiez l'adresse.") from None
        if r.status_code == 404 and method == "GET" and "/orders/" in path:
            return None
        if r.status_code == 401:
            raise ConnectorError("Accès refusé : clé client ou secret WooCommerce invalide.")
        if r.status_code == 403:
            raise ConnectorError(
                "Permission manquante : la clé WooCommerce doit être en « Lecture/Écriture »."
            )
        if r.status_code == 404:
            raise ConnectorError("API WooCommerce introuvable : adresse incorrecte ou API REST désactivée.")
        if r.is_redirect:
            raise ConnectorError("La boutique redirige l'appel (http → https ?) : utilisez l'adresse exacte.")
        if r.status_code >= 400:
            try:
                detail = str(r.json().get("message", ""))[:200]
            except (ValueError, AttributeError):
                detail = ""
            raise ConnectorError(
                f"La boutique a répondu une erreur {r.status_code}" + (f" : {detail}" if detail else ".")
            )
        try:
            return r.json()
        except ValueError:
            raise ConnectorError("La réponse n'est pas celle de l'API WooCommerce.") from None

    async def test_connection(self) -> ConnectionReport:
        checks: dict[str, bool] = {}
        errors: list[str] = []
        for name, path, params in (
            ("orders", "/orders", {"per_page": 1}),
            ("order_states", "/reports/orders/totals", None),
        ):
            try:
                await self._call("GET", path, params=params)
                checks[name] = True
            except ConnectorError as exc:
                checks[name] = False
                errors.append(str(exc))
        if all(checks.values()):
            return ConnectionReport(
                True,
                "Connexion réussie : statuts et commandes accessibles. "
                "La clé doit être en Lecture/Écriture pour changer les statuts.",
                checks,
            )
        return ConnectionReport(False, errors[0], checks)

    async def list_order_states(self) -> list[ExternalOrderState]:
        payload = await self._call("GET", "/reports/orders/totals")
        states = []
        for item in payload if isinstance(payload, list) else []:
            slug = str(item.get("slug") or "").removeprefix("wc-")
            if not slug:
                continue
            color, paid, shipped = _CORE.get(slug, (None, False, False))
            states.append(
                ExternalOrderState(
                    external_id=state_id(slug), name=str(item.get("name") or slug), color=color,
                    paid=paid, shipped=shipped, delivered=shipped, code=slug,
                )
            )
        self._states = {s.external_id: s.code for s in states}
        return sorted(states, key=lambda s: s.name.lower())

    async def find_orders(self, number: str, lookup: LookupConfig) -> list[ExternalOrder]:
        number = number.strip().lstrip("#")
        if not _NUMBER_RE.match(number):
            raise LookupUnavailable("Numéro invalide : lettres, chiffres, point, tiret ou souligné uniquement.")
        if lookup.mode == LookupMode.id:
            if not number.isdigit():
                return []
            order = await self._call("GET", f"/orders/{number}")
            return [_to_order(order, None)] if order else []

        if lookup.mode == LookupMode.field and not _FIELD_RE.match(lookup.field or ""):
            raise LookupUnavailable("Recherche non configurée : indiquez le champ de commande à utiliser.")
        found = await self._call("GET", "/orders", params={"search": number, "per_page": 20})
        orders = []
        for o in found if isinstance(found, list) else []:
            if lookup.mode == LookupMode.reference:
                value = str(o.get("number") or "")
                if value == number:
                    orders.append(_to_order(o, None, value))
                continue
            value = _field_value(o, lookup.field)
            if value is None:
                continue
            ok = number in value if lookup.match == LookupMatch.contains else value.strip() == number
            if ok:
                orders.append(_to_order(o, None, value))
        return orders[:10]

    async def get_order_detail(self, external_id: str) -> ExternalOrderDetail | None:
        if not str(external_id).isdigit():
            return None
        order = await self._call("GET", f"/orders/{external_id}")
        if not order:
            return None
        items = [i for i in order.get("line_items") or [] if isinstance(i, dict)]
        product_eans = await self._product_eans({i.get("product_id") for i in items if i.get("product_id")})
        rows = [
            ExternalOrderRow(
                reference=(i.get("sku") or None),
                ean=_meta_ean(i.get("meta_data")) or product_eans.get(i.get("product_id")),
                name=i.get("name") or None,
                quantity=int(i["quantity"]) if str(i.get("quantity", "")).isdigit() else None,
            )
            for i in items
        ]
        return ExternalOrderDetail(order=_to_order(order, None), rows=rows)

    async def _product_eans(self, ids: set) -> dict:
        if not ids:
            return {}
        try:
            products = await self._call(
                "GET", "/products", params={"include": ",".join(str(i) for i in sorted(ids)), "per_page": 100}
            )
        except ConnectorError:
            return {}  # les EAN sont un plus pour recouper, pas une obligation
        eans = {}
        for p in products if isinstance(products, list) else []:
            code = str(p.get("global_unique_id") or "").strip() or _meta_ean(p.get("meta_data"))
            if code:
                eans[p.get("id")] = code
        return eans

    async def get_order_state(self, external_id: str) -> int | None:
        if not str(external_id).isdigit():
            return None
        order = await self._call("GET", f"/orders/{external_id}", params={"_fields": "id,status"})
        return state_id(order["status"]) if order and order.get("status") else None

    async def set_order_state(self, external_id: str, state_id_: int, *, notify_customer: bool = False) -> str | None:
        """WooCommerce envoie lui-même les e-mails liés au statut, selon ses réglages."""
        if not str(external_id).isdigit():
            raise ConnectorError(f"Identifiant de commande invalide : {external_id}")
        if self._states is None:
            await self.list_order_states()
        slug = (self._states or {}).get(int(state_id_))
        if not slug:
            raise ConnectorError("Statut inconnu dans la boutique : réimportez les statuts.")
        await self._call("PUT", f"/orders/{external_id}", json={"status": slug})
        return None


def _field_value(order: dict, field: str) -> str | None:
    if field in order and not isinstance(order[field], (dict, list)):
        return str(order[field])
    for meta in order.get("meta_data") or []:
        if isinstance(meta, dict) and meta.get("key") == field:
            return str(meta.get("value"))
    return None


def _meta_ean(meta_data: Any) -> str | None:
    for meta in meta_data or []:
        if isinstance(meta, dict) and str(meta.get("key", "")).lower() in _EAN_KEYS:
            value = re.sub(r"\D", "", str(meta.get("value") or ""))
            if value:
                return value
    return None


def _to_order(o: dict, field: str | None, matched: str | None = None) -> ExternalOrder:
    status = o.get("status")
    customer = o.get("customer_id")
    return ExternalOrder(
        external_id=str(o.get("id")),
        reference=str(o.get("number")) if o.get("number") else None,
        current_state_id=state_id(status) if status else None,
        total_paid=str(o["total"]) if o.get("total") is not None else None,
        currency_id=o.get("currency") or None,
        customer_id=str(customer) if customer else None,
        date_add=o.get("date_created") or None,
        matched_value=matched,
    )
