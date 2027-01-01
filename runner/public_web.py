"""A page fetch for a driver's own web tool that reaches public addresses only.

The name is looked up once, every answer is checked, and the connection goes to a checked address: a name that answers
differently a moment later changes nothing. Every new connection passes here, one after a redirect too. TLS still checks
the certificate against the name. No proxy is read from the environment, since a proxy would look the name up itself."""
from __future__ import annotations

import asyncio
import ipaddress
import socket

INSIDE = "That address isn't on the public internet."
_INTERNAL = tuple(ipaddress.ip_network(n) for n in (
    "168.63.129.16/32",                                                    # a cloud's host service, on an address that looks public
    "100.64.0.0/10", "fec0::/10", "2002::/16", "2001::/32", "64:ff9b::/96", "64:ff9b:1::/48", "::/96"))


def internal(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
                or ip.is_unspecified or any(ip in n for n in _INTERNAL if n.version == ip.version))


async def lookup(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(i[4][0]) for i in infos))


def client(*, timeout: float, user_agent: str):
    """An httpx.AsyncClient whose every connection is made here."""
    import httpcore
    import httpx

    class _Public(httpcore.AsyncNetworkBackend):
        def __init__(self) -> None:
            self._net = httpcore.AnyIOBackend()

        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            try:
                found = await asyncio.wait_for(lookup(host, port), timeout)
            except TimeoutError as e:
                raise httpcore.ConnectTimeout("The name lookup took too long.") from e
            except (OSError, UnicodeError) as e:
                raise httpcore.ConnectError(f"The name {host} wasn't found.") from e
            # One answer inside refuses the name whole, so a mixed answer is no way in.
            if not found or any(internal(a) for a in found):
                raise httpcore.ConnectError(INSIDE)
            for n, addr in enumerate(found):
                try:
                    return await self._net.connect_tcp(addr, port, timeout, local_address, socket_options)
                except (httpcore.ConnectError, httpcore.ConnectTimeout):
                    if n == len(found) - 1:
                        raise

        async def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise httpcore.ConnectError(INSIDE)

        async def sleep(self, seconds):
            await self._net.sleep(seconds)

    class _Transport(httpx.AsyncHTTPTransport):
        def __init__(self) -> None:
            self._pool = httpcore.AsyncConnectionPool(ssl_context=httpx.create_ssl_context(), max_connections=4, network_backend=_Public())

    return httpx.AsyncClient(transport=_Transport(), trust_env=False, timeout=timeout, headers={"User-Agent": user_agent})
