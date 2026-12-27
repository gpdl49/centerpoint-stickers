import hmac
import json
import os
from hashlib import sha256
from uuid import uuid4

from flask import Flask, abort, request, url_for
from werkzeug.exceptions import HTTPException

from . import admin
from .images import MAX_UPLOAD_BYTES, InvalidImage, normalize
from .store import MATRIX_CREATOR, PUBLIC_PACK, connect, database_path, initialize
from .accounts import InvalidToken, KeysUnavailable, add_creator, find_creator, is_jwt, load_verifier

MAX_REQUEST_BYTES = MAX_UPLOAD_BYTES + 64 * 1024


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def bearer():
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not value or any(char.isspace() for char in value):
        abort(401, "A bearer credential is required.")
    return value


def form_value(name):
    values = request.form.getlist(name)
    if len(values) != 1:
        abort(400, f"Supply one {name} field.")
    return values[0]


def multipart():
    if request.mimetype != "multipart/form-data":
        abort(415, "Use multipart/form-data.")
    uploads = request.files.getlist("file")
    if len(uploads) != 1:
        abort(400, "Supply one file field.")
    return uploads[0]


def normalize_upload(upload):
    data = upload.stream.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        abort(413, "Image exceeds 8 MiB.")
    try:
        return normalize(data)
    except InvalidImage as error:
        abort(422, str(error))


def invite_creator(db, invite_key):
    creator = db.execute(
        """SELECT c.id, c.banned FROM invites i
           JOIN creators c ON c.id = i.creator_id WHERE i.digest = ?""",
        (invite_key,),
    ).fetchone()
    if creator is None:
        abort(401, "Invite is invalid or revoked.")
    if creator["banned"]:
        abort(403, "Creator is banned.")
    return creator["id"]


def account_creator(db, account_key, *, create=False):
    creator = find_creator(db, account_key)
    if creator is None:
        return add_creator(db, account_key) if create else None
    if creator["banned"]:
        abort(403, "Creator is banned.")
    return creator["id"]


def matrix_candidate(db, event_key):
    return db.execute("SELECT id FROM submissions WHERE event_key = ?", (event_key,)).fetchone()


