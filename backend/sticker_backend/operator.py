import argparse
import json
import re
import secrets
import sqlite3
import sys

from .app import digest
from .images import make_tray
from .store import connect, database_path, initialize

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def slug(value):
    if not 1 <= len(value) <= 64 or not SLUG.fullmatch(value):
        raise argparse.ArgumentTypeError("Use a lowercase slug with up to 64 letters, digits, and hyphens.")
    return value


def label(value):
    clean = value.strip()
    if not 1 <= len(clean) <= 128 or not clean.isprintable():
        raise argparse.ArgumentTypeError("Use 1–128 printable characters.")
    return clean


def output(rows):
    print(json.dumps([dict(row) for row in rows], indent=2))


def issue_invite(path, args):
    token = secrets.token_urlsafe(32)
    with connect(path, write=True) as db:
        creator = db.execute("SELECT * FROM creators WHERE id = ?", (args.creator,)).fetchone()
        if creator is None:
            if not args.publisher:
                raise ValueError("Supply --publisher when creating a creator.")
            if db.execute("SELECT 1 FROM creators WHERE publisher = ?", (args.publisher,)).fetchone():
                raise ValueError("Publisher name is already assigned to another creator.")
            db.execute(
                "INSERT INTO creators (id, publisher) VALUES (?, ?)", (args.creator, args.publisher)
            )
        elif args.creator in ("centerpoint", "matrix") or creator["banned"]:
            raise ValueError("This creator cannot receive invites.")
        elif db.execute("SELECT 1 FROM submitter_accounts WHERE creator_id = ?", (args.creator,)).fetchone():
            raise ValueError("This creator submits by signing in and cannot receive invites.")
        elif args.publisher and creator["publisher"] != args.publisher:
            raise ValueError("Publisher is already set for this creator.")
        db.execute("INSERT INTO invites (digest, creator_id) VALUES (?, ?)", (digest(token), args.creator))
    print(token)


def revoke_invites(path, args):
    with connect(path, write=True) as db:
        count = db.execute("DELETE FROM invites WHERE creator_id = ?", (args.creator,)).rowcount
    print(f"Revoked {count} invite(s).")


def review_list(path, args):
    with connect(path) as db:
        output(db.execute(
            """SELECT id, creator_id,
                   CASE WHEN creator_id IN (SELECT creator_id FROM submitter_accounts)
                        THEN 'account' ELSE source END AS source,
                   status, animated, created_at FROM submissions
               WHERE status = ? ORDER BY created_at, id LIMIT ? OFFSET ?""",
            (args.status, args.limit, args.offset),
        ))


def export_image(path, args):
    with connect(path) as db:
        row = db.execute("SELECT image FROM submissions WHERE id = ?", (args.id,)).fetchone()
    if row is None:
        raise ValueError("Submission does not exist.")
    if sys.stdout.isatty():
        raise ValueError("Redirect stdout to a private .webp file.")
    sys.stdout.buffer.write(row["image"])


def decide(path, args):
    with connect(path, write=True) as db:
        row = db.execute(
            """SELECT s.status, s.source, c.banned FROM submissions s
               JOIN creators c ON c.id = s.creator_id WHERE s.id = ?""",
            (args.id,),
        ).fetchone()
        if row is None or row["status"] != "pending":
            raise ValueError("Choose a pending submission.")
        if args.command == "approve":
            if row["banned"]:
                raise ValueError("Creator is banned.")
            if row["source"] == "matrix" and not args.rights_confirmed:
                raise ValueError("Confirm permission for the Matrix image with --rights-confirmed.")
        status = "approved" if args.command == "approve" else "rejected"
        db.execute("UPDATE submissions SET status = ? WHERE id = ?", (status, args.id))


def sticker(value):
    submission_id, separator, tags = value.partition("=")
    slug(submission_id)
    emojis = tags.split(",")
    if not separator or not 1 <= len(emojis) <= 3 or any(
        not 1 <= len(emoji) <= 32 or not emoji.isprintable() or any(char.isspace() for char in emoji)
        for emoji in emojis
    ):
        raise argparse.ArgumentTypeError("Use SUBMISSION_ID=EMOJI[,EMOJI...] with 1–3 emoji tags.")
    return submission_id, emojis


