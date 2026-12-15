"""Send callbacks only to explicitly allowed HTTPS origins and public addresses."""

import asyncio
import http.client
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx


def post(settings, url, headers, body, tls):
    if not settings.allows_callback(url):
        raise ValueError("Callback URL is outside the allowlist")
    target = urlsplit(url)
    addresses = socket.getaddrinfo(target.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(
        not ipaddress.ip_address(address[4][0]).is_global
        or ipaddress.ip_address(address[4][0]).is_multicast
        for address in addresses
    ):
        raise ValueError("Callback origin resolves to a non-public address")

    class PinnedConnection(http.client.HTTPSConnection):
        def connect(self):
            # Dial the address already checked above and verify the original TLS name.
            raw = socket.create_connection((addresses[0][4][0], 443), self.timeout)
            try:
                self.sock = tls.wrap_socket(raw, server_hostname=target.hostname)
            except BaseException:
                raw.close()
                raise

    connection = PinnedConnection(target.hostname, timeout=2, context=tls)
    path = target.path or "/"
    if target.query:
        path += "?" + target.query
    try:
        connection.request("POST", path, body=body, headers=headers)
        result = connection.getresponse()
        content = result.read(8193)
        if len(content) > 8192:
            raise ValueError("Callback response exceeded 8 KiB")
        return httpx.Response(result.status, content=content)
    finally:
        connection.close()


async def send_callback(settings, url, headers, body, tls):
    try:
        async with asyncio.timeout(5):
            return await asyncio.to_thread(post, settings, url, headers, body, tls)
    except (ValueError, OSError, http.client.HTTPException) as error:
        raise httpx.TransportError("Webhook callback failed") from error