def create_app():
    app = Flask(__name__)
    app.config.update(
        MAX_CONTENT_LENGTH=MAX_REQUEST_BYTES,
        MAX_FORM_MEMORY_SIZE=128 * 1024,
        MAX_FORM_PARTS=8,
    )
    path = database_path()
    matrix_token = os.environ.get("MATRIX_CANDIDATE_TOKEN")
    matrix_key = digest(matrix_token) if matrix_token else None
    token_verifier, invalid_settings = load_verifier(os.environ)
    if token_verifier is None:
        app.logger.warning(
            "Account submissions are disabled. Missing or invalid: %s", ", ".join(invalid_settings)
        )
    initialize(path)
    admin.register(app, path)

    @app.errorhandler(HTTPException)
    def http_error(error):
        response = error.get_response()
        response.set_data(app.json.dumps({"error": error.description}))
        response.mimetype = "application/json"
        if error.code == 401:
            response.headers["WWW-Authenticate"] = "Bearer"
        return response

    @app.after_request
    def response_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/healthz")
    def health():
        with connect(path) as db:
            db.execute("SELECT id FROM packs LIMIT 1").fetchone()
        return {"status": "ok"}

    @app.get("/v1/packs")
    def packs():
        blocked_publishers = set(request.args.getlist("blocked_publisher"))
        with connect(path) as db:
            rows = db.execute(
                f"""SELECT p.id, p.name, p.version, c.publisher, ps.submission_id, ps.emojis, s.animated
                    FROM packs p JOIN creators c ON c.id = p.creator_id
                    JOIN pack_stickers ps ON ps.pack_id = p.id
                    JOIN submissions s ON s.id = ps.submission_id
                    WHERE {PUBLIC_PACK} ORDER BY p.id, ps.position"""
            ).fetchall()

        catalog = {}
        for row in rows:
            if row["publisher"] in blocked_publishers:
                continue
            pack_id = row["id"]
            if pack_id not in catalog:
                catalog[pack_id] = {
                    "id": pack_id,
                    "name": row["name"],
                    "publisher": row["publisher"],
                    "version": str(row["version"]),
                    "animated": bool(row["animated"]),
                    "tray_url": url_for("media", pack_id=pack_id, filename="tray.png"),
                    "stickers": [],
                }
            sticker_id = row["submission_id"]
            catalog[pack_id]["stickers"].append({
                "id": sticker_id,
                "url": url_for("media", pack_id=pack_id, filename=f"{sticker_id}.webp"),
                "emojis": json.loads(row["emojis"]),
            })
        return {"packs": list(catalog.values())}

    @app.get("/media/<pack_id>/<filename>")
    def media(pack_id, filename):
        with connect(path) as db:
            if filename == "tray.png":
                row = db.execute(
                    f"""SELECT p.tray AS image FROM packs p
                        JOIN creators c ON c.id = p.creator_id
                        WHERE p.id = ? AND {PUBLIC_PACK}""",
                    (pack_id,),
                ).fetchone()
                mimetype = "image/png"
            elif filename.endswith(".webp"):
                row = db.execute(
                    f"""SELECT s.image FROM packs p
                        JOIN creators c ON c.id = p.creator_id
                        JOIN pack_stickers ps ON ps.pack_id = p.id
                        JOIN submissions s ON s.id = ps.submission_id
                        WHERE p.id = ? AND s.id = ? AND {PUBLIC_PACK}""",
                    (pack_id, filename.removesuffix(".webp")),
                ).fetchone()
                mimetype = "image/webp"
            else:
                abort(404)
        if row is None:
            abort(404)
        return app.response_class(row["image"], mimetype=mimetype)

    def verify_account(token):
        if token_verifier is None:
            abort(503, "Account submissions are not configured.")
        try:
            return token_verifier.account_key(token)
        except InvalidToken:
            abort(401, "Access token is invalid or expired.")
        except KeysUnavailable:
            app.logger.warning("Could not load the signing keys for account submissions")
            abort(503, "Sign-in could not be checked. Try again shortly.")

    @app.post("/v1/submissions")
    def submit():
        credential = bearer()
        invite_key = digest(credential)
        if matrix_key and hmac.compare_digest(invite_key, matrix_key):
            abort(401, "A submission invite is required.")
        account_key = verify_account(credential) if is_jwt(credential) else None
        with connect(path) as db:
            if account_key:
                account_creator(db, account_key)
            else:
                invite_creator(db, invite_key)
        upload = multipart()
        if any(form_value(field) != "true" for field in ("terms_accepted", "rights_confirmed")):
            abort(400, "Accept the terms and confirm rights.")
        sticker = normalize_upload(upload)

        submission_id = uuid4().hex
        with connect(path, write=True) as db:
            # Check again, because the creator may have been banned during normalization.
            if account_key:
                creator_id = account_creator(db, account_key, create=True)
            else:
                creator_id = invite_creator(db, invite_key)
            db.execute(
                "INSERT INTO submissions (id, creator_id, source, image, animated) VALUES (?, ?, 'invite', ?, ?)",
                (submission_id, creator_id, sticker.data, sticker.animated),
            )
        return {"id": submission_id, "status": "pending"}, 202

    @app.post("/v1/internal/candidates")
    def candidate():
        if not matrix_key:
            abort(503, "Matrix intake is disabled.")
        if not hmac.compare_digest(digest(bearer()), matrix_key):
            abort(401, "Invalid Matrix credential.")
        upload = multipart()
        event_id = form_value("event_id")
        if not 1 <= len(event_id) <= 512 or not event_id.isprintable() or any(
            char.isspace() for char in event_id
        ):
            abort(400, "Supply a valid event_id.")
        event_key = digest(event_id)
        with connect(path) as db:
            existing = matrix_candidate(db, event_key)
        if existing:
            return {"id": existing["id"], "duplicate": True}, 200

        sticker = normalize_upload(upload)
        submission_id = uuid4().hex
        with connect(path, write=True) as db:
            existing = matrix_candidate(db, event_key)
            if existing:
                return {"id": existing["id"], "duplicate": True}, 200
            creator = db.execute("SELECT banned FROM creators WHERE id = ?", (MATRIX_CREATOR,)).fetchone()
            if creator["banned"]:
                abort(403, "Creator is banned.")
            db.execute(
                """INSERT INTO submissions (id, creator_id, source, event_key, image, animated)
                   VALUES (?, ?, 'matrix', ?, ?, ?)""",
                (submission_id, MATRIX_CREATOR, event_key, sticker.data, sticker.animated),
            )
        return {"id": submission_id, "duplicate": False}, 202

    @app.post("/v1/reports")
    def report():
        if request.content_length is not None and request.content_length > 8192:
            abort(413, "Report body exceeds 8 KiB.")
        request.max_content_length = 8192
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400, "Supply a JSON object.")
        pack_id, reason = body.get("pack_id"), body.get("reason")
        if not isinstance(pack_id, str) or not 1 <= len(pack_id) <= 64:
            abort(400, "Supply a valid pack_id.")
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
            abort(400, "Supply a reason between 1 and 1000 characters.")
        try:
            pack_id.encode("utf-8")
            reason.encode("utf-8")
        except UnicodeEncodeError:
            abort(400, "Supply valid Unicode text.")
        with connect(path, write=True) as db:
            if db.execute("SELECT 1 FROM packs WHERE id = ?", (pack_id,)).fetchone() is None:
                abort(404, "Pack was not found.")
            db.execute(
                "INSERT INTO reports (pack_id, reason) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (pack_id, reason.strip()),
            )
        return {"status": "received"}, 202

    return app
