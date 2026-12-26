import asyncio
import json
import logging
import sqlite3
import struct
import tempfile
import unittest
import zlib
from collections import deque
from pathlib import Path
from uuid import uuid4

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from nio import AsyncClientConfig, RoomMessagesResponse, SyncResponse
from nio.crypto import (
    InboundGroupSession,
    OlmAccount,
    OutboundGroupSession,
    encrypt_attachment,
)

from collector import Collector, Fatal, MatrixClient, Settings, State, opaque_id, origin


def solid_pixel():
    def chunk(kind, body):
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0\x42\x79\xfc\xff"))
        + chunk(b"IEND", b"")
    )


def settings(directory, backfill=False, api="https://api.invalid"):
    return Settings(
        "https://matrix.invalid",
        "@fixture:example.invalid",
        "fixture-device",
        "synthetic-matrix-token",
        frozenset({f"!{uuid4().hex}:example.invalid"}),
        api,
        "synthetic-candidate-token",
        Path(directory),
        backfill,
    )


def sticker(event_id, media_id="clear"):
    return {
        "type": "m.sticker",
        "event_id": "$" + event_id,
        "sender": "@fixture:example.invalid",
        "origin_server_ts": 1,
        "content": {
            "body": "synthetic label",
            "url": f"mxc://example.invalid/{media_id}",
        },
    }


def joined(events, cursor="page-one", limited=False):
    return {"timeline": {"events": events, "prev_batch": cursor, "limited": limited}}


