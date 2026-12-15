"""Single-chat staging entry point. OAuth authorization is delegated to the issuer."""

import os
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from bridge import Bridge

PUBLIC_PORT = 8710
WAHA_PORT = 8715


def url(value, schemes):
    if not isinstance(value, str) or any(
        ord(c) <= 32 or ord(c) >= 127 or c == "\\" for c in value
    ):
        raise ValueError("Invalid endpoint URL")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in schemes
        or not parsed.hostname
        or parsed.username is not None
        or parsed.fragment
    ):
        raise ValueError("Invalid endpoint URL")
    parsed.port  # Validate explicit ports.
    return parsed


def secret(name):
    value = Path(os.environ[name]).read_text().rstrip("\r\n")
    if not value:
        raise ValueError(f"{name} points to an empty secret")
    return value


@dataclass(frozen=True)
class Staging:
    resource: str
    upstream: str
    issuer: str
    introspection: str
    introspection_auth: tuple[str, str]
    client_ids: frozenset[str]
    subject: str
    session: str
    chat: str
    callback_hosts: frozenset[str]

    def allows_callback(self, value):
        try:
            parsed = url(value, {"https"})
            return parsed.hostname in self.callback_hosts and parsed.port in (None, 443)
        except ValueError:
            return False

    @classmethod
    def from_env(cls):
        resource = os.environ["PUBLIC_MCP_URL"]
        parsed = url(resource, {"https"})
        if parsed.path != "/mcp" or parsed.query or parsed.port not in (None, 443):
            raise ValueError("PUBLIC_MCP_URL must be an HTTPS URL ending in /mcp")
        upstream = os.environ["WAHA_MCP_URL"]
        if url(upstream, {"http", "https"}).path != "/mcp":
            raise ValueError(
                "WAHA_MCP_URL must identify the private WAHA /mcp endpoint"
            )
        issuer = os.environ["OAUTH_ISSUER"]
        introspection = os.environ["OAUTH_INTROSPECTION_URL"]
        url(issuer, {"https"})
        url(introspection, {"https"})
        callback_origins = [
            url(v.strip(), {"https"}) for v in os.environ["CALLBACK_ORIGINS"].split(",")
        ]
        if any(
            v.path not in ("", "/") or v.query or v.port not in (None, 443)
            for v in callback_origins
        ):
            raise ValueError(
                "CALLBACK_ORIGINS must contain exact HTTPS origins on port 443"
            )
        identity = [
            os.environ[k].strip()
            for k in (
                "OAUTH_TEST_SUBJECT",
                "WAHA_SESSION",
                "WAHA_CHAT_ID",
            )
        ]
        configured_clients = os.environ.get(
            "OAUTH_MCP_CLIENT_IDS", os.environ.get("OAUTH_CHATGPT_CLIENT_ID", "")
        )
        client_ids = frozenset(value.strip() for value in configured_clients.split(","))
        client = os.environ["OAUTH_INTROSPECTION_CLIENT_ID"].strip()
        if "" in client_ids or not all(identity) or not client:
            raise ValueError(
                "Staging requires explicit OAuth client IDs, one subject, one WAHA session, and one chat"
            )
        auth = quote_plus(client), quote_plus(secret("OAUTH_INTROSPECTION_SECRET_FILE"))
        return cls(
            resource,
            upstream,
            issuer,
            introspection,
            auth,
            client_ids,
            *identity,
            frozenset(v.hostname for v in callback_origins),
        )


def entrypoint():
    os.umask(0o077)
    config = Staging.from_env()
    bridge = Bridge(
        os.environ.get("WAHA_DB_PATH", "/data/bridge.db"),
        secret("WAHA_API_KEY_FILE"),
        secret("WAHA_WEBHOOK_KEY_FILE").encode(),
        None,
        staging=config,
    )
    public = bridge.app()
    private = Starlette(routes=[Route("/waha", bridge.hook, methods=["POST"])])

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            return await public(scope, receive, send)
        if scope["type"] != "http":
            return await Response(status_code=404)(scope, receive, send)
        target = private if scope["server"][1] == WAHA_PORT else public
        return await target(scope, receive, send)

    sockets = []
    try:
        for port in (PUBLIC_PORT, WAHA_PORT):
            listener = socket.socket()
            sockets.append(listener)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("0.0.0.0", port))
        server = uvicorn.Server(
            uvicorn.Config(app, proxy_headers=False, access_log=False, ws="none")
        )
        server.run(sockets=sockets)
    finally:
        for listener in sockets:
            listener.close()


if __name__ == "__main__":
    entrypoint()
