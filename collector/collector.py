"""Collect Matrix sticker candidates with a private, durable work queue."""

import argparse
import asyncio
import fcntl
import hashlib
import json
import logging
import os
import re
import signal
import sqlite3
import time
from binascii import Error as Base64Error
from contextlib import closing
from dataclasses import dataclass, field
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, FormData
from nio import (
    Api,
    AsyncClient,
    AsyncClientConfig,
    EncryptionError,
    ErrorResponse,
    MegolmEvent,
    RoomMessagesResponse,
    SyncResponse,
    WhoamiResponse,
)
from nio.client.async_client import client_session
from nio.crypto import decrypt_attachment

LOG = logging.getLogger("collector")
STICKER_TYPES = ["m.sticker", "m.room.encrypted"]
MAX_BYTES = 8 * 1024 * 1024
PAGE_SIZE = 50
BATCH_SIZE = 10
MEDIA_URI = re.compile(r"mxc://([A-Za-z0-9.\-:\[\]]+)/([A-Za-z0-9_\-]+)")
B64 = re.compile(r"[A-Za-z0-9+/_-]+")


class Fatal(Exception):
    """An operator must correct the configuration before retrying."""


class Retry(Exception):
    def __init__(self, reason, delay=0):
        super().__init__(reason)
        self.delay = delay


class Rejected(Exception):
    """The attachment cannot be accepted."""


def origin(value, name, allow_private_http=False):
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise Fatal(f"{name} must be a valid origin") from None
    private_http = (
        allow_private_http
        and url.hostname
        and (
            url.hostname.endswith(".svc.cluster.local")
            or url.hostname in {"localhost", "127.0.0.1", "::1"}
        )
    )
    if (
        (url.scheme != "https" and not (url.scheme == "http" and private_http))
        or not url.hostname
        or url.username is not None
        or port == 0
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
        or any(char.isspace() for char in value)
    ):
        raise Fatal(f"{name} must be an approved origin without a path or credentials")
    return f"{url.scheme}://{url.netloc}"


@dataclass(frozen=True)
class Settings:
    homeserver: str
    user: str
    device: str
    matrix_token: str = field(repr=False)
    rooms: frozenset[str] = field(repr=False)
    api: str
    bearer: str = field(repr=False)
    directory: Path
    backfill: bool

    @classmethod
    def load(cls, env):
        def required(name):
            value = env.get(name, "").strip()
            if not value:
                raise Fatal(f"{name} is required")
            return value

        rooms = frozenset(
            value.strip() for value in required("MATRIX_ROOM_IDS").split(",")
        )
        if not all(re.fullmatch(r"![^\s,]+", room) for room in rooms):
            raise Fatal("MATRIX_ROOM_IDS must contain comma-separated Matrix room IDs")
        user = required("MATRIX_USER_ID")
        if not re.fullmatch(r"@[^\s:]+:[^\s]+", user):
            raise Fatal("MATRIX_USER_ID must be a fully qualified Matrix user ID")
        tokens = [
            required(name) for name in ("MATRIX_ACCESS_TOKEN", "COLLECTOR_BEARER_TOKEN")
        ]
        if tokens[0] == tokens[1] or any(
            not re.fullmatch(r"[\x21-\x7e]+", token) for token in tokens
        ):
            raise Fatal(
                "Matrix and candidate credentials must be distinct bearer tokens"
            )
        backfill = env.get("COLLECTOR_BACKFILL", "false")
        if backfill not in {"true", "false"}:
            raise Fatal("COLLECTOR_BACKFILL must be true or false")
        return cls(
            origin(required("MATRIX_HOMESERVER"), "MATRIX_HOMESERVER"),
            user,
            required("MATRIX_DEVICE_ID"),
            tokens[0],
            rooms,
            origin(
                env.get("COLLECTOR_API_URL", "https://stickers.vidur.xyz"),
                "COLLECTOR_API_URL",
                allow_private_http=True,
            ),
            tokens[1],
            Path(env.get("COLLECTOR_STATE_DIR", "/state")),
            backfill == "true",
        )

    @property
    def sync_filter(self):
        return {
            "presence": {"types": []},
            "account_data": {"types": []},
            "room": {
                "rooms": sorted(self.rooms),
                "include_leave": True,
                "state": {"types": ["m.room.encryption", "m.room.member"]},
                "timeline": {
                    "types": STICKER_TYPES + ["m.room.member"],
                    "limit": PAGE_SIZE,
                },
                "account_data": {"types": []},
                "ephemeral": {"types": []},
            },
        }


