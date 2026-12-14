"""Per-session metadata snapshots from the official WAHA MCP server."""

import asyncio
import json
import logging
import sqlite3
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


def chat_id(value):
    if isinstance(value, dict):
        value = value.get("_serialized")
    if not isinstance(value, str) or not value:
        raise ValueError("invalid chat id")
    return value


class Inventory:
    def __init__(self, db, url, key, sessions):
        self.db, self.url, self.key = db, url, key
        self.sessions = tuple(sessions)
        self.inflight = {}
        self.metadata_revision = {}
        self.wakeup = asyncio.Event()
        self.unknown_retry_at = {}
        self.retry_at = {}
        self.failures = {}
        self.unknown_grace = 1
        self.updated = {}
        self.interval = 60
        self.page_size = 100
        self.invalid = set()
        db.create_function("inventory_fresh", 2, self.fresh)
        db.executescript("""
          CREATE TABLE IF NOT EXISTS inventory_chats(session TEXT,chat TEXT,title TEXT NOT NULL,PRIMARY KEY(session,chat));
          CREATE TABLE IF NOT EXISTS inventory_labels(session TEXT,id TEXT,name TEXT NOT NULL,PRIMARY KEY(session,id));
          CREATE TABLE IF NOT EXISTS session_access(user TEXT,session TEXT,PRIMARY KEY(user,session));
          CREATE TABLE IF NOT EXISTS fresh_sessions(session TEXT PRIMARY KEY, until REAL);
          DELETE FROM fresh_sessions;
          DROP VIEW IF EXISTS eligible;
          CREATE VIEW eligible AS
            SELECT DISTINCT a.user,i.session,i.chat,i.title FROM inventory_chats i
            JOIN (SELECT user,session,chat FROM grants UNION ALL SELECT user,session,NULL FROM session_access) a
            ON a.session=i.session AND (a.chat IS NULL OR a.chat=i.chat)
            JOIN fresh_sessions f ON f.session=i.session AND inventory_fresh(f.session,f.until);
        """)

    def fresh(self, session, until):
        return session not in self.invalid and until > time.time()

    async def rows(self, api, tool, **args):
        result = await api.call_tool(tool, args)
        if result.isError:
            raise ValueError("tool failed")
        envelope = json.loads(result.content[0].text)
        rows = json.loads(envelope["response"])
        if envelope["status"] != 200 or not isinstance(rows, list):
            raise ValueError("invalid inventory")
        return rows

    async def snapshot(self, session):
        chats, tags = {}, []
        async with httpx.AsyncClient(
            headers={"X-Api-Key": self.key}, trust_env=False
        ) as client:
            async with streamable_http_client(self.url, http_client=client) as (
                r,
                w,
                _,
            ):
                async with ClientSession(r, w) as api:
                    await api.initialize()
                    offset = 0
                    while offset <= 10000:
                        rows = await self.rows(
                            api,
                            "chats-list",
                            session=session,
                            merge=False,
                            sortBy="id",
                            sortOrder="asc",
                            offset=offset,
                            limit=self.page_size,
                        )
                        if not rows:
                            break
                        offset += len(rows)
                        if offset > 10000:
                            raise ValueError("chat limit exceeded")
                        for row in rows:
                            cid, title = chat_id(row["id"]), row.get("name")
                            if (
                                not isinstance(cid, str)
                                or not cid
                                or cid in chats
                                or (title is not None and not isinstance(title, str))
                            ):
                                raise ValueError("invalid chat")
                            chats[cid] = title or ""
                    labels = await self.rows(api, "labels-get-all", session=session)
                    for label in labels:
                        lid, name = label["id"], label["name"]
                        if (
                            not isinstance(lid, str)
                            or not lid
                            or not isinstance(name, str)
                        ):
                            raise ValueError("invalid label")
                        members = await self.rows(
                            api,
                            "labels-get-chats-by-label",
                            session=session,
                            labelId=lid,
                        )
                        for member in members:
                            cid = chat_id(
                                member["id"] if isinstance(member, dict) else member
                            )
                            if cid in chats:
                                tags.append((session, cid, lid, name))
        return chats, tags, [(session, l["id"], l["name"]) for l in labels]

    def metadata_changed(self, session):
        self.metadata_revision[session] = self.metadata_revision.get(session, 0) + 1
        self.invalid.add(session)
        self.updated.pop(session, None)
        self.unknown_retry_at.pop(session, None)
        self.wakeup.set()

    async def refresh(self, session, *, unknown=False):
        task = self.inflight.get(session)
        if task is None:
            now = time.monotonic()
            if now < self.retry_at.get(session, 0):
                return False
            if unknown and (
                now < self.unknown_retry_at.get(session, 0)
                or now - self.updated.get(session, float("-inf")) < self.unknown_grace
            ):
                return False
            task = asyncio.create_task(
                self.replace(session, self.metadata_revision.get(session, 0))
            )
            self.inflight[session] = task
        return await asyncio.shield(task)

    async def replace(self, session, revision):
        try:
            async with asyncio.timeout(30):
                chats, tags, labels = await self.snapshot(session)
            if revision != self.metadata_revision.get(session, 0):
                return False
            with self.db:
                self.db.execute(
                    "DELETE FROM inventory_chats WHERE session=?", (session,)
                )
                self.db.execute(
                    "DELETE FROM inventory_labels WHERE session=?", (session,)
                )
                self.db.executemany(
                    "INSERT INTO inventory_labels VALUES(?,?,?)", labels
                )
                self.db.execute("DELETE FROM tags WHERE session=?", (session,))
                self.db.executemany(
                    "INSERT INTO inventory_chats VALUES(?,?,?)",
                    [(session, c, t) for c, t in chats.items()],
                )
                self.db.executemany("INSERT OR IGNORE INTO tags VALUES(?,?,?,?)", tags)
                self.db.execute(
                    "INSERT OR REPLACE INTO fresh_sessions VALUES(?,?)",
                    (session, time.time() + 2 * self.interval + 1),
                )
            self.invalid.discard(session)
            self.updated[session] = time.monotonic()
            self.failures.pop(session, None)
            self.retry_at.pop(session, None)
            return True
        except Exception:
            logging.getLogger(__name__).exception("WAHA inventory refresh failed")
            self.invalid.add(session)
            try:
                with self.db:
                    self.db.execute(
                        "DELETE FROM fresh_sessions WHERE session=?", (session,)
                    )
            except sqlite3.Error:
                logging.getLogger(__name__).exception(
                    "Could not persist inventory invalidation"
                )
            self.updated.pop(session, None)
            failures = min(self.failures.get(session, 0) + 1, 6)
            self.failures[session] = failures
            self.retry_at[session] = time.monotonic() + 2**failures
            return False
        finally:
            self.inflight.pop(session, None)

    async def close(self):
        tasks = list(self.inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self):
        while True:
            self.wakeup.clear()
            try:
                results = await asyncio.gather(
                    *(
                        self.refresh(s)
                        for s in self.sessions
                        if time.monotonic() - self.updated.get(s, float("-inf"))
                        >= self.interval
                    ),
                    return_exceptions=True,
                )
                for result in results:
                    if isinstance(result, Exception):
                        logging.getLogger(__name__).error(
                            "Inventory task failed", exc_info=result
                        )
            except Exception:
                logging.getLogger(__name__).exception("Inventory reconciliation failed")
            try:
                await asyncio.wait_for(self.wakeup.wait(), min(2, self.interval))
            except TimeoutError:
                pass
