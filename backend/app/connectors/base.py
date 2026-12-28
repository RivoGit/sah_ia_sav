"""Interface commune des connecteurs e-commerce.

Chaque plateforme (PrestaShop, puis WooCommerce, Shopify…) traduit ses données
vers ces objets canoniques ; le reste de l'application ne connaît qu'eux.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.models.shop import LookupMatch, LookupMode


class ConnectorError(Exception):
    """Erreur présentable à l'utilisateur (message en français, sans secret)."""


class LookupUnavailable(ConnectorError):
    """Cette méthode de recherche ne convient pas (champ absent, numéro invalide) : essayer les autres."""


@dataclass(frozen=True)
class LookupConfig:
    mode: LookupMode
    field: str = ""
    match: LookupMatch = LookupMatch.exact


@dataclass
class ExternalOrderState:
    external_id: int
    name: str
    color: str | None = None
    paid: bool = False
    shipped: bool = False
    delivered: bool = False
    code: str | None = None  # identifiant d'origine s'il n'est pas numérique


@dataclass
class ExternalOrder:
    external_id: str
    reference: str | None = None
    current_state_id: int | None = None
    total_paid: str | None = None
    currency_id: str | None = None
    customer_id: str | None = None
    date_add: str | None = None
    matched_value: str | None = None  # valeur du champ de recherche, pour contrôle
    extra: dict = field(default_factory=dict)


@dataclass
class ExternalOrderRow:
    reference: str | None
    ean: str | None
    name: str | None
    quantity: int | None


@dataclass
class ExternalOrderDetail:
    order: ExternalOrder
    rows: list[ExternalOrderRow] = field(default_factory=list)


@dataclass
class ConnectionReport:
    ok: bool
    message: str
    checks: dict[str, bool] = field(default_factory=dict)


class ShopConnector(ABC):
    @abstractmethod
    async def test_connection(self) -> ConnectionReport: ...

    @abstractmethod
    async def list_order_states(self) -> list[ExternalOrderState]: ...

    @abstractmethod
    async def find_orders(self, number: str, lookup: LookupConfig) -> list[ExternalOrder]: ...

    @abstractmethod
    async def get_order_detail(self, external_id: str) -> ExternalOrderDetail | None:
        """Commande avec ses lignes (références, EAN), pour recouper avec le bon."""

    async def aclose(self) -> None:  # noqa: B027 - facultatif
        pass

    @abstractmethod
    async def get_order_state(self, external_id: str) -> int | None:
        """Statut actuel de la commande, lu juste avant de le changer."""

    @abstractmethod
    async def set_order_state(self, external_id: str, state_id: int, *, notify_customer: bool = False) -> str | None:
        """Passe la commande au statut donné ; renvoie l'identifiant de l'historique créé."""
