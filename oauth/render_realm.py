"""Render the staging Keycloak realm with local secrets. Never prints realm JSON."""

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from dotenv import dotenv_values

REALM = "waha-pilot"
READ_SCOPE = "chat.read"
DENY_NEW_LINK = "deny-unlinked-github"


def required(values, key):
    value = values.get(key)
    if not value or value.startswith("replace-with-"):
        raise ValueError(f"Set {key} in the staging configuration")
    return value


def endpoint(values, key, *, scheme="https"):
    value = required(values, key)
    parsed = urlsplit(value)
    if (
        parsed.scheme != scheme
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or "*" in value
        or any(c.isspace() or c == "\\" for c in value)
    ):
        raise ValueError(f"Invalid {key}")
    return value, parsed


def audience_mapper(name, key, value):
    return {
        "name": name,
        "protocol": "openid-connect",
        "protocolMapper": "oidc-audience-mapper",
        "config": {
            key: value,
            "access.token.claim": "true",
            "id.token.claim": "false",
            "introspection.token.claim": "true",
        },
    }


def oidc_client(client_id, *, redirects=(), secret=None):
    return {
        "clientId": client_id,
        "protocol": "openid-connect",
        "enabled": True,
        "publicClient": secret is None,
        **(
            {"secret": secret, "clientAuthenticatorType": "client-secret"}
            if secret is not None
            else {}
        ),
        "standardFlowEnabled": bool(redirects),
        "implicitFlowEnabled": False,
        "directAccessGrantsEnabled": False,
        "serviceAccountsEnabled": False,
        "consentRequired": bool(redirects),
        "fullScopeAllowed": False,
        "redirectUris": list(redirects),
        "webOrigins": [],
        "attributes": {"pkce.code.challenge.method": "S256"} if redirects else {},
        "defaultClientScopes": [],
        "optionalClientScopes": [READ_SCOPE] if redirects else [],
    }


