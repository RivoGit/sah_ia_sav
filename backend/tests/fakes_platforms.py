"""Faux serveurs WooCommerce et Shopify (données fictives)."""

import copy
import json
from urllib.parse import parse_qs, urlparse

import httpx

WOO_KEY, WOO_SECRET = "ck_test_1234567890", "cs_test_1234567890"
SHOPIFY_TOKEN = "shpat_test_1234567890"

WOO_STATUSES = [
    {"slug": "pending", "name": "En attente de paiement", "total": 0},
    {"slug": "processing", "name": "En cours", "total": 3},
    {"slug": "completed", "name": "Terminée", "total": 9},
    {"slug": "refunded", "name": "Remboursée", "total": 1},
    {"slug": "rembourse-partiel", "name": "Remboursement partiel", "total": 0},
]
WOO_ORDERS = [
    {"id": 501, "number": "501", "status": "processing", "total": "42.50", "currency": "EUR", "customer_id": 9,
     "date_created": "2026-09-12T10:00:00", "customer_note": "",
     "meta_data": [{"id": 1, "key": "_zalando_order", "value": "10100000000002"}],
     "line_items": [{"id": 1, "name": "Robe rouge", "sku": "A2021-M", "quantity": 1, "product_id": 77,
                     "meta_data": []}]},
    {"id": 502, "number": "502", "status": "processing", "total": "159.90", "currency": "EUR", "customer_id": 10,
     "date_created": "2026-09-11T10:00:00", "customer_note": "",
     "meta_data": [{"id": 2, "key": "_zalando_order", "value": "10100000000001"}],
     "line_items": [{"id": 2, "name": "Bottes", "sku": "1-22409-45 359", "quantity": 1, "product_id": 78,
                     "meta_data": [{"key": "_ean", "value": "4064202298319"}]}]},
]
WOO_PRODUCTS = [{"id": 77, "global_unique_id": "3662915515740"}, {"id": 78, "global_unique_id": ""}]


class FakeWoo:
    def __init__(self):
        self.orders = copy.deepcopy(WOO_ORDERS)
        self.updates: list[tuple[str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != httpx.BasicAuth(WOO_KEY, WOO_SECRET)._auth_header:
            return httpx.Response(401, json={"code": "woocommerce_rest_cannot_view", "message": "Non autorisé"})
        url = urlparse(str(request.url))
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path.removeprefix("/wp-json/wc/v3")
        if path == "/reports/orders/totals":
            return httpx.Response(200, json=WOO_STATUSES)
        if path == "/products":
            ids = {int(i) for i in q.get("include", "").split(",") if i}
            return httpx.Response(200, json=[p for p in WOO_PRODUCTS if p["id"] in ids])
        if path == "/orders":
            term = q.get("search", "")
            rows = [o for o in self.orders if not term or term in json.dumps(o)]
            return httpx.Response(200, json=rows[: int(q.get("per_page", 10))])
        if path.startswith("/orders/"):
            order = next((o for o in self.orders if str(o["id"]) == path.rsplit("/", 1)[1]), None)
            if order is None:
                return httpx.Response(404, json={"code": "woocommerce_rest_shop_order_invalid_id"})
            if request.method == "PUT":
                body = json.loads(request.content)
                order["status"] = body["status"]
                self.updates.append((str(order["id"]), body))
            return httpx.Response(200, json=order)
        return httpx.Response(404, json={"code": "rest_no_route"})


SHOPIFY_ORDERS = [
    {"id": "gid://shopify/Order/5550001", "legacyResourceId": "5550001", "name": "#1001", "tags": [],
     "note": "Zalando 10100000000002", "createdAt": "2026-09-12T10:00:00Z",
     "customAttributes": [{"key": "zalando", "value": "10100000000002"}],
     "totalPriceSet": {"shopMoney": {"amount": "42.5", "currencyCode": "EUR"}},
     "customer": {"legacyResourceId": "77"},
     "lineItems": {"nodes": [{"sku": "A2021-M", "name": "Robe rouge", "quantity": 1,
                              "variant": {"barcode": "3662915515740"}}]}},
]


class FakeShopify:
    def __init__(self, scopes=("read_orders", "write_orders")):
        self.orders = copy.deepcopy(SHOPIFY_ORDERS)
        self.scopes = scopes
        self.mutations: list[tuple[str, list]] = []

    def _find(self, gid):
        return next((o for o in self.orders if o["id"] == gid), None)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("x-shopify-access-token") != SHOPIFY_TOKEN:
            return httpx.Response(401, json={"errors": "Invalid API key or access token"})
        assert request.url.path.endswith("/graphql.json")
        body = json.loads(request.content)
        query, var = body["query"], body.get("variables") or {}
        if "appInstallation" in query:
            return httpx.Response(200, json={"data": {
                "shop": {"name": "Boutique Shopify"},
                "appInstallation": {"accessScopes": [{"handle": s} for s in self.scopes]},
                "orders": {"nodes": [{"id": o["id"]} for o in self.orders[:1]]}}})
        if "tagsRemove" in query or "tagsAdd" in query:
            order = self._find(var["id"])
            op = "tagsRemove" if "tagsRemove" in query else "tagsAdd"
            self.mutations.append((op, var["tags"]))
            if op == "tagsAdd":
                order["tags"] = sorted(set(order["tags"]) | set(var["tags"]))
            else:
                order["tags"] = [t for t in order["tags"] if t not in var["tags"]]
            return httpx.Response(200, json={"data": {op: {"userErrors": []}}})
        if "order(id:" in query:
            return httpx.Response(200, json={"data": {"order": self._find(var["id"])}})
        if "orders(first:" in query:
            q = var["q"]
            if q.startswith("name:"):
                names = {part.split(":", 1)[1] for part in q.split(" OR ")}
                rows = [o for o in self.orders if o["name"] in names]
            else:
                rows = [o for o in self.orders if q.removeprefix("tag:") in json.dumps(o)]
            return httpx.Response(200, json={"data": {"orders": {"nodes": rows}}})
        return httpx.Response(200, json={"errors": [{"message": "requête inconnue"}]})
