"""Faux serveur PrestaShop et faux lecteur IA pour les tests (données fictives)."""

import copy
import io
import json
import re
from urllib.parse import parse_qs, urlparse

import httpx
import pypdfium2 as pdfium
from PIL import Image

from app.extraction.extractor import ExtractionError, ExtractionResult
from app.extraction.schema import PageExtraction

API_KEY = "CLE-TEST-ABCDEFGH12345678"

STATES = {
    "order_states": [
        {"id": 2, "name": [{"id": "1", "value": "Paiement accepté"}], "color": "#32CD32",
         "paid": "1", "shipped": "0", "delivery": "0", "deleted": "0"},
        {"id": 6, "name": [{"id": "1", "value": "Annulé"}], "color": "#DC143C",
         "paid": "0", "shipped": "0", "delivery": "0", "deleted": "0"},
        {"id": 7, "name": [{"id": "1", "value": "Remboursé"}], "color": "#ec2e15",
         "paid": "1", "shipped": "0", "delivery": "0", "deleted": "0"},
        {"id": 21, "name": [{"id": "1", "value": "Remboursement partiel"}], "color": "#ff9900",
         "paid": "1", "shipped": "0", "delivery": "0", "deleted": "0"},
        {"id": 30, "name": "Ancien statut", "deleted": "1"},
    ]
}


def _row(ref, ean, qty=1):
    return {"product_reference": ref, "product_ean13": ean, "product_name": ref, "product_quantity": str(qty)}


ORDERS = [
    {"id": 1000001, "reference": "QWERTYUIO", "current_state": "2", "total_paid": "159.900000",
     "id_currency": "1", "id_customer": "55", "date_add": "2026-09-11 10:00:00",
     "note": "Zalando 10100000000001",
     "associations": {"order_rows": [_row("1-22409-45 359", "4064202298319"), _row("1-22409-45-001", "4064199613737")]}},
    {"id": 1000002, "reference": "ASDFGHJKL", "current_state": "2", "total_paid": "42.500000",
     "id_currency": "1", "id_customer": "56", "date_add": "2026-09-12 10:00:00",
     "note": "Zalando 10100000000002",
     "associations": {"order_rows": [_row("A2021-M", "3662915515740")]}},
    {"id": 1000003, "reference": "ZXCVBNMLK", "current_state": "2", "total_paid": "10.000000",
     "id_currency": "1", "id_customer": "57", "date_add": "2026-09-13 10:00:00",
     "note": "Zalando 10100000000001 renvoi",
     "associations": {"order_rows": [_row("X", "9999999999999")]}},
]
LIST_FIELDS = ["id", "reference", "current_state", "total_paid", "id_currency", "id_customer", "date_add", "note"]


class FakePrestaShop:
    def __init__(self, key: str = API_KEY):
        self.key = key
        self.requests: list[httpx.Request] = []
        self.orders = copy.deepcopy(ORDERS)  # chaque test a ses propres commandes
        self.histories: list[dict] = []  # changements de statut reçus
        self.fail_writes = False
        self.unknown_fields: set[str] = set()  # champs absents de cette version de PrestaShop

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") != httpx.BasicAuth(self.key, "")._auth_header:
            return httpx.Response(401, json={"errors": [{"message": "Unauthorized"}]})
        url = urlparse(str(request.url))
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path
        if path.endswith("/api/order_states"):
            return httpx.Response(200, json=STATES)
        if path.endswith("/api/order_histories") and request.method == "POST":
            if self.fail_writes:
                return httpx.Response(500, json={"errors": [{"code": 1, "message": "Erreur interne"}]})
            body = request.content.decode()
            order_id = re.search(r"<id_order>(\d+)</id_order>", body).group(1)
            state_id = re.search(r"<id_order_state>(\d+)</id_order_state>", body).group(1)
            order = next(o for o in self.orders if str(o["id"]) == order_id)
            order["current_state"] = state_id
            self.histories.append({"order": order_id, "state": state_id, "email": q.get("sendemail") == "1",
                                   "content_type": request.headers.get("content-type")})
            return httpx.Response(201, json={"order_history": {"id": 9000 + len(self.histories)}})
        if path.endswith("/api/order_histories"):
            return httpx.Response(200, json={"order_histories": [{"id": 1}]})
        if "/api/orders/" in path:
            oid = path.rsplit("/", 1)[1]
            order = next((o for o in self.orders if str(o["id"]) == oid), None)
            return httpx.Response(200, json={"order": order}) if order else httpx.Response(404)
        if path.endswith("/api/orders"):
            asked = q.get("display", "").strip("[]").split(",")
            if self.unknown_fields & set(asked):
                return httpx.Response(400, json={"errors": [{"code": 35, "message": "Unable to display this field"}]})
            rows = self.orders
            for k, v in q.items():
                if k.startswith("filter["):
                    f = k[7:-1]
                    if v.startswith("%[") and v.endswith("]%"):
                        rows = [o for o in rows if v[2:-2] in str(o.get(f, ""))]
                    else:
                        rows = [o for o in rows if str(o.get(f, "")) == v[1:-1]]
            fields = q.get("display", "")[1:-1].split(",") if q.get("display", "").startswith("[") else LIST_FIELDS
            rows = [{k: o[k] for k in fields if k in o} for o in rows]
            return httpx.Response(200, content=json.dumps({"orders": rows} if rows else []))
        return httpx.Response(404)


