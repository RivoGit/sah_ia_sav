"""Appels vers les boutiques : jamais vers le réseau interne du serveur.

L'adresse d'une boutique est saisie par un client. Sans contrôle, elle pourrait viser la base de données,
pgAdmin ou le service de métadonnées de l'hébergeur. Le contrôle porte sur l'adresse IP réellement utilisée
pour la connexion : un nom de domaine qui change de réponse entre-temps ne passe pas non plus.
"""

import asyncio
import ipaddress
import socket

import httpcore
import httpx

from app.core.config import get_settings


def is_public(ip: str) -> bool:
    address = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(address, ipaddress.IPv6Address):
        for inner in (address.ipv4_mapped, address.sixtofour):
            if inner is not None:
                address = inner
                break
        else:
            if address in _NAT64:
                address = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address.is_global and not address.is_multicast


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class _PublicOnly(httpcore.AsyncNetworkBackend):
    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            found = await asyncio.wait_for(
                asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout
            )
        except (OSError, TimeoutError) as exc:
            raise httpcore.ConnectError(f"Adresse introuvable : {host}") from exc
        ips = list(dict.fromkeys(info[4][0] for info in found))
        if not ips or not all(is_public(ip) for ip in ips):
            raise httpcore.ConnectError("Adresse interne refusée")
        error: Exception = httpcore.ConnectError("Connexion impossible")
        for ip in ips[:3]:
            try:
                return await self._inner.connect_tcp(ip, port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
        raise error

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise httpcore.ConnectError("Adresse interne refusée")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def shop_client_options(transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """Options httpx des connecteurs. `transport` : faux serveur des tests."""
    if transport is not None:
        return {"transport": transport}
    if get_settings().private_shops_allowed:
        return {}
    guarded = httpx.AsyncHTTPTransport(retries=0)
    pool = guarded._pool  # httpx n'offre pas d'accès public à cette couche ; vérifié par tests/test_securite.py
    pool._network_backend = _PublicOnly(pool._network_backend)
    return {"transport": guarded, "trust_env": False}
