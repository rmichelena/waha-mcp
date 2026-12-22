# Pilot login with GitHub and Keycloak

Use this option with [isolated WAHA staging](staging.md). GitHub authenticates the pilot user, who can use their existing passkey. Keycloak issues the MCP access and refresh tokens. The bridge authorizes the preconfigured test subject and a single WAHA test chat. GitHub login may reuse an existing browser session.

## Register identities and OAuth clients

1. Choose an HTTPS origin for the pilot issuer. Set `PILOT_OAUTH_PUBLIC_ORIGIN` to that origin, `OAUTH_ISSUER` to the origin plus `/realms/waha-pilot`, and `OAUTH_INTROSPECTION_URL` to the issuer plus `/protocol/openid-connect/token/introspect`. Put the existing reverse proxy address or private subnet in `PILOT_OAUTH_PROXY_ADDRESSES`.
2. Create a dedicated GitHub OAuth App. Its authorization callback URL is the issuer plus `/broker/github/endpoint`. Set its client ID in `PILOT_GITHUB_OAUTH_CLIENT_ID` and save the app's secret in `secrets/github-oauth-secret`. Use only the GitHub identity scopes required by the provider. The Keycloak GitHub broker defaults to `user:email`.
3. Obtain the pilot account's numeric GitHub ID and current login from GitHub. Set `PILOT_GITHUB_USER_ID` and `PILOT_GITHUB_LOGIN`. Generate a UUID for `OAUTH_TEST_SUBJECT` and use it unchanged across restarts. The realm pre-links this subject to the numeric GitHub ID. A first-login flow denies unlinked GitHub identities. The pilot skips Keycloak's local profile-completion prompt because it binds the account by GitHub ID and leaves email login and recovery disabled.
4. Give Dot and Hermes different client IDs and put both in `OAUTH_MCP_CLIENT_IDS`. Set `OAUTH_DOT_REDIRECT_URI` to the exact URL shown by ChatGPT for a pre-registered client. Create its confidential client secret in `secrets/dot-oauth-secret` and enter it in ChatGPT's client configuration. Hermes uses a public client with PKCE and the loopback callback path configured in that installation. `http://127.0.0.1/callback` permits a dynamic loopback port with that path under Keycloak's redirect handling.
5. Set a different `OAUTH_INTROSPECTION_CLIENT_ID` and generate `secrets/oauth-introspection-secret`. The confidential client can introspect resource tokens. Both interactive clients request `chat.read` and use authorization code with PKCE S256. The pilot dedicates those client registrations to one resource. A scope mapper fixes the access token audience to the exact `PUBLIC_MCP_URL` and includes the introspection client in that audience.

[Keycloak GitHub identity provider](https://www.keycloak.org/docs/latest/server_admin/#_github) · [GitHub OAuth app registration](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/creating-an-oauth-app) · [OpenAI MCP authentication](https://developers.openai.com/plugins/build/auth)

## Render and start the pilot issuer

With the project requirements installed and `.env.staging` filled in:

```sh
python oauth/render_realm.py
docker compose --env-file .env.staging -f compose.yaml -f compose.oauth.yaml config -q
docker compose --env-file .env.staging -f compose.yaml -f compose.oauth.yaml up -d waha-oauth
```

The renderer writes `secrets/waha-pilot-realm.json` with permissions `0600`. It refuses to overwrite an existing file. The rendered realm includes secrets. Grant the Keycloak container's mapped user or group read access to that file before starting, using restrictive permissions such as `0440` with the mapped group. Retain the existing read-access setup for the bridge's own secret files.

Route the pilot HTTPS origin to `waha-oauth:8780` on the configured proxy network. Forward the pilot realm's discovery, `/protocol/openid-connect/`, `/broker/github/`, and `/login-actions/` paths plus `/resources/` for theme assets. Keep the admin console and account management private. Overwrite forwarded headers at the proxy. The Compose overlay publishes no host ports. The `dev-file` database and persistent volume are for this single-node pilot.

Keycloak imports a missing realm at startup. Changes to the render inputs will not replace an existing realm in its persistent volume. Use Keycloak administration for subsequent changes or create a fresh pilot volume after considering the loss of sessions and grants.

[Keycloak proxy configuration](https://www.keycloak.org/server/reverseproxy) · [Keycloak startup realm import](https://www.keycloak.org/server/importExport)

## Verify after the GitHub app and staging routes are ready

- Compare the HTTPS discovery document at `<issuer>/.well-known/openid-configuration` against the configured issuer. Check authorization code, S256, token, and introspection endpoints.
- Sign in with the pre-linked GitHub account, approve `chat.read`, and confirm the bridge accepts the issued token. Verify that an unlinked account cannot use the pilot realm. Exercise the Hermes refresh flow and the ChatGPT connector's authorization callback.
- Run the read, signed event, exact lookup, and unsubscribe trial in the [staging runbook](staging.md). Keep the test number, chat, and callback origins isolated from regular WhatsApp traffic.
