# waha-mcp

Give an MCP client read-only access to selected WhatsApp chats and notify it when an incoming message matches a subscription. One ASGI service exposes `POST /mcp` and accepts signed WAHA webhooks at `POST /waha`. It calls the official WAHA MCP server for messages and chat metadata. The runnable lab uses a synthetic WAHA server, a test OAuth provider, and a local HTTPS callback receiver.

For the separate Docker Compose staging entry point, see the [first end-to-end staging runbook](docs/staging.md).

## Run locally

Use Linux, Python 3.12, and OpenSSL with `-addext` support. Ports 8710–8713 must be available on loopback. From the repository root:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python lab.py --test
```

Installation downloads the pinned dependencies. The test itself uses local connections and prints ten `OK` lines on success. Run Python with assertions enabled. A Pydantic warning about the fixture's `lifespan` annotation and error logs from intentionally simulated failures can appear during a successful run.

Run `python lab.py` to leave the lab running. To inspect OAuth discovery from another terminal:

```sh
curl http://127.0.0.1:8710/.well-known/oauth-protected-resource/mcp
```

Stop the lab before running the tests again. The bridge listens on port 8710, the identity fixture on 8711, synthetic WAHA on 8712, and the HTTPS receiver on 8713. The registered test client is `synthetic-client`. The test intercepts the redirect to `http://127.0.0.1:8714/return`, checks its state, and exchanges the authorization code. Each run generates its own keys and TLS certificate.

## Authentication and consent

Clients authenticate to the bridge using OAuth authorization code with PKCE S256. The bridge introspects the bearer token and checks issuer, audience, scope, subject, and expiry. It caches valid results for up to five seconds, bounded by token expiry, and invalid results for one second in a separate bounded cache. If the issuer is unavailable, requests that need fresh introspection return HTTP 503 with `Retry-After: 1`. A rejected token returns HTTP 401. Transport errors, HTTP 429, and upstream 5xx responses pause fresh introspection for one second. A malformed response fails only the current request. Only the bridge's upstream client holds the WAHA API key. The lab generates that key in memory. A deployment can inject a private environment variable or use a secrets manager.

The consent screen uses the browser’s `Accept-Language` preferences for English or Spanish and defaults to English when no supported language is requested. Session, chat, and label names are shown as supplied by WAHA. The screen lists the sessions the user may authorize. The lab gives Alice session access to `demo` and `soporte`. Select one or both and choose the chats separately for each. Every option starts unchecked. Selecting a session requires at least one criterion.

| Selection | Chats included |
|---|---|
| All permitted chats | Current and future chats the user may access in that session. This option takes precedence. |
| Individual chats | Selected chat IDs, including after a rename. |
| Labels | Chats carrying any selected label ID in the session. |
| Name prefixes | Chat names beginning with any entered prefix, using literal case-insensitive matching. Enter one prefix per line, for example `Opp` and `PCC`. |

Individual chats, labels, and prefixes combine by union within the server-managed permissions. Each OAuth grant belongs to a user and client and has its own rules and subscriptions. The bridge supports simultaneous grants. A single multi-session grant also works with clients that keep only one connection per server. Pass `session` when the grant covers multiple sessions, including when only one of them currently has fresh inventory. Tool and event schemas list the available sessions.

## Read messages

The consent form shows each selectable chat’s name and ID. Copy the ID from the form, or use the `chat_id` in a delivered event. Call `messages_page` with arguments such as:

```json
{"session":"soporte","chat_id":"synthetic@g.us","limit":20,"offset":0}
```

The tool accepts offsets from 0 to 10,000 and page sizes from 1 to 50 (default 20). Optional `contains` performs a case-insensitive search within the retrieved page, up to 120 characters. The next offset follows the upstream page even if the search found no matches. A full page may require one final empty request. Each result contains a message ID, timestamp, and up to 8,000 characters of untrusted text. Inventory and message requests set `merge=false` to preserve each authorized WAHA chat ID. The bridge fixes `downloadMedia=false` and `_data=false` and discards extra upstream fields.

