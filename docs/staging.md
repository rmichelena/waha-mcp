# First end-to-end staging test

Use a dedicated WAHA test instance and number, one WAHA session, one test chat, and one test identity. This procedure starts only the bridge. It assumes a TLS reverse proxy and WAHA have already been set up for staging.

## Collect configuration before starting

| Input | What to confirm |
|---|---|
| WAHA | Version and engine. Confirm that the installed build exposes the official MCP tools `chats-list`, `labels-get-all`, `labels-get-chats-by-label` `chats-get-messages` and `chats-get-message`. The first three populate the inventory. |
| Private network | Whether Docker Compose, WAHA and the HTTPS proxy share the VPS. Record the isolated WAHA Docker network, the proxy network, and the private WAHA `/mcp` URL. With WAHA on another host, use private routing and validate TLS for cross-host traffic. |
| Test scope | The exact WAHA session name and chat ID, and the test user's issuer subject (`sub`). Use a test chat with only consenting participants. |
| HTTPS and OAuth | Public staging origin, real issuer, HTTPS introspection endpoint, and the registration mode and actual OAuth client IDs selected for Dot and Hermes. |
| MCP Events | Exact HTTPS origin or origins of the callbacks used by the target ChatGPT workspace and, if enabled, by the Hermes receiver. Obtain these from the workspace/operator's approved configuration or a trusted integration administrator before enabling. |

Staging grants are scoped to the configured issuer, subject, session and chat. Each explicitly allowed client has a separate grant and subscription namespace. Authorization and consent are handled by the real issuer with the `chat.read` scope. Configure the issuer to grant that scope only to the chosen test identity for this resource. On disconnect, revoke that issuer grant and stop the staging bridge or remove its subscriptions. The test grants are recreated from configuration at startup.

## Configure the issuer

For the GitHub-backed Keycloak option, follow the [pilot login runbook](github-oauth-pilot.md).

1. Choose the OAuth registration supported by your workspace and issuer. Prefer CIMD when available. Otherwise use DCR or a pre-registered client where supported. Configure authorization code with PKCE S256 and copy the **exact** redirect URI from the ChatGPT MCP server management page into the issuer allowlist. The page provides the stable URI where issuer identification is supported, or the callback-specific URI otherwise.
2. For Hermes, register its own OAuth client and the loopback redirect supported by that installation. Configure PKCE and token refresh in the issuer according to the client configuration. Put the allowed client IDs in comma-separated `OAUTH_MCP_CLIENT_IDS`. A single ID is enough for the first test. The earlier `OAUTH_CHATGPT_CLIENT_ID` remains a single-client fallback. Both clients must introspect to the same configured test subject. For pairwise subjects that differ, run separate deployments with their respective subject and client.
3. Bind the access token to the exact `PUBLIC_MCP_URL` audience, including `/mcp`. Carry the OAuth `resource` parameter through authorization and token exchange. Publish authorization server metadata with the exact issuer URL. When using the stable redirect with issuer identification, advertise and return the RFC 9207 `iss` parameter as specified.
4. Create a **separate confidential client for introspection**. The bridge uses `client_secret_basic` over HTTPS. Check that introspection returns `active`, `iss`, `aud` (string or array), `exp` (Unix seconds), space-separated `scope`, `sub`, and `client_id`. A provider that returns different claim names or omits a required claim needs an explicit adapter or provider-side mapping.

