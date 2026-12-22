import unittest

from render_realm import READ_SCOPE, realm_config


class PilotRealmTest(unittest.TestCase):
    def setUp(self):
        origin = "https://auth.example.test"
        issuer = origin + "/realms/waha-pilot"
        self.config = {
            "PILOT_OAUTH_PUBLIC_ORIGIN": origin,
            "OAUTH_ISSUER": issuer,
            "OAUTH_INTROSPECTION_URL": issuer
            + "/protocol/openid-connect/token/introspect",
            "OAUTH_INTROSPECTION_CLIENT_ID": "bridge",
            "PUBLIC_MCP_URL": "https://mcp.example.test/mcp",
            "OAUTH_TEST_SUBJECT": "dee38e88-e7aa-4fd3-bf91-1248ca1c9198",
            "PILOT_GITHUB_USER_ID": "12345",
            "PILOT_GITHUB_LOGIN": "fixture",
            "PILOT_GITHUB_OAUTH_CLIENT_ID": "fixture-client",
            "OAUTH_MCP_CLIENT_IDS": "dot,hermes",
            "OAUTH_DOT_CLIENT_ID": "dot",
            "OAUTH_DOT_REDIRECT_URI": "https://chatgpt.com/connector_platform_oauth_redirect",
            "OAUTH_HERMES_CLIENT_ID": "hermes",
            "OAUTH_HERMES_REDIRECT_URI": "http://127.0.0.1/callback",
        }
        self.secrets = dict(
            github="fixture-gh", dot="fixture-dot", introspection="fixture-bridge"
        )

    def test_prelinks_only_the_numeric_github_identity(self):
        realm = realm_config(self.config, self.secrets)
        self.assertFalse(realm["registrationAllowed"])
        (user,) = realm["users"]
        self.assertEqual(user["id"], self.config["OAUTH_TEST_SUBJECT"])
        self.assertEqual(user["federatedIdentities"][0]["userId"], "12345")
        (provider,) = realm["identityProviders"]
        self.assertFalse(provider["trustEmail"])
        self.assertFalse(provider["storeToken"])
        (flow,) = realm["authenticationFlows"]
        self.assertEqual(provider["firstBrokerLoginFlowAlias"], flow["alias"])
        self.assertEqual(
            flow["authenticationExecutions"][0]["authenticator"],
            "deny-access-authenticator",
        )

    def test_isolates_interactive_clients_from_introspection(self):
        realm = realm_config(self.config, self.secrets)
        dot, hermes, bridge = realm["clients"]
        self.assertFalse(dot["publicClient"])
        self.assertTrue(hermes["publicClient"])
        for interactive in (dot, hermes):
            self.assertEqual(
                interactive["attributes"]["pkce.code.challenge.method"], "S256"
            )
            self.assertEqual(interactive["optionalClientScopes"], [READ_SCOPE])
        self.assertFalse(bridge["standardFlowEnabled"])
        self.assertFalse(bridge["serviceAccountsEnabled"])
        self.assertFalse(bridge["directAccessGrantsEnabled"])
        (scope,) = realm["clientScopes"]
        subject, resource, introspection = (
            mapper["config"] for mapper in scope["protocolMappers"]
        )
        self.assertEqual(subject["introspection.token.claim"], "true")
        self.assertEqual(
            resource["included.custom.audience"], self.config["PUBLIC_MCP_URL"]
        )
        self.assertEqual(introspection["included.client.audience"], bridge["clientId"])

    def test_rejects_non_loopback_redirect_and_issuer_mismatch(self):
        for key, value in (
            ("OAUTH_HERMES_REDIRECT_URI", "http://example.test/callback"),
            ("OAUTH_DOT_REDIRECT_URI", "https://chatgpt.com/connector/oauth/*"),
            ("PILOT_OAUTH_PUBLIC_ORIGIN", "https://other.example.test"),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                realm_config({**self.config, key: value}, self.secrets)


if __name__ == "__main__":
    unittest.main()