def realm_config(values, secrets):
    issuer, parsed_issuer = endpoint(values, "OAUTH_ISSUER")
    public_origin, parsed_origin = endpoint(values, "PILOT_OAUTH_PUBLIC_ORIGIN")
    if parsed_origin.path or issuer != f"{public_origin}/realms/{REALM}":
        raise ValueError(f"OAUTH_ISSUER must end in /realms/{REALM}")
    if (
        required(values, "OAUTH_INTROSPECTION_URL")
        != f"{issuer}/protocol/openid-connect/token/introspect"
    ):
        raise ValueError(
            "OAUTH_INTROSPECTION_URL must be the pilot realm's introspection endpoint"
        )
    resource, parsed_resource = endpoint(values, "PUBLIC_MCP_URL")
    if parsed_resource.path != "/mcp":
        raise ValueError("PUBLIC_MCP_URL must end in /mcp")
    dot_redirect, parsed_dot = endpoint(values, "OAUTH_DOT_REDIRECT_URI")
    if parsed_dot.netloc != "chatgpt.com" or not parsed_dot.path.startswith(
        "/connector"
    ):
        raise ValueError("Use the exact ChatGPT connector redirect URI")
    hermes_redirect, parsed_hermes = endpoint(
        values, "OAUTH_HERMES_REDIRECT_URI", scheme="http"
    )
    if parsed_hermes.hostname not in (
        "127.0.0.1",
        "[::1]",
        "::1",
    ) or not parsed_hermes.path.strip("/"):
        raise ValueError(
            "Use an IP loopback Hermes redirect with its exact callback path"
        )
    dot_id, hermes_id = (
        required(values, key)
        for key in ("OAUTH_DOT_CLIENT_ID", "OAUTH_HERMES_CLIENT_ID")
    )
    introspection_id = required(values, "OAUTH_INTROSPECTION_CLIENT_ID")
    if len({dot_id, hermes_id, introspection_id}) != 3 or set(
        required(values, "OAUTH_MCP_CLIENT_IDS").split(",")
    ) != {dot_id, hermes_id}:
        raise ValueError(
            "Configure two distinct MCP client IDs and a separate introspection client"
        )
    subject = str(UUID(required(values, "OAUTH_TEST_SUBJECT")))
    if subject != values["OAUTH_TEST_SUBJECT"]:
        raise ValueError("OAUTH_TEST_SUBJECT must use canonical UUID notation")
    github_id = required(values, "PILOT_GITHUB_USER_ID")
    if not github_id.isascii() or not github_id.isdecimal():
        raise ValueError("PILOT_GITHUB_USER_ID must be the numeric GitHub account ID")
    github_login = required(values, "PILOT_GITHUB_LOGIN")
    return {
        "realm": REALM,
        "enabled": True,
        "displayName": "WAHA pilot · one test chat",
        "sslRequired": "all",
        "registrationAllowed": False,
        "resetPasswordAllowed": False,
        "loginWithEmailAllowed": False,
        "editUsernameAllowed": False,
        "bruteForceProtected": True,
        "accessTokenLifespan": 300,
        "revokeRefreshToken": True,
        "refreshTokenMaxReuse": 0,
        # The pilot binds a pre-created UUID to GitHub's numeric ID. It does not
        # use a locally entered email as an identity or recovery credential.
        "requiredActions": [
            {
                "alias": "VERIFY_PROFILE",
                "name": "Verify Profile",
                "providerId": "VERIFY_PROFILE",
                "enabled": False,
                "defaultAction": False,
                "priority": 90,
            }
        ],
        "authenticationFlows": [
            {
                "alias": DENY_NEW_LINK,
                "description": "Only the pre-linked account can sign in",
                "providerId": "basic-flow",
                "topLevel": True,
                "builtIn": False,
                "authenticationExecutions": [
                    {
                        "authenticator": "deny-access-authenticator",
                        "authenticatorFlow": False,
                        "requirement": "REQUIRED",
                        "priority": 0,
                    }
                ],
            }
        ],
        "identityProviders": [
            {
                "alias": "github",
                "providerId": "github",
                "enabled": True,
                "trustEmail": False,
                "storeToken": False,
                "firstBrokerLoginFlowAlias": DENY_NEW_LINK,
                "config": {
                    "clientId": required(values, "PILOT_GITHUB_OAUTH_CLIENT_ID"),
                    "clientSecret": secrets["github"],
                    "syncMode": "IMPORT",
                },
            }
        ],
        "users": [
            {
                "id": subject,
                "username": github_login,
                "enabled": True,
                "firstName": "WAHA",
                "lastName": "Pilot",
                "federatedIdentities": [
                    {
                        "identityProvider": "github",
                        "userId": github_id,
                        "userName": github_login,
                    }
                ],
            }
        ],
        "clientScopes": [
            {
                "name": READ_SCOPE,
                "description": "Read the isolated WAHA test chat",
                "protocol": "openid-connect",
                "attributes": {
                    "include.in.token.scope": "true",
                    "display.on.consent.screen": "true",
                    "consent.screen.text": "Read messages and receive message events from the WAHA test chat",
                },
                "protocolMappers": [
                    {
                        "name": "Pilot subject",
                        "protocol": "openid-connect",
                        "protocolMapper": "oidc-sub-mapper",
                        "config": {
                            "access.token.claim": "true",
                            "introspection.token.claim": "true",
                        },
                    },
                    audience_mapper(
                        "MCP resource", "included.custom.audience", resource
                    ),
                    audience_mapper(
                        "Introspection client",
                        "included.client.audience",
                        introspection_id,
                    ),
                ],
            }
        ],
        "clients": [
            oidc_client(dot_id, redirects=[dot_redirect], secret=secrets["dot"]),
            oidc_client(hermes_id, redirects=[hermes_redirect]),
            oidc_client(introspection_id, secret=secrets["introspection"]),
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".env.staging"))
    parser.add_argument("--secrets-dir", type=Path, default=Path("secrets"))
    parser.add_argument(
        "--output", type=Path, default=Path("secrets/waha-pilot-realm.json")
    )
    args = parser.parse_args()
    secret_files = {
        "github": "github-oauth-secret",
        "dot": "dot-oauth-secret",
        "introspection": "oauth-introspection-secret",
    }
    try:
        secrets = {
            key: (args.secrets_dir / name).read_text().rstrip("\r\n")
            for key, name in secret_files.items()
        }
        if any(not value for value in secrets.values()):
            raise ValueError("Each OAuth secret file must be nonempty")
        config = realm_config(dotenv_values(args.env_file, interpolate=False), secrets)
        with os.fdopen(
            os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as file:
            json.dump(config, file, indent=2)
            file.write("\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print("Pilot realm written to the specified file.")


if __name__ == "__main__":
    main()
