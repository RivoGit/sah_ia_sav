import uuid
from datetime import datetime

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.connectors import prestashop, shopify, woocommerce
from app.models.shop import LookupMatch, LookupMode, Platform

# Champ de recherche : nom de champ PrestaShop, clé « meta » WooCommerce (souvent « _xxx »)
# ou attribut de commande Shopify.
FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]{0,63}$")
_NORMALIZE = {
    Platform.prestashop: prestashop.normalize_base_url,
    Platform.woocommerce: woocommerce.normalize_base_url,
    Platform.shopify: shopify.normalize_base_url,
}


def normalize_url(value: str, platform: Platform) -> str:
    return _check_url(_NORMALIZE[platform](value))


def _check_url(value: str) -> str:
    value = value.strip().rstrip("/")
    if not value.lower().startswith(("https://", "http://")):
        raise ValueError("L'adresse doit commencer par https://")
    if " " in value or len(value) > 500:
        raise ValueError("Adresse invalide")
    return value


class OrderStateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    external_id: int
    code: str | None = None
    name: str
    color: str | None
    paid: bool
    shipped: bool
    delivered: bool


class ShopOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    platform: Platform
    base_url: str
    api_key_hint: str
    api_secret_set: bool
    lookup_mode: LookupMode
    lookup_field: str
    lookup_match: LookupMatch
    status_total_id: int | None
    status_partial_id: int | None
    notify_customer: bool
    is_active: bool
    last_checked_at: datetime | None
    last_check_ok: bool | None
    last_error: str | None
    states_synced_at: datetime | None
    created_at: datetime


class ShopDetailOut(ShopOut):
    states: list[OrderStateOut]
    # Propositions tirées du nom des statuts, à valider par un administrateur.
    suggested_total_id: int | None = None
    suggested_partial_id: int | None = None


class ShopCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    platform: Platform = Platform.prestashop
    base_url: str
    # PrestaShop : clé webservice ; WooCommerce : clé client (ck_…) ; Shopify : jeton d'accès (shpat_…).
    api_key: str = Field(min_length=8, max_length=200)
    # WooCommerce uniquement : secret client (cs_…).
    api_secret: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _check(self) -> "ShopCreate":
        self.base_url = normalize_url(self.base_url, self.platform)
        if self.platform == Platform.woocommerce and not (self.api_secret or "").strip():
            raise ValueError("WooCommerce demande la clé client et le secret client")
        return self


class ShopUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    base_url: str | None = None
    api_key: str | None = Field(default=None, min_length=8, max_length=200)
    api_secret: str | None = Field(default=None, max_length=200)
    lookup_mode: LookupMode | None = None
    lookup_field: str | None = Field(default=None, max_length=64)
    lookup_match: LookupMatch | None = None
    status_total_id: int | None = None
    status_partial_id: int | None = None
    notify_customer: bool | None = None
    is_active: bool | None = None

    @field_validator("lookup_field")
    @classmethod
    def _field(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return v
        v = v.strip()
        if not FIELD_RE.match(v):
            raise ValueError("Nom de champ invalide (lettres, chiffres, _ ou -)")
        return v


class ConnectionTestOut(BaseModel):
    ok: bool
    message: str
    checks: dict[str, bool]


class FoundOrderOut(BaseModel):
    external_id: str
    reference: str | None
    current_state_id: int | None
    current_state_name: str | None
    total_paid: str | None
    date_add: str | None
    matched_value: str | None
    strategy: str  # méthode qui a trouvé la commande : id, reference ou field:nom:mode


class LookupAttemptOut(BaseModel):
    strategy: str
    found: int
    error: str | None


class LookupOut(BaseModel):
    number: str
    orders: list[FoundOrderOut]
    message: str
    attempts: list[LookupAttemptOut]