def opaque_id(event_id):
    return hashlib.sha256(
        b"centerpoint-matrix-event-v1\0" + event_id.encode()
    ).hexdigest()


def attachment(source):
    """Retain the main sticker media reference and required decryption fields."""
    if source.get("type") != "m.sticker" or "redacted_because" in source.get(
        "unsigned", {}
    ):
        return None
    content = source.get("content")
    if not isinstance(content, dict):
        return None
    if "file" in content:
        file = content["file"]
        if not isinstance(file, dict) or file.get("v") != "v2":
            return None
        key, hashes = file.get("key"), file.get("hashes")
        if not isinstance(key, dict) or not isinstance(hashes, dict):
            return None
        if any(
            key.get(name) != value
            for name, value in (
                ("kty", "oct"),
                ("alg", "A256CTR"),
                ("ext", True),
            )
        ):
            return None
        fields = {
            "key": key.get("k"),
            "digest": hashes.get("sha256"),
            "iv": file.get("iv"),
        }
        for name, length in (("key", 43), ("digest", 43), ("iv", 22)):
            value = fields[name]
            if (
                not isinstance(value, str)
                or len(value) != length
                or not B64.fullmatch(value)
            ):
                return None
        url = file.get("url")
    else:
        fields = {}
        url = content.get("url")
    if not isinstance(url, str) or not MEDIA_URI.fullmatch(url):
        return None
    return {"url": url, **fields}


