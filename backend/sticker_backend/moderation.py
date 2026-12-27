"""Moderation rules shared by the operator CLI and the admin panel."""

import argparse
import json
import re

from .images import make_tray
from .store import connect

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class InvalidInput(argparse.ArgumentTypeError, ValueError):
    """Invalid operator input. argparse shows the message of an ArgumentTypeError."""


def slug(value):
    if not 1 <= len(value) <= 64 or not SLUG.fullmatch(value):
        raise InvalidInput("Use a lowercase slug with up to 64 letters, digits, and hyphens.")
    return value


def label(value):
    clean = value.strip()
    if not 1 <= len(clean) <= 128 or not clean.isprintable():
        raise InvalidInput("Use 1–128 printable characters.")
    return clean


def valid_emojis(emojis):
    return 1 <= len(emojis) <= 3 and all(
        1 <= len(emoji) <= 32 and emoji.isprintable() and not any(char.isspace() for char in emoji)
        for emoji in emojis
    )


def decide(path, submission_id, *, approve, rights_confirmed=False):
    with connect(path, write=True) as db:
        row = db.execute(
            """SELECT s.status, s.source, c.banned FROM submissions s
               JOIN creators c ON c.id = s.creator_id WHERE s.id = ?""",
            (submission_id,),
        ).fetchone()
        if row is None or row["status"] != "pending":
            raise ValueError("Choose a pending submission.")
        if approve:
            if row["banned"]:
                raise ValueError("Creator is banned.")
            if row["source"] == "matrix" and not rights_confirmed:
                raise ValueError("Confirm permission to redistribute the Matrix image before approving it.")
        db.execute(
            "UPDATE submissions SET status = ? WHERE id = ?",
            ("approved" if approve else "rejected", submission_id),
        )


def publish(path, pack_id, *, creator, name, stickers, expected_version=None):
    """Create or update a pack from (submission ID, emojis) pairs in display order.

    Pass expected_version to reject stale edits. Use 0 for a pack that must be new.
    """
    sticker_ids = [submission_id for submission_id, _ in stickers]
    if not 3 <= len(sticker_ids) <= 30 or len(set(sticker_ids)) != len(sticker_ids):
        raise ValueError("Choose 3–30 distinct approved stickers.")
    with connect(path, write=True) as db:
        pack = db.execute(
            "SELECT creator_id, version, withdrawn FROM packs WHERE id = ?", (pack_id,)
        ).fetchone()
        if pack is not None and (pack["creator_id"] != creator or pack["withdrawn"]):
            raise ValueError("This pack ID belongs to another creator or was taken down.")
        if expected_version is not None and expected_version != (pack["version"] if pack else 0):
            raise ValueError(
                "This pack changed after you opened it. Reload it and try again."
                if expected_version else "This pack ID is already in use."
            )

        placeholders = ", ".join("?" for _ in sticker_ids)
        rows = db.execute(
            f"""SELECT s.id, s.image, s.animated FROM submissions s JOIN creators c ON c.id = s.creator_id
                WHERE s.creator_id = ? AND c.banned = 0 AND s.status = 'approved'
                AND s.id IN ({placeholders})""",
            (creator, *sticker_ids),
        ).fetchall()
        if len(rows) != len(sticker_ids):
            raise ValueError("All stickers must be approved and belong to the same unbanned creator.")
        if len({row["animated"] for row in rows}) != 1:
            raise ValueError("A pack must contain either static or animated stickers.")
        image_by_id = {row["id"]: row["image"] for row in rows}
        tray = make_tray(image_by_id[sticker_ids[0]])
        db.execute(
            """INSERT INTO packs (id, creator_id, name, tray) VALUES (?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET name = excluded.name, tray = excluded.tray,
                   version = packs.version + 1""",
            (pack_id, creator, name, tray),
        )
        db.execute("DELETE FROM pack_stickers WHERE pack_id = ?", (pack_id,))
        db.executemany(
            "INSERT INTO pack_stickers (pack_id, submission_id, position, emojis) VALUES (?, ?, ?, ?)",
            [(pack_id, sid, index, json.dumps(emojis)) for index, (sid, emojis) in enumerate(stickers)],
        )


def takedown(path, pack_id):
    with connect(path, write=True) as db:
        if not db.execute("UPDATE packs SET withdrawn = 1 WHERE id = ?", (pack_id,)).rowcount:
            raise ValueError("Pack does not exist.")