[OpenAI OAuth configuration and redirect rules](https://developers.openai.com/plugins/build/auth)

## Prepare Compose and routes

Copy `.env.staging.example` to `.env.staging` and replace its placeholders. Create the three files under the ignored `secrets/` directory. Each file contains the corresponding raw secret.

- `secrets/waha-api-key` holds a **session-scoped WAHA read-only key** for the isolated number.
- `secrets/waha-webhook-key` holds the shared WAHA webhook HMAC key.
- `secrets/oauth-introspection-secret` holds the confidential introspection client secret.

Use secret storage and restrictive host permissions. With Docker Compose file-backed secrets, ensure container UID/GID 10001 can read the files. For example, grant the mapped container group read access and use mode `0440`. Compose mounts them at `/run/secrets`. Treat the SQLite volume as private because it retains callback destinations, verification keys and event metadata.

After deployment approval, point the existing TLS proxy at `waha-bridge:8710` on the proxy network. Route only `/mcp` and `/.well-known/oauth-protected-resource/mcp` for the configured public hostname and preserve the request Host and Authorization headers. The listener on 8710 has no webhook handler. Compose has no host port mappings. When WAHA shares the isolated private Docker network, configure its signed webhook to call **`http://waha-bridge:8715/waha`** on that network. Subscribe to incoming `message` events and configure WAHA to retry **HTTP 503** responses. For split hosts, use a private authenticated route to port 8715. Keep both ports off public host mappings, and keep the webhook off the reverse proxy.

```sh
docker compose --env-file .env.staging config -q
docker compose --env-file .env.staging up -d --build
```

Compose starts only `staging.py`. The image excludes the synthetic OAuth server and lab. `python lab.py --test` remains a separate developer regression command.

[WAHA MCP configuration](https://waha.devlike.pro/docs/apps/mcp/) · [WAHA webhook signing and retry configuration](https://waha.devlike.pro/docs/how-to/events/)

## Verify the real path after approval

1. Fetch `https://<public-host>/.well-known/oauth-protected-resource/mcp`. Confirm the expected resource and issuer. An unauthenticated MCP POST with the correct MCP media headers should challenge with HTTP 401. A public request to `/waha` should return 404.
2. Connect ChatGPT/Dot to the staging `/mcp` endpoint using OAuth and the test identity. Read one page from the allowed chat. Verify reads for another chat or session are denied. Use test data only.
3. Subscribe to `message.created` on the allowed chat. The bridge checks the supplied callback against the configured exact HTTPS origins, verifies public DNS answers on each connection, connects to the checked address with TLS hostname verification, blocks redirects, and requires confirmation of the signed challenge. The callback allowlist applies to verification and delivery. Use the callback supplied by the integration, not the OAuth redirect URL.
4. Generate one new inbound message in the test chat. Confirm WAHA sends a signed webhook over the private network and ChatGPT receives the signed event with `session`, `chat_id`, `message_id` and the timestamp in the envelope. Pass those three IDs to `get_message` and confirm only the event message is returned. Verify an out-of-scope chat produces no delivery. Unsubscribe and confirm the next test message produces no delivery.
5. On rollback, remove the test webhook and ChatGPT connection, revoke the staging OAuth grant and keys, and run `docker compose --env-file .env.staging down`. This leaves the SQLite volume for diagnosis. Apply the staging data-retention policy before deleting it.

The bridge calls the official `chats-get-message` tool with media downloads disabled. Exact lookup requires a full WAHA ID containing the authorized chat ID. Test that the isolated WAHA engine preserves the same full ID across the webhook and lookup response.

[OpenAI MCP Events](https://developers.openai.com/plugins/build/mcp-events) · [Pinned WAHA chat tool implementation](https://github.com/devlikeapro/waha/blob/985aa2de9cadd2eb9320418b669da98ed69fba30/src/apps/mcp/tools/chats.tools.ts)


## Hermes compatibility

A Hermes-side run against the merged lab verified read calls, subscription renewal, and signed delivery with the Hermes client stack. The staging bridge accepts both URL-only unsubscribe requests and requests that include the delivery mode. To test Hermes against staging, configure its own OAuth client registration and verified HTTPS callback origin, start the receiver, and repeat the read, subscribe, inbound event, and unsubscribe checks above. Start with an independent lifecycle test for each client. Check the client-specific discovery and error contracts before enabling simultaneous use. The event payload stays the same for both. A callback must come from the subscribing client and match an approved origin.
