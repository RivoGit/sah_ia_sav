"""Connecteur PrestaShop (webservice /api, sortie JSON).

La clé est envoyée en authentification HTTP Basic (jamais dans l'URL, pour
qu'elle n'apparaisse pas dans les journaux des serveurs).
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

# Caractères autorisés dans un numéro recherché : les crochets, % et | ont un
# sens dans les filtres PrestaShop et sont donc refusés.
_NUMBER_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_ORDER_FIELDS = ["id", "reference", "current_state", "total_paid", "id_currency", "id_customer", "date_add"]


def normalize_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if url.lower().endswith("/api"):
        url = url[:-4]
    return url


def _flag(value: Any) -> bool:
    return str(value).strip() in {"1", "true", "True"}


def _localized(value: Any) -> str:
    """Les champs traduits arrivent soit en texte, soit en liste [{id, value}]."""
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and str(item.get("value", "")).strip():
                return str(item["value"]).strip()
        return ""
    return str(value or "").strip()


class PrestaShopConnector(ShopConnector):
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self._client = httpx.AsyncClient(
            base_url=self.base_url + "/api",
            auth=(api_key, ""),
            timeout=timeout,
            **shop_client_options(transport),
            headers={"Accept": "application/json", "User-Agent": "SAH-IA-SAV/0.1"},
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _transport_error(exc: httpx.HTTPError) -> ConnectorError:
        if isinstance(exc, httpx.TimeoutException):
            return ConnectorError("La boutique ne répond pas (délai dépassé).")
        return ConnectorError("Boutique injoignable : vérifiez l'adresse.")

    @staticmethod
    def _check(r: httpx.Response, path: str) -> None:
        if r.status_code == 401:
            raise ConnectorError(
                f"Accès refusé à « {path.strip('/')} » : clé API invalide ou permission manquante."
            )
        if r.status_code in (403, 405):
            raise ConnectorError(f"Permission manquante sur « {path.strip('/')} » pour cette clé API.")
        if r.status_code == 404:
            raise ConnectorError("Webservice introuvable : adresse incorrecte ou webservice désactivé.")
        if r.is_redirect:
            raise ConnectorError(
                "La boutique redirige l'appel (http → https ?) : utilisez l'adresse exacte."
            )
        if r.status_code >= 400:
            detail = ""
            try:
                errors = r.json().get("errors") or []
                detail = str(errors[0].get("message", ""))[:200] if errors else ""
            except (ValueError, AttributeError, IndexError):
                pass
            # 400 : le champ demandé n'existe pas dans cette version de PrestaShop.
            error = LookupUnavailable if r.status_code == 400 else ConnectorError
            raise error(
                f"La boutique a répondu une erreur {r.status_code}" + (f" : {detail}" if detail else ".")
            )

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        query = {"output_format": "JSON", **(params or {})}
        try:
            r = await self._client.get(path, params=query)
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from None
        self._check(r, path)
        try:
            return r.json()
        except ValueError:
            raise ConnectorError("La réponse n'est pas celle d'un webservice PrestaShop.") from None

    @staticmethod
    def _items(payload: Any, key: str) -> list[dict]:
        # Sans résultat, PrestaShop renvoie [] au lieu de {"orders": []}.
        if isinstance(payload, dict):
            items = payload.get(key, [])
            return items if isinstance(items, list) else [items]
        return []

    async def test_connection(self) -> ConnectionReport:
        checks: dict[str, bool] = {}
        errors: list[str] = []
        for resource in ("order_states", "orders", "order_histories"):
            try:
                await self._get(f"/{resource}", {"display": "[id]", "limit": "1"})
                checks[resource] = True
            except ConnectorError as exc:
                checks[resource] = False
                errors.append(str(exc))
        if all(checks.values()):
            return ConnectionReport(True, "Connexion réussie : statuts et commandes accessibles.", checks)
        return ConnectionReport(False, errors[0], checks)

    async def list_order_states(self) -> list[ExternalOrderState]:
        payload = await self._get("/order_states", {"display": "full"})
        states = []
        for s in self._items(payload, "order_states"):
            if _flag(s.get("deleted")):
                continue
            states.append(
                ExternalOrderState(
                    external_id=int(s["id"]),
                    name=_localized(s.get("name")) or f"Statut {s['id']}",
                    color=(s.get("color") or None),
                    paid=_flag(s.get("paid")),
                    shipped=_flag(s.get("shipped")),
                    delivered=_flag(s.get("delivery")),
                )
            )
        return sorted(states, key=lambda st: st.external_id)

    async def find_orders(self, number: str, lookup: LookupConfig) -> list[ExternalOrder]:
        number = number.strip()
        if not _NUMBER_RE.match(number):
            raise LookupUnavailable("Numéro invalide : lettres, chiffres, point, tiret ou souligné uniquement.")

        if lookup.mode == LookupMode.id:
            if not number.isdigit():
                return []
            field = "id"
        elif lookup.mode == LookupMode.reference:
            field = "reference"
        else:
            field = lookup.field
            if not FIELD_RE.match(field or ""):
                raise LookupUnavailable("Recherche non configurée : indiquez le champ de commande à utiliser.")

        value = f"%[{number}]%" if lookup.match == LookupMatch.contains else f"[{number}]"
        display = list(dict.fromkeys([*_ORDER_FIELDS, field]))
        payload = await self._get(
            "/orders",
            {"display": f"[{','.join(display)}]", f"filter[{field}]": value, "limit": "10"},
        )
        return [_to_order(o, field) for o in self._items(payload, "orders")]

    async def get_order_detail(self, external_id: str) -> ExternalOrderDetail | None:
        if not str(external_id).isdigit():
            return None
        try:
            payload = await self._get(f"/orders/{external_id}", {"display": "full"})
        except ConnectorError as exc:
            if "introuvable" in str(exc):
                return None
            raise
        order = payload.get("order") if isinstance(payload, dict) else None
        if isinstance(payload, dict) and "orders" in payload:  # selon la version
            items = self._items(payload, "orders")
            order = items[0] if items else None
        if not order:
            return None
        rows_raw = (order.get("associations") or {}).get("order_rows") or []
        rows = [
            ExternalOrderRow(
                reference=(r.get("product_reference") or None),
                ean=(str(r.get("product_ean13") or "").strip() or None),
                name=(r.get("product_name") or None),
                quantity=int(r["product_quantity"]) if str(r.get("product_quantity", "")).isdigit() else None,
            )
            for r in rows_raw
            if isinstance(r, dict)
        ]
        return ExternalOrderDetail(order=_to_order(order, None), rows=rows)

    async def get_order_state(self, external_id: str) -> int | None:
        if not str(external_id).isdigit():
            return None
        payload = await self._get(
            "/orders", {"display": "[id,current_state]", "filter[id]": f"[{external_id}]", "limit": "1"}
        )
        items = self._items(payload, "orders")
        return _to_order(items[0], None).current_state_id if items else None

    async def set_order_state(self, external_id: str, state_id: int, *, notify_customer: bool = False) -> str | None:
        """Ajoute une ligne d'historique : c'est ainsi que PrestaShop change le statut d'une commande."""
        if not str(external_id).isdigit():
            raise ConnectorError(f"Identifiant de commande invalide : {external_id}")
        params = {"output_format": "JSON"}
        if notify_customer:
            params["sendemail"] = "1"
        try:
            r = await self._client.post(
                "/order_histories",
                params=params,
                content=_order_history_xml(int(external_id), int(state_id)),
                headers={"Content-Type": "application/xml"},
            )
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from None
        self._check(r, "/order_histories")
        try:
            created = r.json().get("order_history") or {}
            return str(created.get("id")) if created.get("id") is not None else None
        except (ValueError, AttributeError):
            return None


def _order_history_xml(order_id: int, state_id: int) -> bytes:
    """Le webservice PrestaShop n'accepte que du XML en écriture."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<prestashop xmlns:xlink="http://www.w3.org/1999/xlink"><order_history>'
        f"<id_order>{order_id}</id_order><id_order_state>{state_id}</id_order_state>"
        "</order_history></prestashop>"
    ).encode()


def _to_order(o: dict, field: str | None) -> ExternalOrder:
    state = o.get("current_state")
    return ExternalOrder(
        external_id=str(o.get("id")),
        reference=o.get("reference") or None,
        current_state_id=int(state) if str(state or "").isdigit() else None,
        total_paid=str(o["total_paid"]) if o.get("total_paid") is not None else None,
        currency_id=str(o.get("id_currency") or "") or None,
        customer_id=str(o.get("id_customer") or "") or None,
        date_add=o.get("date_add") or None,
        matched_value=str(o.get(field)) if field and o.get(field) is not None else None,
    )
