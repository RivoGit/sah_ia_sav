from collections.abc import Callable

from app.connectors.base import ConnectorError, LookupConfig, ShopConnector
from app.core.config import get_settings
from app.core.crypto import decrypt_secret
from app.models.shop import Platform, Shop

ConnectorFactory = Callable[[Shop], ShopConnector]


def build_connector(shop: Shop) -> ShopConnector:
    """Crée le connecteur adapté à la plateforme de la boutique."""
    settings = get_settings()
    timeout = settings.shop_timeout_seconds
    if shop.platform == Platform.prestashop:
        from app.connectors.prestashop import PrestaShopConnector

        return PrestaShopConnector(shop.base_url, decrypt_secret(shop.api_key_encrypted), timeout=timeout)
    if shop.platform == Platform.woocommerce:
        from app.connectors.woocommerce import WooCommerceConnector

        if not shop.api_secret_encrypted:
            raise ConnectorError("Secret client WooCommerce manquant : renseignez-le dans la boutique.")
        return WooCommerceConnector(
            shop.base_url,
            decrypt_secret(shop.api_key_encrypted),
            decrypt_secret(shop.api_secret_encrypted),
            timeout=timeout,
        )
    if shop.platform == Platform.shopify:
        from app.connectors.shopify import ShopifyConnector

        return ShopifyConnector(
            shop.base_url,
            decrypt_secret(shop.api_key_encrypted),
            api_version=settings.shopify_api_version,
            timeout=timeout,
        )
    raise ConnectorError(f"Plateforme non prise en charge : {shop.platform}")


def get_connector_factory() -> ConnectorFactory:
    """Dépendance FastAPI (remplacée dans les tests par un faux serveur)."""
    return build_connector


__all__ = [
    "ConnectorError",
    "ConnectorFactory",
    "LookupConfig",
    "ShopConnector",
    "build_connector",
    "get_connector_factory",
]