def publish(path, args):
    sticker_ids = [submission_id for submission_id, _ in args.stickers]
    if not 3 <= len(sticker_ids) <= 30 or len(set(sticker_ids)) != len(sticker_ids):
        raise ValueError("Choose 3–30 distinct approved stickers.")
    with connect(path, write=True) as db:
        pack = db.execute("SELECT creator_id, withdrawn FROM packs WHERE id = ?", (args.id,)).fetchone()
        if pack is not None and (pack["creator_id"] != args.creator or pack["withdrawn"]):
            raise ValueError("This pack ID belongs to another creator or was taken down.")

        placeholders = ", ".join("?" for _ in sticker_ids)
        rows = db.execute(
            f"""SELECT s.id, s.image, s.animated FROM submissions s JOIN creators c ON c.id = s.creator_id
                WHERE s.creator_id = ? AND c.banned = 0 AND s.status = 'approved'
                AND s.id IN ({placeholders})""",
            (args.creator, *sticker_ids),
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
            (args.id, args.creator, args.name, tray),
        )
        db.execute("DELETE FROM pack_stickers WHERE pack_id = ?", (args.id,))
        db.executemany(
            "INSERT INTO pack_stickers (pack_id, submission_id, position, emojis) VALUES (?, ?, ?, ?)",
            [(args.id, sid, index, json.dumps(emojis)) for index, (sid, emojis) in enumerate(args.stickers)],
        )


def reports(path, args):
    with connect(path) as db:
        output(db.execute(
            "SELECT id, pack_id, reason, created_at FROM reports ORDER BY id DESC LIMIT ? OFFSET ?",
            (args.limit, args.offset),
        ))


def ban(path, args):
    with connect(path, write=True) as db:
        if not db.execute("UPDATE creators SET banned = 1 WHERE id = ?", (args.creator,)).rowcount:
            raise ValueError("Creator does not exist.")
        db.execute("DELETE FROM invites WHERE creator_id = ?", (args.creator,))


def takedown(path, args):
    with connect(path, write=True) as db:
        if not db.execute("UPDATE packs SET withdrawn = 1 WHERE id = ?", (args.id,)).rowcount:
            raise ValueError("Pack does not exist.")


def pagination(command):
    command.add_argument("--limit", type=int, choices=range(1, 1001), metavar="1–1000", default=100)
    command.add_argument("--offset", type=int, default=0)


def parser():
    root = argparse.ArgumentParser(description="Manage the Centerpoint sticker catalog.")
    commands = root.add_subparsers(dest="command", required=True)

    invite = commands.add_parser("issue-invite", help="Create a creator or issue another invite.")
    invite.add_argument("creator", type=slug)
    invite.add_argument("--publisher", type=label)
    invite.set_defaults(run=issue_invite)

    for name, handler in (("revoke-invites", revoke_invites), ("ban-creator", ban)):
        command = commands.add_parser(name)
        command.add_argument("creator", type=slug)
        command.set_defaults(run=handler)

    review = commands.add_parser("review-list")
    review.add_argument("--status", choices=("pending", "approved", "rejected"), default="pending")
    pagination(review)
    review.set_defaults(run=review_list)

    for name, handler in (("review-image", export_image), ("approve", decide), ("reject", decide), ("takedown", takedown)):
        command = commands.add_parser(name)
        command.add_argument("id", type=slug)
        if name == "approve":
            command.add_argument("--rights-confirmed", action="store_true")
        command.set_defaults(run=handler)

    publication = commands.add_parser("publish")
    publication.add_argument("id", type=slug)
    publication.add_argument("--creator", type=slug, required=True)
    publication.add_argument("--name", type=label, required=True)
    publication.add_argument("stickers", type=sticker, nargs="+", metavar="SUBMISSION_ID=EMOJI")
    publication.set_defaults(run=publish)

    report_list = commands.add_parser("reports")
    pagination(report_list)
    report_list.set_defaults(run=reports)
    return root


def main():
    root = parser()
    args = root.parse_args()
    if getattr(args, "offset", 0) < 0:
        root.error("--offset must be nonnegative.")
    path = database_path()
    try:
        initialize(path)
        args.run(path, args)
    except (ValueError, OSError, sqlite3.Error) as error:
        root.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