class State:
    def __init__(self, db, settings):
        self.db = db
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY, room TEXT NOT NULL, cursor TEXT NOT NULL, boundary TEXT
            );
            CREATE TABLE IF NOT EXISTS joined (room TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, room TEXT, kind TEXT NOT NULL, payload TEXT,
                attempts INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS events_due ON events(due) WHERE payload IS NOT NULL;
        """)
        scope = json.dumps(
            [
                settings.homeserver,
                settings.user,
                settings.device,
                sorted(settings.rooms),
                settings.backfill,
                settings.api,
            ]
        )
        with db:
            db.execute("INSERT OR IGNORE INTO settings VALUES ('scope', ?)", (scope,))
        if self.read("scope") != scope:
            raise Fatal(
                "state belongs to different Matrix, room, backfill or endpoint settings"
            )

    def read(self, name):
        row = self.db.execute(
            "SELECT value FROM settings WHERE name = ?", (name,)
        ).fetchone()
        return row["value"] if row else None

    def stage(self, room, event):
        event_id = getattr(event, "event_id", None)
        if not event_id or not getattr(event, "source", None):
            return
        if event.source.get("room_id", room) != room:
            return
        if isinstance(event, MegolmEvent):
            source = event.source
            envelope = {
                name: source[name]
                for name in ("type", "event_id", "sender", "origin_server_ts")
            }
            envelope["content"] = {
                name: source["content"][name]
                for name in (
                    "algorithm",
                    "ciphertext",
                    "device_id",
                    "sender_key",
                    "session_id",
                )
            }
            kind, payload = "megolm", envelope
        else:
            kind, payload = "media", attachment(event.source)
        if payload:
            self.db.execute(
                """
                INSERT INTO events (id, room, kind, payload) VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET kind = excluded.kind, payload = excluded.payload,
                    attempts = 0, due = 0
                WHERE events.kind = 'megolm' AND excluded.kind = 'media'
            """,
                (opaque_id(event_id), room, kind, json.dumps(payload)),
            )

    def checkpoint(self, response, settings):
        previous = self.read("sync")
        with self.db:
            for room in response.rooms.leave.keys() & settings.rooms:
                self.db.execute("DELETE FROM joined WHERE room = ?", (room,))
                self.db.execute("DELETE FROM history WHERE room = ?", (room,))
                self.db.execute(
                    "DELETE FROM events WHERE room = ? AND payload IS NOT NULL", (room,)
                )
            for room in response.rooms.join.keys() & settings.rooms:
                timeline = response.rooms.join[room].timeline
                self.db.execute("INSERT OR IGNORE INTO joined VALUES (?)", (room,))
                if previous or settings.backfill:
                    for event in timeline.events:
                        self.stage(room, event)
                needs_history = (previous is None and settings.backfill) or (
                    previous is not None and timeline.limited
                )
                if needs_history and timeline.prev_batch:
                    self.db.execute(
                        "INSERT INTO history (room, cursor, boundary) VALUES (?, ?, ?)",
                        (room, timeline.prev_batch, previous),
                    )
            self.db.execute(
                "INSERT OR REPLACE INTO settings VALUES ('sync', ?)",
                (response.next_batch,),
            )

    def history_page(self, job, response):
        if (
            response.end
            and response.end == job["cursor"]
            and response.end != job["boundary"]
        ):
            raise Retry("Matrix history cursor did not advance")
        with self.db:
            for event in response.chunk:
                self.stage(job["room"], event)
            if response.end and response.end != job["boundary"]:
                self.db.execute(
                    "UPDATE history SET cursor = ? WHERE id = ?",
                    (
                        response.end,
                        job["id"],
                    ),
                )
            else:
                self.db.execute("DELETE FROM history WHERE id = ?", (job["id"],))

    def jobs(self):
        return self.db.execute(
            """
            SELECT events.* FROM events JOIN joined USING (room)
            WHERE payload IS NOT NULL AND due <= ? ORDER BY due, events.rowid LIMIT ?
        """,
            (int(time.time()), BATCH_SIZE),
        ).fetchall()

    def finish(self, job):
        with self.db:
            self.db.execute(
                "UPDATE events SET payload = NULL, room = NULL, kind = 'done' WHERE id = ?",
                (job["id"],),
            )

    def defer(self, job, minimum=0):
        attempts = job["attempts"] + 1
        delay = max(minimum, min(3600, 5 * 2 ** min(attempts - 1, 10)))
        with self.db:
            self.db.execute(
                "UPDATE events SET attempts = ?, due = ? WHERE id = ?",
                (
                    attempts,
                    int(time.time()) + delay,
                    job["id"],
                ),
            )

    def decrypted(self, job, media):
        with self.db:
            self.db.execute(
                "UPDATE events SET kind = 'media', payload = ?, attempts = 0, due = 0 WHERE id = ?",
                (json.dumps(media), job["id"]),
            )


class MatrixClient(AsyncClient):
    @client_session
    async def send(
        self, method, path, data=None, headers=None, trace_context=None, timeout=None
    ):
        # Keep the SDK's authenticated HTTP requests on the configured homeserver.
        return await self.client_session.request(
            method,
            self.homeserver + path,
            data=data,
            headers=headers,
            trace_request_ctx=trace_context,
            allow_redirects=False,
            timeout=ClientTimeout(total=timeout or self.config.request_timeout),
        )


def check_matrix(response, operation, expected=None):
    if isinstance(response, ErrorResponse) or (
        expected and not isinstance(response, expected)
    ):
        transport = getattr(response, "transport_response", None)
        code = getattr(transport, "status", None)
        errcode = getattr(response, "status_code", None)
        if code == 401 or errcode in {"M_UNKNOWN_TOKEN", "M_MISSING_TOKEN"}:
            raise Fatal("Matrix access token rejected")
        if operation in {"identity", "encryption key upload"} and code in {400, 403}:
            raise Fatal(f"Matrix {operation} rejected")
        raise Retry(f"Matrix {operation} failed", retry_after(transport))


def retry_after(response):
    value = response.headers.get("Retry-After", "") if response is not None else ""
    return (
        min(int(value), 3600)
        if value.isascii() and value.isdigit() and len(value) <= 9
        else 0
    )


def media_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    raise Rejected("unsupported sticker format")


class Collector:
    def __init__(self, settings, state, matrix, http):
        self.settings, self.state, self.matrix, self.http = (
            settings,
            state,
            matrix,
            http,
        )
        self.history_due = 0
        self.history_after = 0

    async def download(self, media):
        server, media_id = MEDIA_URI.fullmatch(media["url"]).groups()
        method, path = Api.download(server, media_id)
        async with self.http.request(
            method,
            self.settings.homeserver + path.partition("?")[0],
            headers={"Authorization": f"Bearer {self.settings.matrix_token}"},
            allow_redirects=False,
        ) as response:
            if response.status in {404, 410, 413}:
                raise Rejected("Matrix media missing or oversized")
            if response.status == 401:
                raise Fatal("Matrix media access token rejected")
            if response.status != 200:
                raise Retry("Matrix media unavailable", retry_after(response))
            data = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    raise Rejected("Matrix media oversized")
        if "key" in media:
            try:
                return decrypt_attachment(
                    bytes(data), media["key"], media["digest"], media["iv"]
                )
            except (EncryptionError, Base64Error, ValueError):
                raise Rejected("invalid encrypted attachment") from None
        return bytes(data)

    async def upload(self, event_id, data):
        extension, mime = media_type(data)
        form = FormData()
        form.add_field("event_id", event_id)
        form.add_field("file", data, filename=f"sticker.{extension}", content_type=mime)
        async with self.http.post(
            self.settings.api + "/v1/internal/candidates",
            data=form,
            headers={"Authorization": f"Bearer {self.settings.bearer}"},
            allow_redirects=False,
        ) as response:
            if 200 <= response.status < 300:
                return
            if response.status in {413, 415, 422}:
                raise Rejected(f"candidate rejected (HTTP {response.status})")
            if (
                response.status in {400, 401, 403, 404, 405}
                or 300 <= response.status < 400
            ):
                raise Fatal(
                    f"candidate endpoint rejected request (HTTP {response.status})"
                )
            raise Retry(
                f"candidate endpoint unavailable (HTTP {response.status})",
                retry_after(response),
            )

    async def process_jobs(self):
        for job in self.state.jobs():
            media = json.loads(job["payload"])
            try:
                if job["kind"] == "megolm":
                    event = MegolmEvent.from_dict(media)
                    event.room_id = job["room"]
                    try:
                        event = self.matrix.decrypt_event(event)
                    except EncryptionError:
                        self.state.defer(job, minimum=30)
                        if job["attempts"] == 0:
                            LOG.info(
                                "An encrypted event is waiting for a usable room key"
                            )
                        continue
                    media = (
                        attachment(event.source)
                        if event.source.get("room_id", job["room"]) == job["room"]
                        else None
                    )
                    if not media:
                        self.state.finish(job)
                        continue
                    self.state.decrypted(job, media)
                await self.upload(job["id"], await self.download(media))
            except Rejected as error:
                LOG.info("%s", error)
                self.state.finish(job)
            except (Retry, ClientError, TimeoutError) as error:
                LOG.warning(
                    "%s",
                    error if isinstance(error, Retry) else "candidate transport failed",
                )
                self.state.defer(job, error.delay if isinstance(error, Retry) else 0)
            else:
                self.state.finish(job)
                LOG.info("Candidate accepted")

    async def backfill_page(self):
        if time.monotonic() < self.history_due:
            return
        job = self.state.db.execute(
            """
            SELECT history.* FROM history JOIN joined USING (room)
            ORDER BY id <= ?, id LIMIT 1
        """,
            (self.history_after,),
        ).fetchone()
        if not job:
            return
        self.history_after = job["id"]
        try:
            response = await self.matrix.room_messages(
                job["room"],
                start=job["cursor"],
                end=job["boundary"],
                limit=PAGE_SIZE,
                message_filter={"types": STICKER_TYPES},
            )
            check_matrix(response, "history", RoomMessagesResponse)
            self.state.history_page(job, response)
        except (Retry, ClientError, TimeoutError) as error:
            LOG.warning("Matrix history page will be retried")
            self.history_due = time.monotonic() + max(30, getattr(error, "delay", 0))

    async def run(self):
        identity_checked = False
        first = True
        failures = 0
        while True:
            try:
                if not identity_checked:
                    identity = await self.matrix.whoami()
                    check_matrix(identity, "identity", WhoamiResponse)
                    if (identity.user_id, identity.device_id) != (
                        self.settings.user,
                        self.settings.device,
                    ):
                        raise Fatal(
                            "Matrix access token does not match the configured user and device"
                        )
                    identity_checked = True
                previous = self.state.read("sync")
                response = await self.matrix.sync(
                    since=previous,
                    full_state=first,
                    timeout=0 if first else 2000,
                    sync_filter=self.settings.sync_filter,
                    set_presence="offline",
                )
                check_matrix(response, "sync", SyncResponse)
                self.state.checkpoint(response, self.settings)
                first = False
                if self.matrix.should_upload_keys:
                    check_matrix(
                        await self.matrix.keys_upload(), "encryption key upload"
                    )
                if self.matrix.should_query_keys:
                    check_matrix(await self.matrix.keys_query(), "encryption key query")
                if self.matrix.should_claim_keys:
                    users = self.matrix.get_users_for_key_claiming()
                    check_matrix(
                        await self.matrix.keys_claim(users), "encryption key claim"
                    )
                for result in await self.matrix.send_to_device_messages():
                    check_matrix(result, "device messaging")
            except (Retry, ClientError, TimeoutError) as error:
                failures += 1
                LOG.warning(
                    "%s",
                    error if isinstance(error, Retry) else "Matrix transport failed",
                )
                await asyncio.sleep(
                    max(min(2 ** min(failures, 6), 60), getattr(error, "delay", 0))
                )
                continue
            failures = 0
            await self.process_jobs()
            await self.backfill_page()
            # Servers may return immediately when there are new events.
            await asyncio.sleep(0.2)


async def main(args):
    settings = Settings.load(os.environ)
    settings.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (settings.directory / "collector.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Fatal("collector state is already in use") from None
        with closing(sqlite3.connect(settings.directory / "collector.sqlite3")) as db:
            # Remove completed payloads from SQLite free pages as well as live rows.
            db.execute("PRAGMA secure_delete = ON")
            state = State(db, settings)
            crypto_dir = settings.directory / "matrix"
            crypto_dir.mkdir(mode=0o700, exist_ok=True)
            matrix = MatrixClient(
                settings.homeserver,
                store_path=str(crypto_dir),
                config=AsyncClientConfig(
                    encryption_enabled=True,
                    store_sync_tokens=False,
                    max_limit_exceeded=0,
                    max_timeouts=0,
                    request_timeout=30,
                ),
            )
            matrix.restore_login(settings.user, settings.device, settings.matrix_token)
            try:
                if args.import_keys:
                    await matrix.import_keys(
                        args.import_keys, getpass("Key export passphrase: ")
                    )
                    LOG.info("Room key export imported")
                    return
                async with ClientSession(timeout=ClientTimeout(total=30)) as http:
                    task = asyncio.current_task()
                    asyncio.get_running_loop().add_signal_handler(
                        signal.SIGTERM, task.cancel
                    )
                    try:
                        await Collector(settings, state, matrix, http).run()
                    except asyncio.CancelledError:
                        pass
            finally:
                await matrix.close()


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--import-keys",
        metavar="FILE",
        help="import an encrypted Matrix key export and exit",
    )
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # SDK diagnostics may include room IDs, event payloads or URLs.
    logging.getLogger("nio").disabled = True
    for name in logging.Logger.manager.loggerDict:
        if name.startswith("nio."):
            logging.getLogger(name).disabled = True
    try:
        asyncio.run(main(args))
    except Fatal as error:
        LOG.error("%s", error)
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        pass
    except Exception as error:
        LOG.error("Collector stopped (%s)", type(error).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    cli()