def sync_payload(token, rooms, left=None):
    return {"next_batch": token, "rooms": {"join": rooms, "leave": left or {}}}


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "checkpoint.sqlite3"
        self.settings = settings(self.directory.name, backfill=True)
        self.room = next(iter(self.settings.rooms))
        self.db = sqlite3.connect(self.path)
        self.addCleanup(lambda: self.db.close())
        self.state = State(self.db, self.settings)

    def checkpoint(self, token, rooms, left=None):
        response = SyncResponse.from_dict(sync_payload(token, rooms, left))
        self.state.checkpoint(response, self.settings)

    def test_history_resumes_even_after_empty_filtered_page(self):
        other = f"!{uuid4().hex}:example.invalid"
        self.checkpoint(
            "sync-one",
            {
                self.room: joined([sticker("latest")]),
                other: joined([sticker("outside-allowlist")]),
            },
        )
        job = self.db.execute("SELECT * FROM history").fetchone()
        self.assertIsNone(job["boundary"])
        page = RoomMessagesResponse.from_dict(
            {
                "start": job["cursor"],
                "end": "page-two",
                "chunk": [],
            },
            self.room,
        )
        self.state.history_page(job, page)

        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.state = State(self.db, self.settings)
        self.assertEqual(self.state.read("sync"), "sync-one")
        job = self.db.execute("SELECT * FROM history").fetchone()
        self.assertEqual(job["cursor"], "page-two")
        page = RoomMessagesResponse.from_dict(
            {
                "start": job["cursor"],
                "chunk": [sticker("first"), sticker("latest")],
            },
            self.room,
        )
        self.state.history_page(job, page)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM history").fetchone()[0], 0
        )
        self.assertEqual(
            {row["id"] for row in self.state.jobs()},
            {
                opaque_id("$first"),
                opaque_id("$latest"),
            },
        )
        self.assertNotIn("synthetic label", "\n".join(self.db.iterdump()))

    def test_leaving_discards_queued_room_work(self):
        self.checkpoint("sync-one", {self.room: joined([sticker("latest")])})
        self.checkpoint("sync-two", {}, {self.room: joined([])})
        self.assertEqual(self.state.jobs(), [])
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM history").fetchone()[0], 0
        )
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0
        )

    def test_origin_policy(self):
        self.assertEqual(
            origin(
                "http://example.svc.cluster.local:8080/", "API", allow_private_http=True
            ),
            "http://example.svc.cluster.local:8080",
        )
        for invalid in (
            "http://example.invalid",
            "https://user@example.invalid",
            "https://example.invalid/v1",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(Fatal):
                origin(invalid, "API", allow_private_http=True)


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = sqlite3.connect(Path(temporary.name) / "queue.sqlite3")
        self.addCleanup(self.db.close)
        self.settings = settings(temporary.name)
        self.room = next(iter(self.settings.rooms))
        self.events = deque()
        self.pages = deque()
        self.requests = []
        self.uploads = []
        self.matrix_calls = []
        self.statuses = deque()
        self.pixel = solid_pixel()
        self.media = {"clear": self.pixel}
        self.uploaded = asyncio.Event()
        self.addCleanup(logging.disable, logging.NOTSET)
        logging.disable(logging.CRITICAL)

        matrix = web.Application()
        matrix.router.add_get("/_matrix/client/v3/account/whoami", self.whoami)
        matrix.router.add_get("/_matrix/client/v3/sync", self.sync)
        matrix.router.add_post("/_matrix/client/v3/keys/upload", self.keys)
        matrix.router.add_get("/_matrix/client/v3/rooms/{room}/messages", self.history)
        matrix.router.add_get(
            "/_matrix/client/v1/media/download/example.invalid/{media}", self.download
        )
        api = web.Application()
        api.router.add_post("/v1/internal/candidates", self.candidate)
        matrix_server, api_server = TestServer(matrix), TestServer(api)
        for server in (matrix_server, api_server):
            await server.start_server()
            self.addAsyncCleanup(server.close)
        from dataclasses import replace

        self.settings = replace(
            self.settings,
            homeserver=str(matrix_server.make_url("")).rstrip("/"),
            api=str(api_server.make_url("")).rstrip("/"),
        )
        self.state = State(self.db, self.settings)
        self.matrix = MatrixClient(
            self.settings.homeserver,
            store_path=temporary.name,
            config=AsyncClientConfig(
                max_limit_exceeded=0, max_timeouts=0, request_timeout=5
            ),
        )
        self.addAsyncCleanup(self.matrix.close)
        self.matrix.restore_login(
            self.settings.user, self.settings.device, self.settings.matrix_token
        )
        self.http = ClientSession()
        self.addAsyncCleanup(self.http.close)
        self.collector = Collector(self.settings, self.state, self.matrix, self.http)

    def matrix_auth(self, request):
        self.assertEqual(
            request.headers.get("Authorization"), f"Bearer {self.settings.matrix_token}"
        )
        self.assertNotIn("access_token", request.query)

    async def whoami(self, request):
        self.matrix_auth(request)
        return web.json_response(
            {"user_id": self.settings.user, "device_id": self.settings.device}
        )

    async def sync(self, request):
        self.matrix_auth(request)
        self.requests.append(
            (request.query.get("since"), json.loads(request.query["filter"]))
        )
        if self.events:
            return web.json_response(self.events.popleft())
        return web.json_response(sync_payload("idle", {}))

    async def keys(self, request):
        self.matrix_auth(request)
        self.assertIn("device_keys", await request.json())
        return web.json_response({"one_time_key_counts": {"signed_curve25519": 50}})

    async def history(self, request):
        self.matrix_auth(request)
        self.assertEqual(request.match_info["room"], self.room)
        self.matrix_calls.append((request.query["from"], request.query.get("to")))
        return web.json_response(self.pages.popleft())

    async def download(self, request):
        self.matrix_auth(request)
        return web.Response(body=self.media[request.match_info["media"]])

    async def candidate(self, request):
        self.assertEqual(
            request.headers.get("Authorization"), f"Bearer {self.settings.bearer}"
        )
        reader = await request.multipart()
        parts = {}
        async for part in reader:
            parts[part.name] = (part.filename, bytes(await part.read()))
        self.assertEqual(set(parts), {"file", "event_id"})
        self.uploads.append(parts)
        self.uploaded.set()
        return web.json_response(
            {}, status=self.statuses.popleft() if self.statuses else 202
        )

    async def test_live_sync_and_bounded_gap_use_private_multipart(self):
        outside = f"!{uuid4().hex}:example.invalid"
        self.events.extend(
            [
                sync_payload("baseline", {self.room: joined([sticker("old")])}),
                sync_payload(
                    "current",
                    {
                        self.room: joined(
                            [sticker("current")], cursor="gap-start", limited=True
                        ),
                        outside: joined([sticker("outside")]),
                    },
                ),
            ]
        )
        self.pages.append(
            {
                "start": "gap-start",
                "end": "baseline",
                "chunk": [sticker("gap"), sticker("current")],
            }
        )
        task = asyncio.create_task(self.collector.run())
        task.add_done_callback(lambda _: self.uploaded.set())
        try:
            async with asyncio.timeout(8):
                while len(self.uploads) < 2:
                    await self.uploaded.wait()
                    self.uploaded.clear()
                    if task.done():
                        await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.matrix_calls, [("gap-start", "baseline")])
        self.assertEqual(
            [request[0] for request in self.requests[:2]], [None, "baseline"]
        )
        self.assertEqual(self.requests[0][1]["room"]["rooms"], [self.room])
        self.assertEqual(
            self.uploads,
            [
                {
                    "event_id": (None, opaque_id("$current").encode()),
                    "file": ("sticker.png", self.pixel),
                },
                {
                    "event_id": (None, opaque_id("$gap").encode()),
                    "file": ("sticker.png", self.pixel),
                },
            ],
        )

    def seal_sticker(self, event_id, tampered=False):
        payload = sticker(event_id)
        cipher, file = encrypt_attachment(self.pixel)
        self.media[event_id] = b"corrupted" if tampered else cipher
        payload["content"] = {
            "file": {**file, "url": f"mxc://example.invalid/{event_id}"},
            "body": "synthetic label",
        }
        payload["room_id"] = self.room
        account = OlmAccount()
        outbound = OutboundGroupSession()
        inbound = InboundGroupSession(
            outbound.session_key,
            account.identity_keys["ed25519"],
            account.identity_keys["curve25519"],
            self.room,
        )
        outbound.mark_as_shared()
        envelope = {
            **payload,
            "type": "m.room.encrypted",
            "content": {
                "algorithm": "m.megolm.v1.aes-sha2",
                "session_id": outbound.id,
                "sender_key": account.identity_keys["curve25519"],
                "device_id": "synthetic-sender-device",
                "ciphertext": outbound.encrypt(json.dumps(payload)),
            },
        }
        return envelope, inbound

    def stage(self, token, events):
        self.state.checkpoint(
            SyncResponse.from_dict(sync_payload(token, {self.room: joined(events)})),
            self.settings,
        )

    async def test_real_megolm_and_attachment_decrypt_after_key_arrives(self):
        self.stage("initial", [])
        valid, valid_session = self.seal_sticker("valid")
        invalid, invalid_session = self.seal_sticker("invalid", tampered=True)
        self.stage("next", [valid, invalid])
        await self.collector.process_jobs()
        self.assertFalse(self.uploads)
        self.assertEqual(
            self.db.execute(
                "SELECT COUNT(*) FROM events WHERE kind = 'megolm'"
            ).fetchone()[0],
            2,
        )
        self.assertNotIn("synthetic label", "\n".join(self.db.iterdump()))

        for session in (valid_session, invalid_session):
            self.matrix.store.save_inbound_group_session(session)
        await self.matrix.close()
        self.matrix = MatrixClient(
            self.settings.homeserver, store_path=str(self.settings.directory)
        )
        self.addAsyncCleanup(self.matrix.close)
        self.matrix.restore_login(
            self.settings.user, self.settings.device, self.settings.matrix_token
        )
        self.collector = Collector(
            self.settings, State(self.db, self.settings), self.matrix, self.http
        )
        with self.db:
            self.db.execute("UPDATE events SET due = 0")
        await self.collector.process_jobs()
        self.assertEqual(
            self.uploads,
            [
                {
                    "event_id": (None, opaque_id("$valid").encode()),
                    "file": ("sticker.png", self.pixel),
                }
            ],
        )
        self.assertEqual(
            self.db.execute(
                "SELECT COUNT(*) FROM events WHERE payload IS NOT NULL"
            ).fetchone()[0],
            0,
        )

    async def test_upload_retry_uses_same_opaque_id(self):
        self.stage("initial", [])
        self.stage("next", [sticker("retry")])
        self.statuses.extend([429, 200])
        await self.collector.process_jobs()
        outstanding = self.db.execute(
            "SELECT * FROM events WHERE payload IS NOT NULL"
        ).fetchone()
        self.assertEqual(outstanding["attempts"], 1)
        with self.db:
            self.db.execute("UPDATE events SET due = 0")
        await self.collector.process_jobs()
        self.assertEqual(self.uploads[0], self.uploads[1])
        self.assertEqual(
            self.db.execute("SELECT kind FROM events").fetchone()[0], "done"
        )

    async def test_animated_webp_is_forwarded_byte_for_byte(self):
        # Original two-frame fixture with one solid color per frame.
        animation = bytes.fromhex(
            "524946468800000057454250565038580a00000002000000010000010000414e494d"
            "06000000000000000000414e4d462a00000000000000000001000001000064000002"
            "5650384c110000002f0140000007d0bc0a95bfff8188e87f0000414e4d462a000000"
            "000000000000010000010000640000005650384c110000002f0140000007d0bcf257"
            "a8ff8188e87f0000"
        )
        self.media["animated"] = animation
        self.stage("initial", [])
        self.stage("next", [sticker("animated", "animated")])
        await self.collector.process_jobs()
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(self.uploads[0]["file"], ("sticker.webp", animation))