def make_pdf(pages: int) -> bytes:
    """PDF vierge dont la page n a une largeur propre (pour reconnaître la page dans le faux lecteur)."""
    doc = pdfium.PdfDocument.new()
    for i in range(pages):
        doc.new_page(200 + 50 * i, 300)
    buffer = io.BytesIO()
    doc.save(buffer)
    doc.close()
    return buffer.getvalue()


def ident(value, label="", location="order_table", kind="other", confidence=0.95):
    return {"value": value, "label": label, "location": location, "kind_guess": kind, "confidence": confidence}


def line(i, ref, ean, mark="NONE", mark_text="", qty="1", conf=0.95, returned=None):
    return {"row_index": i, "article_ref": ref, "description": f"Article {ref}", "ean": ean, "size": "40",
            "quantity": int(qty.rstrip("*")) if qty.rstrip("*").isdigit() else None, "quantity_text": qty,
            "returned_quantity_text": returned, "mark": mark, "mark_text": mark_text, "mark_confidence": conf}


def page(identifiers, lines, total=None, continuation=False):
    return PageExtraction.model_validate({
        "document_type": "Lieferschein", "language": "de", "marketplace": "Zalando",
        "is_continuation": continuation, "identifiers": identifiers, "order_date": "2026-09-11",
        "total_amount": total, "currency": "EUR", "lines": lines, "handwritten_notes": [],
        "has_handwriting": any(ln["mark"] != "NONE" for ln in lines), "reading_issues": None,
    })


# Page type « Lieferschein » : libellés trompeurs, comme sur les vrais bons.
PAGE_DE = page(
    [
        ident("L11234567", "", "header", "delivery_number"),
        ident("1000001", "Kunden-Nr", "order_table", "customer_number"),
        ident("QWERTYUIO", "Bestell-Nr.", "order_table", "shop_order_reference"),
        ident("10100000000001", "Bestell-Nr:", "body_text", "marketplace_order_number"),
        ident("0102030405", "", "address", "phone"),
        ident("123456789", "RCS", "footer", "company_or_bank"),
    ],
    [line(1, "1-22409-45 359 MARRON", "4064202298319", "R", "R"),
     line(2, "1-22409-45-001 Noir", "4064199613737", "G", "G", conf=0.6)],
    total=159.90,
)
PAGE_CONTINUATION = page([], [line(1, "1-22409-45-002", "4064199613744", "R", "R")], continuation=True)
PAGE_MARKETPLACE_ONLY = page(
    [ident("10100000000002", "Bestellnummer Zalando", "order_table", "marketplace_order_number")],
    [line(1, "A2021-M - Rouge", "3662915515740")],
    total=42.50,
)


class FakeExtractor:
    """Renvoie la lecture prévue pour chaque page, reconnue à la largeur de l'image."""

    def __init__(self, pages: list, model: str = "fake-vision"):
        self.pages = pages
        self.model = model
        self.calls = 0

    async def extract(self, image: bytes, mime: str = "image/jpeg", zoom: bytes | None = None) -> ExtractionResult:
        from app.core.config import get_settings

        self.calls += 1
        self.zooms = getattr(self, "zooms", 0) + (1 if zoom else 0)
        dpi = get_settings().render_dpi
        width = Image.open(io.BytesIO(image)).width
        index = min(range(len(self.pages)), key=lambda i: abs((200 + 50 * i) * dpi / 72 - width))
        result = self.pages[index]
        if isinstance(result, Exception):
            raise result
        return ExtractionResult(data=result, model=self.model, input_tokens=1000, output_tokens=200)


__all__ = ["API_KEY", "ExtractionError", "FakeExtractor", "FakePrestaShop", "make_pdf"]