Call `get_message` with the `session`, `chat_id`, and full WAHA `message_id` from a `message.created` event or a message page. The full ID includes the chat ID. The bridge checks that both IDs agree and that the OAuth grant still permits the chat after the upstream call. The result contains a single message with its ID, timestamp, and text.

The MCP tool registry keeps read operations explicit. Both readers share chat authorization, the read-only WAHA client, and a narrow response projection. A future send tool belongs in a separate write path with its own OAuth scope, server-side recipient grants, and write credential. Events remain a signed notification of message IDs.

## Keep chat names and labels current

For each session the bridge pages through `chats-list` in ascending chat ID order, requesting up to 100 per page and stopping at an empty page, calls `labels-get-all`, and fetches membership with `labels-get-chats-by-label`. It replaces each session's snapshot in a SQLite transaction. The initial load and subsequent 60-second reconciliations pick up changes even when a webhook is missed. Signed label and group membership/update webhooks trigger an earlier refresh, as does a message from an unknown chat. Overlapping refreshes share one fetch per session. A still-fresh snapshot stays available during periodic reconciliation. A signed metadata change immediately suspends access and queued deliveries for that session. The bridge acknowledges the webhook with HTTP 202 and reconciles in the background. The session becomes available once a snapshot started after the change succeeds. A failed refresh invalidates it, pauses affected deliveries, and backs off exponentially from 2 to 64 seconds. Unknown chats observe a one-second cooldown after a successful refresh. If a chat is still missing after an on-demand refresh, further unknown-chat refreshes in that session wait five seconds. If an unknown chat is still absent after the shared refresh, or the required refresh fails or must wait, the webhook receives HTTP 503 without recording the message as seen. Configure WAHA to retry non-2xx webhook responses so it resends the message once the inventory contains the chat. [WAHA labels and events](https://waha.devlike.pro/docs/how-to/labels/)

## Subscribe to message events

The stateless Streamable HTTP endpoint negotiates MCP version `2025-03-26` and advertises `tools` and `events`. Use `events/list` to discover `message.created`. Choose one of these `arguments` objects for `events/subscribe`:

| Watch | Arguments |
|---|---|
| One chat | `{"session":"demo","chat_id":"synthetic@g.us"}` |
| The entire authorized selection | `{"session":"demo","authorized_selection":true}` |
| Project name prefixes | `{"session":"demo","prefixes":["Opp","PCC"]}` |
| Either of two labels | `{"session":"demo","label_ids":["l1","l2"]}` |
| A matching prefix or label | `{"session":"demo","prefixes":["Opp","PCC"],"label_ids":["l1"]}` |

The label IDs above belong to the lab. New chats enter an existing subscription once they appear in inventory and match both its selector and the grant. Renaming or relabeling a chat can change membership. Only incoming messages produce events. The bridge checks current permissions and filter membership when queuing a message and before each delivery attempt.

Supply the callback URL and signing secret in the event method's `delivery` object. The lab accepts only `https://127.0.0.1:8713/events`, verifies TLS, disables redirects, and sends a signed challenge before activation. Successful verification is cached for 60 seconds per subscription and key. Repeating the same subscription refreshes its lease. The default and maximum lifetime are one hour. A positive integer `ttlMs` can request a shorter lease. A null value receives the finite default. When a renewal rotates the signing key, events carry both signatures for up to 60 seconds or until expiry. `refreshBefore` reports expiry and `cursor: null` indicates that historical replay is unavailable. Unsubscribe with the same event, selector, and destination to remove the subscription and cancel queued deliveries.

