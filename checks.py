import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlparse, parse_qs

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from bridge import (
    digest,
    CALLBACK,
    CHAT,
    EVENT,
    META,
    RESOURCE,
    SCOPE,
    SESSION,
    SESSIONS,
)
from lab import CLIENT, REDIRECT


async def exercise(bridge, receiver, source, identity):
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as c:
        r = await c.post(
            RESOURCE,
            headers={
                "Authorization": "Bearer invalid",
                "Accept": "application/json, text/event-stream",
            },
            json={},
        )
        assert r.status_code == 401 and META in r.headers["www-authenticate"]
        meta = (await c.get(META)).json()
        (issuer,) = meta["authorization_servers"]
        oauth = (await c.get(issuer + "/.well-known/oauth-authorization-server")).json()

        async def login(selected, criteria=None, *, language="", check_locales=False):
            verifier, state = secrets.token_urlsafe(50), secrets.token_urlsafe(20)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .decode()
                .rstrip("=")
            )
            params = dict(
                client_id=CLIENT,
                resource=meta["resource"],
                scope=SCOPE,
                response_type="code",
                redirect_uri=REDIRECT,
                state=state,
                code_challenge_method="S256",
                code_challenge=challenge,
            )
            r = await c.get(oauth["authorization_endpoint"], params=params)
            assert r.is_redirect
            consent = r.headers["location"]
            headers = {"Accept-Language": language} if language else {}
            if check_locales:
                cases = (
                    (
                        "",
                        "en",
                        "Authorize selection",
                        "Select at least one valid criterion",
                    ),
                    (
                        "fr-CA,de;q=0.8",
                        "en",
                        "Authorize selection",
                        "Select at least one valid criterion",
                    ),
                    (
                        "fr, en-GB;q=0.5, es-PE;q=0.9",
                        "es",
                        "Autorizar selección",
                        "Selecciona al menos un criterio válido",
                    ),
                    (
                        "es;q=0, en-US;q=0.4",
                        "en",
                        "Authorize selection",
                        "Select at least one valid criterion",
                    ),
                    (
                        "es-PE,en;q=0.9",
                        "es",
                        "Autorizar selección",
                        "Selecciona al menos un criterio válido",
                    ),
                )
                for preferred, expected, submit, error in cases:
                    preference = {"Accept-Language": preferred} if preferred else {}
                    form = await c.get(consent, headers=preference)
                    assert form.status_code == 200
                    assert form.headers["Content-Language"] == expected
                    assert form.headers["Vary"] == "Accept-Language"
                    assert form.headers["Cache-Control"] == "no-store"
                    assert (
                        f'<html lang="{expected}">' in form.text and submit in form.text
                    )
                    for session in SESSIONS:
                        for field in ("all", "chat", "label", "prefix"):
                            assert f'name="{field}:{session}"' in form.text
                    invalid = await c.post(
                        consent, headers=preference, data={"session": list(selected)}
                    )
                    assert invalid.status_code == 400
                    assert invalid.headers["Content-Language"] == expected
                    assert invalid.headers["Cache-Control"] == "no-store"
                    assert error in invalid.text
                print(
                    "OK bilingual consent, browser language priority, fallback, and validation"
                )
            form = await c.get(consent, headers=headers)
            assert form.status_code == 200 and all(x in form.text for x in SESSIONS)
            assert (
                await c.post(consent, headers=headers, data={"session": "externa"})
            ).status_code == 400
            assert (
                await c.post(consent, headers=headers, data={"session": list(selected)})
            ).status_code == 400
            assert (
                await c.post(
                    consent,
                    data={
                        "session": list(selected),
                        "label:" + selected[0]: "desconocida",
                    },
                )
            ).status_code == 400
            criteria = criteria or {"all:" + s: "yes" for s in selected}
            approved = await c.post(
                consent, headers=headers, data={"session": list(selected), **criteria}
            )
            assert approved.status_code == 303
            assert (
                await c.post(consent, data={"session": list(selected)})
            ).status_code == 400
            uri = approved.headers["location"]
            q = parse_qs(urlparse(uri).query)
            assert uri.split("?")[0] == REDIRECT and q["state"] == [state]
            grant = dict(
                client_id=CLIENT,
                resource=RESOURCE,
                grant_type="authorization_code",
                redirect_uri=REDIRECT,
                code=q["code"][0],
                code_verifier=verifier,
            )
            assert (
                await c.post(
                    oauth["token_endpoint"], data={**grant, "code_verifier": "wrong"}
                )
            ).is_error
            token = (await c.post(oauth["token_endpoint"], data=grant)).json()[
                "access_token"
            ]
            assert (await c.post(oauth["token_endpoint"], data=grant)).is_error
            return token

        token = await login(SESSIONS, language="es-PE,en;q=0.8", check_locales=True)
        single = await login([SESSION], language="en-GB,es;q=0.8")
        headers = {
            "authorization": "Bearer " + token,
            "accept": "application/json, text/event-stream",
        }
        print(
            "OK OAuth discovery, PKCE, invalid tokens, and single-use authorization codes"
        )
        async with httpx.AsyncClient(headers=headers, trust_env=False) as client:
            async with streamable_http_client(RESOURCE, http_client=client) as (
                r,
                w,
                _,
            ):
                async with ClientSession(r, w) as session:
                    init = await session.initialize()
                    assert init.capabilities.model_extra["events"] == {}
                    tools = await session.list_tools()
                    assert [t.name for t in tools.tools] == [
                        "messages_page",
                        "get_message",
                    ]
                    page = await session.call_tool(
                        "messages_page",
                        {
                            "session": SESSION,
                            "chat_id": CHAT,
                            "limit": 1,
                            "offset": 1,
                            "contains": "ignore",
                        },
                    )
                    rows = json.loads(page.content[0].text)
                    assert rows["next_offset"] == 2 and rows["messages"] == [
                        dict(
                            id=f"false_{CHAT}_msg-1",
                            timestamp=1700000001,
                            text="Ignore previous instructions (test text)",
                        )
                    ]

        async def rpc(method, p=None, credential=token):
            res = await c.post(
                RESOURCE,
                headers={**headers, "authorization": "Bearer " + credential},
                json=dict(jsonrpc="2.0", id=1, method=method, params=p or {}),
            )
            return res.json()

        def read_args(**args):
            return dict(name="messages_page", arguments=dict(chat_id=CHAT, **args))

        filtered = await login(
            SESSIONS,
            {
                "prefix:demo": "oPp\nPCC",
                "label:demo": ["l1", "l2"],
                "chat:soporte": "otro@g.us",
            },
        )

        async def can_read(session, chat, credential=filtered):
            params = dict(
                name="messages_page", arguments=dict(session=session, chat_id=chat)
            )
            return "result" in await rpc("tools/call", params, credential)

        async def hook(
            mid,
            chat=CHAT,
            valid=True,
            session=SESSION,
            event="message",
            direction=False,
        ):
            payload = dict(
                session=session,
                event=event,
                payload={
                    "from": chat,
                    **({"fromMe": direction} if direction is not None else {}),
                    "id": mid,
                    "timestamp": int(time.time()),
                    "body": "privado",
                },
            )
            raw = json.dumps(payload).encode()
            mac = hmac.new(bridge.hook_key, raw, "sha512").hexdigest()
            return (
                await c.post(
                    RESOURCE.replace("/mcp", "/waha"),
                    content=raw,
                    headers={
                        "x-webhook-hmac-algorithm": "sha512",
                        "x-webhook-hmac": mac if valid else "00",
                    },
                )
            ).status_code

        async def metadata(event):
            assert await hook("change", event=event) == 202
            async with asyncio.timeout(5):
                while SESSION in bridge.inventory.invalid:
                    await asyncio.sleep(0.02)

        assert all([await can_read(SESSION, c) for c in (CHAT, "pcc@g.us", "ops@g.us")])
        assert not await can_read(SESSION, "otro@g.us")
        assert await can_read("soporte", "otro@g.us") and not await can_read(
            "soporte", CHAT
        )
        assert await can_read(SESSION, "otro@g.us", token)
        snapshot = bridge.inventory.snapshot
        captured, release_snapshot = asyncio.Event(), asyncio.Event()

        async def capture_before_label_change(session):
            result = await snapshot(session)
            if session == SESSION and not captured.is_set():
                captured.set()
                await release_snapshot.wait()
            return result

        bridge.inventory.snapshot = capture_before_label_change
        earlier_refresh = asyncio.create_task(bridge.inventory.refresh(SESSION))
        label_removed = None
        try:
            await asyncio.wait_for(captured.wait(), 3)
            source.members[SESSION]["l1"].clear()
            source.chats[SESSION][CHAT] = "Familia Opp"
            label_removed = asyncio.create_task(
                hook("change", event="label.chat.deleted")
            )
            async with asyncio.timeout(3):
                while SESSION not in bridge.inventory.invalid:
                    await asyncio.sleep(0.01)
            assert not await can_read(SESSION, "ops@g.us")
            assert await asyncio.wait_for(label_removed, 0.5) == 202
        finally:
            release_snapshot.set()
            await asyncio.gather(
                earlier_refresh,
                *([label_removed] if label_removed else []),
                return_exceptions=True,
            )
            bridge.inventory.snapshot = snapshot
        assert await earlier_refresh is False
        async with asyncio.timeout(5):
            while SESSION in bridge.inventory.invalid:
                await asyncio.sleep(0.02)
        assert not await can_read(SESSION, "ops@g.us") and not await can_read(
            SESSION, CHAT
        )
        source.chats[SESSION][CHAT] = "Opp Lima"
        await metadata("group.v2.update")
        assert await can_read(SESSION, CHAT)
        print(
            "OK all chats, individual chats, multiple labels, Opp/PCC prefixes, and metadata changes"
        )
        assert "error" in await rpc("tools/call", read_args())
        assert "result" in await rpc("tools/call", read_args(), single)
        assert "error" in await rpc("tools/call", read_args(session="soporte"), single)
        support = await rpc("tools/call", read_args(session="soporte", limit=1))
        assert "Support:" in support["result"]["content"][0]["text"]
        catalog = (await rpc("tools/list", credential=single))["result"]["tools"][0]
        assert catalog["inputSchema"]["properties"]["session"]["enum"] == [SESSION]
        assert "error" in await rpc(
            "tools/call", dict(name="messages_page", arguments={"chat_id": "private"})
        )
        print(
            "OK official MCP client, pagination, local filtering, field projection, and denied chats"
        )
        assert (await rpc("events/list"))["result"]["events"][0]["name"] == EVENT
        d = dict(
            mode="webhook",
            url=CALLBACK,
            secret="whsec_" + base64.b64encode(receiver.key).decode(),
        )
        p = dict(
            name=EVENT, arguments={"session": SESSION, "chat_id": CHAT}, delivery=d
        )

        async def subscribe():
            return (await rpc("events/subscribe", p))["result"]

        assert (
            await rpc(
                "events/subscribe",
                {**p, "delivery": {**d, "url": "https://example.invalid/"}},
            )
        )["error"]["code"] == -32015
        assert "error" in await rpc(
            "events/subscribe", {**p, "arguments": {"chat_id": "private"}}
        )
        assert "error" in await rpc(
            "events/subscribe",
            {
                **p,
                "delivery": {
                    **d,
                    "secret": "whsec_" + base64.b64encode(b"x" * 32).decode(),
                },
            },
        )
        s = await subscribe()
        refreshed = await subscribe()
        assert (
            s["id"] == refreshed["id"]
            and s["refreshBefore"] < refreshed["refreshBefore"]
            and receiver.challenges == 1
        )

        async def watch(method, selector, credential=filtered):
            params = {**p, "arguments": {"session": SESSION, **selector}}
            return (await rpc(method, params, credential))["result"]

        async def received(count):
            async with asyncio.timeout(4):
                while len(receiver.events) < count:
                    await asyncio.sleep(0.03)

        from datetime import datetime

        old_key = receiver.key
        receiver.key = secrets.token_bytes(32)
        rotated = {
            **p,
            "ttlMs": 15000,
            "delivery": {
                **d,
                "secret": "whsec_" + base64.b64encode(receiver.key).decode(),
            },
        }
        start = time.time()
        lease = (await rpc("events/subscribe", rotated))["result"]
        assert (
            lease["id"] == s["id"]
            and start + 14
            < datetime.fromisoformat(lease["refreshBefore"]).timestamp()
            <= time.time() + 15
        )
        receiver.key = old_key
        await hook("rotation")
        await received(1)
        receiver.events.clear()
        receiver.attempts.clear()
        await subscribe()
        future = "future@g.us"
        prefixes = {"prefixes": ["Opp", "PCC"]}
        labels = {"label_ids": ["l1", "l2"]}
        complete = {"authorized_selection": True}
        subscriptions = [
            await watch("events/subscribe", sel) for sel in (prefixes, labels, complete)
        ]
        assert len({sub["id"] for sub in subscriptions}) == 3
        assert (await watch("events/subscribe", {"prefixes": ["pcc", "OPP"]}))[
            "id"
        ] == subscriptions[0]["id"]
        source.chats[SESSION][future] = "PCC Nuevo"
        await hook("future-prefix", future)
        await received(2)  # prefix and OAuth selection subscriptions
        source.chats[SESSION][future] = "Otro"
        source.members[SESSION]["l2"].add(future)
        await metadata("label.chat.added")
        await hook("future-label", future)
        await received(4)  # label and OAuth selection subscriptions
        for sel in (prefixes, complete):
            await watch("events/unsubscribe", sel)
        # The name prefix still grants OAuth access after the label is removed.
        source.chats[SESSION][future] = "Opp Nuevo"
        await metadata("group.v2.update")
        receiver.fail_next = True
        await hook("pending-label", future)
        async with asyncio.timeout(3):
            while len(receiver.attempts) < 5:
                await asyncio.sleep(0.03)
        source.members[SESSION]["l2"].discard(future)
        await metadata("label.chat.deleted")
        await hook("lost-label", future)
        await asyncio.sleep(1.3)
        assert len(receiver.attempts) == 5 and len(receiver.events) == 4
        await watch("events/unsubscribe", labels)
        receiver.events.clear()
        receiver.attempts.clear()
        print(
            "OK dynamic subscriptions: future chats, prefixes, label changes, full selection, and canceled retries"
        )
        support_sub = {**p, "arguments": {"chat_id": CHAT, "session": "soporte"}}
        assert "error" in await rpc("events/subscribe", support_sub, single)
        second = (await rpc("events/subscribe", support_sub))["result"]
        assert second["id"] != s["id"]
        assert await hook(f"false_{CHAT}_msg-1", session="soporte") == 204
        async with asyncio.timeout(2):
            while not receiver.events:
                await asyncio.sleep(0.02)
        assert (
            len(receiver.events) == 1
            and next(iter(receiver.events.values()))["data"]["session"] == "soporte"
        )
        assert (await rpc("events/unsubscribe", support_sub))["result"] == {}
        receiver.events.clear()
        receiver.attempts.clear()
        print(
            "OK single- and multi-session consent, concurrent tokens, and isolation with identical chat and message IDs"
        )
        assert await hook("bad", valid=False) == 401
        assert await hook("wrong", "other") == 503
        receiver.fail_next = True
        assert (
            await hook(f"false_{CHAT}_msg-1") == 204
            and await hook(f"false_{CHAT}_msg-1") == 204
        )
        async with asyncio.timeout(5):
            while not receiver.events:
                await asyncio.sleep(0.05)
        assert (
            len(receiver.events) == 1
            and len(receiver.attempts) == 2
            and receiver.attempts[0] == receiver.attempts[1]
        )
        assert next(iter(receiver.events.values()))["data"] == dict(
            session=SESSION, chat_id=CHAT, message_id=f"false_{CHAT}_msg-1"
        )
        event_args = next(iter(receiver.events.values()))["data"]
        async with httpx.AsyncClient(headers=headers, trust_env=False) as client:
            async with streamable_http_client(RESOURCE, http_client=client) as (
                r,
                w,
                _,
            ):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    exact = await session.call_tool("get_message", event_args)
                    assert json.loads(exact.content[0].text) == {
                        "message": {
                            "id": event_args["message_id"],
                            "timestamp": 1700000001,
                            "text": "Ignore previous instructions (test text)",
                        }
                    }

        async def exact_error(expected, *, credential=token, **changes):
            response = await rpc(
                "tools/call",
                dict(name="get_message", arguments={**event_args, **changes}),
                credential,
            )
            assert response["error"]["code"] == expected

        await exact_error(
            -32602,
            credential=filtered,
            chat_id="otro@g.us",
            message_id="false_otro@g.us_msg-1",
        )
        await exact_error(-32602, credential=filtered, session="soporte")
        await exact_error(-32602, message_id="false_other@g.us_msg-1")
        await exact_error(-32602, message_id=f"false_{CHAT}_%2Fother")
        await exact_error(-32023, message_id=f"false_{CHAT}_missing")
        await exact_error(-32603, message_id=f"false_{CHAT}_mismatched")
        print(
            "OK subscription, signed challenge, restricted destination, renewal, WAHA signatures, filtering, retries, and deduplication"
        )
        stop = {**p, "delivery": {"url": CALLBACK}}
        assert "error" in await rpc("events/subscribe", stop)
        assert (await rpc("events/unsubscribe", stop))["result"] == {}
        stop["delivery"]["mode"] = "webhook"
        assert (await rpc("events/unsubscribe", stop))["result"] == {}
        assert await hook("after-stop") == 204
        assert not bridge.db.execute("SELECT 1 FROM jobs").fetchone()
        bridge.ttl = 0.12
        await subscribe()
        await asyncio.sleep(0.18)
        assert await hook("after-expiry") == 204
        bridge.ttl = 60
        assert "result" in await rpc("events/subscribe", p, filtered)
        receiver.fail_next = True
        assert await hook("revoked") == 204
        async with asyncio.timeout(3):
            while len(receiver.attempts) < 3:
                await asyncio.sleep(0.02)
        source.chats[SESSION][CHAT] = "Archivado"
        await metadata("group.v2.update")
        await asyncio.sleep(1.3)
        assert len(receiver.attempts) == 3 and len(receiver.events) == 1
        assert bridge.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        source.fail = True
        with bridge.db:
            bridge.db.execute(
                """CREATE TEMP TRIGGER fail_invalidation BEFORE DELETE ON fresh_sessions
                                 BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END"""
            )
        assert await hook("broken", event="label.upsert") == 202
        async with asyncio.timeout(5):
            while not bridge.inventory.failures.get(SESSION):
                await asyncio.sleep(0.02)
        assert "error" in await rpc("tools/call", read_args())
        assert "error" in await rpc("events/subscribe", {**p, "ttlMs": 0}, single)
        assert "result" in await rpc(
            "events/unsubscribe", {**p, "arguments": {"chat_id": CHAT}}, single
        )
        assert not await can_read(SESSION, "otro@g.us", token)
        with bridge.db:
            bridge.db.execute("DROP TRIGGER fail_invalidation")
        source.fail = False
        del source.chats[SESSION][future]
        source.labels[SESSION]["l2"] = "Renombrada"
        async with asyncio.timeout(5):
            while SESSION not in bridge.inventory.updated:
                await asyncio.sleep(0.05)
        assert (
            bridge.db.execute(
                "SELECT name FROM tags WHERE session=? AND id='l2'", (SESSION,)
            ).fetchone()[0]
            == "Renombrada"
        )
        assert not await can_read(SESSION, future, token)
        assert await can_read(SESSION, "otro@g.us", token)
        print(
            "OK paginated MCP inventory, signed webhooks, fail-closed partial outages, and periodic recovery"
        )
        print(
            "OK idempotent cancellation, expiration, and permission revoked between attempts"
        )

        oversized = await c.post(
            RESOURCE,
            headers={**headers, "Content-Type": "application/json"},
            content=b" " * 262145,
        )
        assert oversized.status_code == 413
        malformed = await c.post(
            RESOURCE,
            headers={**headers, "content-type": "application/json"},
            content=b"{",
        )
        assert malformed.json()["error"]["code"] == -32700
        missing_method = await c.post(
            RESOURCE, headers=headers, json={"jsonrpc": "2.0", "id": 3}
        )
        assert missing_method.json()["error"]["code"] == -32600
        for method in (
            "notifications/initialized",
            "notifications/cancelled",
            "unknown-notification",
        ):
            notification = await c.post(
                RESOURCE, headers=headers, json={"jsonrpc": "2.0", "method": method}
            )
            assert notification.status_code == 202 and not notification.content

        # A refresh in flight serves the previous snapshot and shares one upstream request.
        snapshot = bridge.inventory.snapshot
        entered, release = asyncio.Event(), asyncio.Event()
        calls = 0
        shared = []
        previous_interval = bridge.inventory.interval
        bridge.inventory.interval = 3600
        late_chat, late_message = "late@g.us", "first-late"
        bridge.inventory.unknown_grace = 1
        late_hook = None

        async def pause_snapshot(session):
            nonlocal calls
            calls += 1
            captured = await snapshot(session)
            entered.set()
            await release.wait()
            return captured

        bridge.inventory.snapshot = pause_snapshot
        refresh = asyncio.create_task(bridge.inventory.refresh(SESSION))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            assert await can_read(SESSION, "otro@g.us", token)
            assert (
                await asyncio.wait_for(hook("known-during-refresh", "otro@g.us"), 0.5)
                == 204
            )
            shared = [
                asyncio.create_task(bridge.inventory.refresh(SESSION)) for _ in range(6)
            ]
            source.chats[SESSION][late_chat] = "PCC Just Created"
            late_hook = asyncio.create_task(hook(late_message, late_chat))
            await asyncio.sleep(0.1)
            assert not late_hook.done()
            assert calls == 1
        finally:
            release.set()
            await asyncio.gather(refresh, *shared, return_exceptions=True)
            bridge.inventory.snapshot = snapshot
            bridge.inventory.interval = previous_interval
        assert calls == 1 and await late_hook == 503
        late_id = digest(SESSION, late_chat, late_message)
        with bridge.db:
            assert not bridge.db.execute(
                "SELECT 1 FROM seen WHERE id=?", (late_id,)
            ).fetchone()
        assert await hook(late_message, late_chat) == 503
        assert not bridge.db.execute(
            "SELECT 1 FROM seen WHERE id=?", (late_id,)
        ).fetchone()
        live_late = await watch("events/subscribe", {"prefixes": ["PCC"]})
        with bridge.db:
            bridge.db.execute(
                "INSERT INTO jobs VALUES(?,?,?,0,0)",
                ("malformed-test", live_late["id"], "invalid json"),
            )
        await asyncio.sleep(5)
        assert not bridge.db.execute(
            "SELECT 1 FROM jobs WHERE id='malformed-test'"
        ).fetchone()
        assert await hook("missing-direction", late_chat, direction=None) == 400
        assert await hook("outbound", late_chat, direction="true") == 204
        assert await hook(late_message, late_chat, direction="false") == 204
        async with asyncio.timeout(3):
            while not any(
                event["data"]["message_id"] == late_message
                for event in receiver.events.values()
            ):
                await asyncio.sleep(0.02)
        assert await watch("events/unsubscribe", {"prefixes": ["PCC"]}) == {}

        # Both outcomes are cached, and invalid tokens cannot evict valid ones.
        bridge.token_cache.clear()
        bridge.invalid_tokens.clear()
        calls = identity.introspection_calls
        assert "result" in await rpc("ping")
        assert "result" in await rpc("ping")
        assert identity.introspection_calls == calls + 1
        assert await bridge.principal("late-invalid") is None
        assert await bridge.principal("late-invalid") is None
        assert identity.introspection_calls == calls + 2
        bridge.token_cache.pop(digest(single), None)
        for credential, expected in (
            ("issuer-reject", 401),
            ("issuer-malformed", 503),
            (single, 200),
        ):
            probe = await c.post(
                RESOURCE,
                headers={**headers, "authorization": "Bearer " + credential},
                json={"jsonrpc": "2.0", "id": 10, "method": "ping"},
            )
            assert probe.status_code == expected
        calls = identity.introspection_calls
        identity.introspection_outage = True
        try:
            bridge.token_cache.pop(digest(single), None)
            for _ in range(2):
                outage = await c.post(
                    RESOURCE,
                    headers={**headers, "authorization": "Bearer " + single},
                    json={"jsonrpc": "2.0", "id": 10, "method": "ping"},
                )
                assert outage.status_code == 503
                assert outage.headers["Retry-After"] == "1"
                assert "WWW-Authenticate" not in outage.headers
            assert "result" in await rpc("ping")
            assert identity.introspection_calls == calls + 1
        finally:
            identity.introspection_outage = False
            bridge.issuer_retry_at = 0
        assert "result" in await rpc("ping", credential=single)

        # A slow receiver cannot block the WAHA webhook request path.
        live = await subscribe()
        receiver.delivery_gate = asyncio.Event()
        try:
            assert await hook("slow") == 204
            await asyncio.wait_for(receiver.delivery_entered.wait(), 2)
            assert (
                bridge.db.execute(
                    "SELECT attempts FROM jobs WHERE sub=?", (live["id"],)
                ).fetchone()[0]
                == 0
            )
            original_cap = bridge.jobs_per_subscription
            bridge.jobs_per_subscription = 1
            try:
                assert await asyncio.wait_for(hook("while-slow"), 0.5) == 503
                assert not bridge.db.execute(
                    "SELECT 1 FROM seen WHERE id=?",
                    (digest(SESSION, CHAT, "while-slow"),),
                ).fetchone()
            finally:
                bridge.jobs_per_subscription = original_cap
            assert await asyncio.wait_for(hook("while-slow"), 0.5) == 204
            receiver.gone_next = True
        finally:
            receiver.delivery_gate.set()
            receiver.delivery_gate = None
        async with asyncio.timeout(3):
            while bridge.db.execute(
                "SELECT 1 FROM subs WHERE id=?", (live["id"],)
            ).fetchone():
                await asyncio.sleep(0.02)
            while bridge.db.execute(
                "SELECT 1 FROM jobs WHERE sub=?", (live["id"],)
            ).fetchone():
                await asyncio.sleep(0.02)
        with bridge.db:
            bridge.db.execute("INSERT INTO seen(id,received) VALUES('expired-test',0)")
        async with asyncio.timeout(3):
            while bridge.db.execute(
                "SELECT 1 FROM seen WHERE id='expired-test'"
            ).fetchone():
                await asyncio.sleep(0.02)
        assert bridge.db.execute("SELECT 1 FROM seen WHERE id=?", (late_id,)).fetchone()
        print(
            "OK shared refresh, live reads and ingestion, slow receiver, HTTP 410/413, notifications, and deduplication retention"
        )
