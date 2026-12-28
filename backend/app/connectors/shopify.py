"""Connecteur Shopify (API Admin GraphQL, jeton d'une application personnalisée).

Shopify n'a pas de statut de commande personnalisable : l'action finale est
une étiquette posée sur la commande (« SAV-Remboursement-total » ou
« SAV-Remboursement-partiel »), que l'équipe peut filtrer dans Shopify. Les
étiquettes sont présentées comme des statuts pour que le reste de
l'application fonctionne à l'identique.
"""

import re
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

TAG_TOTAL = "SAV-Remboursement-total"
TAG_PARTIAL = "SAV-Remboursement-partiel"
NO_TAG, TOTAL, PARTIAL = 1, 2, 3
STATES = [
    ExternalOrderState(NO_TAG, "Sans étiquette SAV", "#a0a0a0", paid=True),
    ExternalOrderState(TOTAL, f"Étiquette « {TAG_TOTAL} »", "#ec2e15", paid=True, code=TAG_TOTAL),
    ExternalOrderState(PARTIAL, f"Étiquette « {TAG_PARTIAL} »", "#ff9900", paid=True, code=TAG_PARTIAL),
]
_TAGS = {TOTAL: TAG_TOTAL, PARTIAL: TAG_PARTIAL}
_NUMBER_RE = re.compile(r"^[A-Za-z0-9._\-#]{1,64}$")
REQUIRED_SCOPES = ("read_orders", "write_orders")

_ORDER_FIELDS = """
  id legacyResourceId name tags note createdAt
  customAttributes { key value }
  totalPriceSet { shopMoney { amount currencyCode } }
  customer { legacyResourceId }
"""


def normalize_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if "/admin" in url:
        url = url[: url.index("/admin")]
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    return url


def tag_state(tags: list[str]) -> int:
    if TAG_TOTAL in tags:
        return TOTAL
    if TAG_PARTIAL in tags:
        return PARTIAL
    return NO_TAG