The WAHA endpoint checks the declared algorithm and HMAC-SHA512 over the original request bytes. Event data contains session, chat, and message IDs. The envelope carries the message timestamp. Deduplication and queuing share a transaction. Each subscription holds up to 1,000 pending jobs. If full, the bridge returns HTTP 503 and rolls back the enqueue and deduplication record, so WAHA can retry. Deliveries use Standard Webhooks signatures and stable event IDs across retries. Transport errors, HTTP 408, 429, and 5xx responses allow up to three attempts with one- and two-second backoffs. Failed attempts count toward the limit after the request returns or fails. Events that exhaust their attempts are dropped. If the service stops mid-attempt, the queued event can be sent again with the same ID on restart. HTTP 410 retires a subscription and 413 drops the delivery. Receivers should deduplicate by event ID if an acknowledgment is lost. [WAHA webhook signing](https://waha.devlike.pro/docs/how-to/events/#hmac-authentication) · [OpenAI MCP Events](https://developers.openai.com/plugins/build/mcp-events)

## Test coverage and deployment limits

The suite uses the official Python MCP client for initialization, tool discovery, and message reads, including exact lookup from a delivered event, and JSON-RPC for the event extension. It exercises OAuth discovery, invalid tokens and PKCE, single-use codes, multi-session consent, browser language negotiation, localized validation, pagination, denied chats, chat and label updates, scoped events, callback verification, invalid signatures, retries, duplicates, renewal, cancellation, expiration, and permission changes between attempts. It also covers shared refreshes, reads and ingestion during refresh, ingestion during a slow callback, HTTP 410 and 413, JSON-RPC parse errors, invalid requests and notification acknowledgments, and cleanup of expired deduplication records. The suite checks recovery after an inventory fetch and invalidation write both fail, a new chat missing from an in-flight snapshot, OAuth cache behavior, malformed delivery jobs, and retrying an unseen message after the cooldown.

Compatibility has been tested with the local fixtures. A real WAHA engine and a ChatGPT or Dot connection still require integration testing. The inventory budget is 30 seconds and fewer than 10,000 chats per session. Verify engine-specific metadata shapes and label support before deployment.

The test identity provider automatically authenticates the synthetic user. Production needs a real provider, authenticated introspection, an HTTPS resource URL, registered client redirect URIs, and grant removal on disconnect or revocation. Use session-scoped read credentials for WAHA. For public callbacks, configure allowed destinations, validate public addresses on each connection, connect to the validated address with TLS hostname verification, and block redirects. [ChatGPT OAuth guidance](https://developers.openai.com/apps-sdk/build/auth/)

SQLite stores subscriptions, deduplication records, and pending jobs on disk. The launcher deletes its temporary directory on exit. A deployment needs durable storage, encryption for signing keys, retention rules, quotas, monitoring, and coordination across workers. The lab uses one delivery worker. It serializes callbacks and subscription changes per subscription while webhook ingestion proceeds independently. Deduplication records are retained for seven days by default. Set `WAHA_SEEN_RETENTION_SECONDS` to change the window. Any downstream action in response to a message belongs to the subscribing client.

## Upstream and license

The protocol reference is WAHA Core commit `985aa2de9cadd2eb9320418b669da98ed69fba30` on the `core` branch. Its MCP controller exposes `/mcp`. The official `chats-get-messages` tool accepts session, chat, and pagination parameters and returns a text block containing a JSON envelope with `status` and `response`. The bridge calls that server over MCP. The simulator implements the subset used by the bridge. [Pinned WAHA MCP implementation](https://github.com/devlikeapro/waha/tree/985aa2de9cadd2eb9320418b669da98ed69fba30/src/apps/mcp) · [Chat tools](https://github.com/devlikeapro/waha/blob/985aa2de9cadd2eb9320418b669da98ed69fba30/src/apps/mcp/tools/chats.tools.ts) · [WAHA MCP configuration](https://waha.devlike.pro/docs/apps/mcp/)

This project is licensed under Apache 2.0. Python dependencies retain their respective licenses. [Project license](LICENSE) · [Upstream license](https://github.com/devlikeapro/waha/blob/985aa2de9cadd2eb9320418b669da98ed69fba30/LICENSE)
