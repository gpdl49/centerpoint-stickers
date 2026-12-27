import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .images import make_tray
from .seed import CREATOR_ID, PACK_ID, SPRITES, draw_sprite

MATRIX_CREATOR = "matrix"
PUBLIC_PACK = "p.withdrawn = 0 AND c.banned = 0"
# Signed-in uploads are stored with the 'invite' source, because changing that column's CHECK means
# rebuilding the table that holds every image. Their creator has a row in submitter_accounts.
SUBMISSION_SOURCE = """CASE WHEN s.creator_id IN (SELECT creator_id FROM submitter_accounts)
    THEN 'account' ELSE s.source END"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS creators (
    id TEXT PRIMARY KEY,
    publisher TEXT NOT NULL UNIQUE,
    banned INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS invites (
    digest TEXT PRIMARY KEY,
    creator_id TEXT NOT NULL REFERENCES creators(id)
);
-- digest covers the token issuer and subject. The raw values are never stored.
CREATE TABLE IF NOT EXISTS submitter_accounts (
    digest TEXT PRIMARY KEY,
    creator_id TEXT NOT NULL UNIQUE REFERENCES creators(id)
);
CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    creator_id TEXT NOT NULL REFERENCES creators(id),
    source TEXT NOT NULL CHECK (source IN ('invite', 'matrix', 'seed')),
    event_key TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    image BLOB NOT NULL,
    animated INTEGER NOT NULL DEFAULT 0 CHECK (animated IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS packs (
    id TEXT PRIMARY KEY,
    creator_id TEXT NOT NULL REFERENCES creators(id),
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    tray BLOB NOT NULL,
    withdrawn INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pack_stickers (
    pack_id TEXT NOT NULL REFERENCES packs(id),
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    position INTEGER NOT NULL,
    emojis TEXT NOT NULL,
    PRIMARY KEY (pack_id, position),
    UNIQUE (pack_id, submission_id)
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY,
    pack_id TEXT NOT NULL REFERENCES packs(id),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (pack_id, reason)
);
"""


def database_path():
    return Path(os.environ.get("DATA_DIR", "/data")) / "stickers.sqlite3"


@contextmanager
def connect(path, *, write=False):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)

    with connect(path, write=True) as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(submissions)")}
        if "animated" not in columns:
            db.execute(
                "ALTER TABLE submissions ADD COLUMN animated INTEGER NOT NULL DEFAULT 0 CHECK (animated IN (0, 1))"
            )
        if db.execute("SELECT 1 FROM packs WHERE id = ?", (PACK_ID,)).fetchone():
            return

    sprites = [(sid, emoji, draw_sprite(color, face)) for sid, emoji, color, face in SPRITES]
    with connect(path, write=True) as db:
        if db.execute("SELECT 1 FROM packs WHERE id = ?", (PACK_ID,)).fetchone():
            return
        db.executemany(
            "INSERT INTO creators (id, publisher) VALUES (?, ?)",
            [(CREATOR_ID, "Centerpoint"), (MATRIX_CREATOR, "Matrix")],
        )
        db.executemany(
            """INSERT INTO submissions (id, creator_id, source, status, image)
               VALUES (?, ?, 'seed', 'approved', ?)""",
            [(sid, CREATOR_ID, image) for sid, _, image in sprites],
        )
        db.execute(
            "INSERT INTO packs (id, creator_id, name, tray) VALUES (?, ?, ?, ?)",
            (PACK_ID, CREATOR_ID, "Signal Sprites", make_tray(sprites[0][2])),
        )
        db.executemany(
            """INSERT INTO pack_stickers (pack_id, submission_id, position, emojis)
               VALUES (?, ?, ?, ?)""",
            [(PACK_ID, sid, index, json.dumps([emoji])) for index, (sid, emoji, _) in enumerate(sprites)],
        )
