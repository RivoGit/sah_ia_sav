"""Appels à l'API Stripe (sans dépendance externe) et vérification des webhooks.

Les moyens de paiement proposés (cartes Visa / Mastercard, PayPal, SEPA,
Apple Pay, Google Pay…) se règlent dans le tableau de bord Stripe : la page de
paiement affiche ceux qui y sont activés.
"""

import hashlib
import hmac
import json
import time
import uuid
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import get_settings


class StripeError(Exception):
    status: int | None = None


def flatten(data: dict, prefix: str = "") -> list[tuple[str, str]]:
    """Encode un dictionnaire imbriqué comme Stripe l'attend (a[b][0][c]=…)."""
    items: list[tuple[str, str]] = []
    for key, value in data.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if value is None:
            continue
        if isinstance(value, dict):
            items.extend(flatten(value, name))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, dict):
                    items.extend(flatten(item, f"{name}[{i}]"))
                else:
                    items.append((f"{name}[{i}]", str(item)))
        elif isinstance(value, bool):
            items.append((name, "true" if value else "false"))
        else:
            items.append((name, str(value)))
    return items


class StripeClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        settings = get_settings()
        if not settings.stripe_secret_key:
            raise StripeError("Stripe n'est pas configuré (STRIPE_SECRET_KEY).")
        self._client = httpx.AsyncClient(
            base_url=settings.stripe_api_base.rstrip("/") + "/v1",
            auth=(settings.stripe_secret_key, ""),
            timeout=20.0,
            transport=transport,
        )

    async def __aenter__(self) -> "StripeClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, data: dict | None = None) -> dict[str, Any]:
        headers = {}
        body = None
        if method == "POST":
            headers = {"Idempotency-Key": str(uuid.uuid4()), "Content-Type": "application/x-www-form-urlencoded"}
            body = urlencode(flatten(data or {}))
        try:
            r = await self._client.request(method, path, content=body, headers=headers)
        except httpx.HTTPError:
            raise StripeError("Stripe est injoignable : réessayez dans un instant.") from None
        try:
            payload = r.json()
        except ValueError:
            raise StripeError(f"Réponse inattendue de Stripe ({r.status_code}).") from None
        if r.status_code >= 400:
            message = (payload.get("error") or {}).get("message") or f"erreur {r.status_code}"
            error = StripeError(f"Stripe : {message}")
            error.status = r.status_code
            raise error
        return payload

    async def create_checkout(self, params: dict) -> dict:
        return await self._request("POST", "/checkout/sessions", params)

    async def create_portal(self, customer: str, return_url: str) -> dict:
        return await self._request("POST", "/billing_portal/sessions", {"customer": customer, "return_url": return_url})

    async def get_price(self, price_id: str) -> dict:
        return await self._request("GET", f"/prices/{price_id}")

    async def get_subscription(self, subscription_id: str) -> dict:
        return await self._request("GET", f"/subscriptions/{subscription_id}")

    async def update_subscription(self, subscription_id: str, params: dict) -> dict:
        return await self._request("POST", f"/subscriptions/{subscription_id}", params)

    async def cancel_subscription(self, subscription_id: str) -> None:
        """Arrêt immédiat. Déjà arrêté ou inconnu chez Stripe : rien à faire."""
        try:
            await self._request("DELETE", f"/subscriptions/{subscription_id}")
        except StripeError as exc:
            if exc.status != 404:
                raise

    async def expire_checkout(self, session_id: str) -> None:
        """Ferme une page de paiement. Déjà payée ou expirée : Stripe refuse, rien à faire."""
        try:
            await self._request("POST", f"/checkout/sessions/{session_id}/expire")
        except StripeError as exc:
            if exc.status not in (400, 404):
                raise


# Transport injecté par les tests (faux serveur Stripe).
TRANSPORT: httpx.AsyncBaseTransport | None = None


def client() -> StripeClient:
    return StripeClient(transport=TRANSPORT)


def verify_webhook(payload: bytes, header: str | None, secret: str, tolerance: int = 300) -> dict:
    """Vérifie la signature « Stripe-Signature » et renvoie l'événement."""
    if not secret:
        raise StripeError("Secret de webhook Stripe manquant (STRIPE_WEBHOOK_SECRET).")
    parts: dict[str, list[str]] = {}
    for item in (header or "").split(","):
        key, _, value = item.strip().partition("=")
        parts.setdefault(key, []).append(value)
    try:
        timestamp = int(parts.get("t", [""])[0])
    except ValueError:
        raise StripeError("Signature Stripe invalide.") from None
    if abs(time.time() - timestamp) > tolerance:
        raise StripeError("Signature Stripe expirée.")
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", [])):
        raise StripeError("Signature Stripe invalide.")
    try:
        return json.loads(payload)
    except ValueError:
        raise StripeError("Événement Stripe illisible.") from None


def sign(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    """Signature au format Stripe (utilisée par les tests)."""
    timestamp = timestamp or int(time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"