class ShopifyConnector(ShopConnector):
    def __init__(
        self,
        base_url: str,
        access_token: str,
        *,
        api_version: str = "2026-10",
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self._client = httpx.AsyncClient(
            base_url=f"{self.base_url}/admin/api/{api_version}",
            timeout=timeout,
            **shop_client_options(transport),
            headers={
                "X-Shopify-Access-Token": access_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "SAH-IA-SAV/0.1",
            },
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _gql(self, query: str, variables: dict | None = None) -> dict:
        try:
            r = await self._client.post("/graphql.json", json={"query": query, "variables": variables or {}})
        except httpx.TimeoutException:
            raise ConnectorError("La boutique ne répond pas (délai dépassé).") from None
        except httpx.HTTPError:
            raise ConnectorError("Boutique injoignable : vérifiez l'adresse.") from None
        if r.status_code == 401:
            raise ConnectorError("Accès refusé : jeton d'accès Shopify invalide.")
        if r.status_code == 403:
            raise ConnectorError("Permission manquante : le jeton doit avoir read_orders et write_orders.")
        if r.status_code == 404:
            raise ConnectorError("API Shopify introuvable : adresse (xxx.myshopify.com) ou version incorrecte.")
        if r.is_redirect:
            raise ConnectorError("La boutique redirige l'appel : utilisez l'adresse xxx.myshopify.com.")
        if r.status_code >= 400:
            raise ConnectorError(f"Shopify a répondu une erreur {r.status_code}.")
        try:
            payload = r.json()
        except ValueError:
            raise ConnectorError("La réponse n'est pas celle de l'API Shopify.") from None
        errors = payload.get("errors")
        if errors:
            message = errors[0].get("message") if isinstance(errors, list) and errors else str(errors)
            if "access" in str(message).lower() and "denied" in str(message).lower():
                raise ConnectorError("Permission manquante : le jeton doit avoir read_orders et write_orders.")
            raise ConnectorError(f"Erreur Shopify : {str(message)[:200]}")
        return payload.get("data") or {}

    async def test_connection(self) -> ConnectionReport:
        try:
            data = await self._gql(
                "{ shop { name } appInstallation { accessScopes { handle } } orders(first: 1) { nodes { id } } }"
            )
        except ConnectorError as exc:
            return ConnectionReport(False, str(exc), {"orders": False, "write_orders": False})
        scopes = {s.get("handle") for s in ((data.get("appInstallation") or {}).get("accessScopes") or [])}
        checks = {scope: scope in scopes for scope in REQUIRED_SCOPES}
        if all(checks.values()):
            name = (data.get("shop") or {}).get("name") or "Shopify"
            return ConnectionReport(True, f"Connexion réussie à « {name} » : commandes accessibles.", checks)
        missing = ", ".join(k for k, ok in checks.items() if not ok)
        return ConnectionReport(False, f"Permission manquante sur le jeton : {missing}.", checks)

    async def list_order_states(self) -> list[ExternalOrderState]:
        return list(STATES)

    async def find_orders(self, number: str, lookup: LookupConfig) -> list[ExternalOrder]:
        number = number.strip()
        if not _NUMBER_RE.match(number):
            raise LookupUnavailable("Numéro invalide : lettres, chiffres, point, tiret ou souligné uniquement.")
        bare = number.lstrip("#")
        if lookup.mode == LookupMode.id:
            if not bare.isdigit():
                return []
            data = await self._gql(
                f"query($id: ID!) {{ order(id: $id) {{ {_ORDER_FIELDS} }} }}",
                {"id": f"gid://shopify/Order/{bare}"},
            )
            order = data.get("order")
            return [_to_order(order)] if order else []

        if lookup.mode == LookupMode.reference:
            search = f"name:#{bare} OR name:{bare}"
        else:
            if not lookup.field:
                raise LookupUnavailable("Recherche non configurée : indiquez le champ de commande à utiliser.")
            search = f"tag:{bare}" if lookup.field == "tags" else bare
        data = await self._gql(
            f"query($q: String!) {{ orders(first: 20, query: $q) {{ nodes {{ {_ORDER_FIELDS} }} }} }}",
            {"q": search},
        )
        orders = []
        for o in (data.get("orders") or {}).get("nodes") or []:
            if lookup.mode == LookupMode.reference:
                if str(o.get("name") or "").lstrip("#") == bare:
                    orders.append(_to_order(o, o.get("name")))
                continue
            value = _field_value(o, lookup.field)
            if value is None:
                continue
            ok = bare in value if lookup.match == LookupMatch.contains else value.strip() == bare
            if ok:
                orders.append(_to_order(o, value))
        return orders[:10]

    async def get_order_detail(self, external_id: str) -> ExternalOrderDetail | None:
        if not str(external_id).isdigit():
            return None
        data = await self._gql(
            f"""query($id: ID!) {{ order(id: $id) {{ {_ORDER_FIELDS}
                lineItems(first: 100) {{ nodes {{ sku name quantity variant {{ barcode }} }} }} }} }}""",
            {"id": f"gid://shopify/Order/{external_id}"},
        )
        order = data.get("order")
        if not order:
            return None
        rows = [
            ExternalOrderRow(
                reference=i.get("sku") or None,
                ean=(str((i.get("variant") or {}).get("barcode") or "").strip() or None),
                name=i.get("name") or None,
                quantity=i.get("quantity") if isinstance(i.get("quantity"), int) else None,
            )
            for i in (order.get("lineItems") or {}).get("nodes") or []
        ]
        return ExternalOrderDetail(order=_to_order(order), rows=rows)

    async def get_order_state(self, external_id: str) -> int | None:
        if not str(external_id).isdigit():
            return None
        data = await self._gql(
            "query($id: ID!) { order(id: $id) { id tags } }", {"id": f"gid://shopify/Order/{external_id}"}
        )
        order = data.get("order")
        return tag_state(order.get("tags") or []) if order else None

    async def set_order_state(self, external_id: str, state_id: int, *, notify_customer: bool = False) -> str | None:
        """Pose l'étiquette SAV voulue et retire l'autre (aucun e-mail n'est envoyé au client)."""
        if not str(external_id).isdigit():
            raise ConnectorError(f"Identifiant de commande invalide : {external_id}")
        gid = f"gid://shopify/Order/{external_id}"
        target = _TAGS.get(int(state_id))
        others = [t for s, t in _TAGS.items() if s != int(state_id)]
        if int(state_id) not in (NO_TAG, TOTAL, PARTIAL):
            raise ConnectorError("Statut inconnu dans la boutique : réimportez les statuts.")
        data = await self._gql(
            """mutation($id: ID!, $tags: [String!]!) {
                 tagsRemove(id: $id, tags: $tags) { userErrors { message } } }""",
            {"id": gid, "tags": others},
        )
        _user_errors(data, "tagsRemove")
        if target:
            data = await self._gql(
                """mutation($id: ID!, $tags: [String!]!) {
                     tagsAdd(id: $id, tags: $tags) { userErrors { message } } }""",
                {"id": gid, "tags": [target]},
            )
            _user_errors(data, "tagsAdd")
        return None


def _user_errors(data: dict, key: str) -> None:
    errors = (data.get(key) or {}).get("userErrors") or []
    if errors:
        raise ConnectorError(f"Shopify a refusé la modification : {errors[0].get('message', '')[:200]}")


def _field_value(order: dict, field: str) -> str | None:
    if field == "tags":
        return " ".join(order.get("tags") or [])
    if field == "note":
        return order.get("note")
    for attr in order.get("customAttributes") or []:
        if isinstance(attr, dict) and attr.get("key") == field:
            return str(attr.get("value"))
    return None


def _to_order(o: dict, matched: Any = None) -> ExternalOrder:
    money = ((o.get("totalPriceSet") or {}).get("shopMoney")) or {}
    customer = (o.get("customer") or {}).get("legacyResourceId")
    return ExternalOrder(
        external_id=str(o.get("legacyResourceId") or str(o.get("id", "")).rsplit("/", 1)[-1]),
        reference=o.get("name") or None,
        current_state_id=tag_state(o.get("tags") or []),
        total_paid=str(money["amount"]) if money.get("amount") is not None else None,
        currency_id=money.get("currencyCode"),
        customer_id=str(customer) if customer else None,
        date_add=o.get("createdAt") or None,
        matched_value=str(matched) if matched is not None else None,
    )
