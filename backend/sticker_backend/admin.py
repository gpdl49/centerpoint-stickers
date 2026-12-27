"""Moderator web panel at /admin, signed in through OpenID Connect."""

import hmac
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from authlib.common.errors import AuthlibBaseError
from authlib.integrations.flask_client import OAuth
from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for,
)
from joserfc.errors import JoseError
from requests import RequestException
from werkzeug.exceptions import HTTPException

from . import moderation
from .store import SUBMISSION_SOURCE, connect

SETTINGS = (
    "ADMIN_PUBLIC_URL",
    "ADMIN_OIDC_ISSUER",
    "ADMIN_OIDC_CLIENT_ID",
    "ADMIN_OIDC_CLIENT_SECRET",
    "ADMIN_SESSION_SECRET",
    "ADMIN_OPERATOR_SUBJECTS",
)
SESSION_SECONDS = 2 * 60 * 60
MAX_FORM_BYTES = 64 * 1024
QUEUE_PAGE = 24
LIST_PAGE = 50
PICKER_PAGE = 60
STATUSES = ("pending", "approved", "rejected")
CONTENT_SECURITY_POLICY = "; ".join((
    "default-src 'none'", "img-src 'self'", "style-src 'self'", "script-src 'self'",
    "form-action 'self'", "base-uri 'none'", "frame-ancestors 'none'",
))
# Everything else needs a signed-in operator.
OPEN_ENDPOINTS = {"admin.static", "admin.login", "admin.callback"}
SIGN_IN_ERRORS = (AuthlibBaseError, JoseError, RequestException, RuntimeError, ValueError)


@dataclass(frozen=True)
class Settings:
    origin: str
    issuer: str
    client_id: str
    client_secret: str
    session_secret: str
    subjects: frozenset


def secure_url(value):
    """Accept HTTPS, or plain HTTP on loopback for local development."""
    try:
        url = urlsplit(value)
        url.port  # Raises ValueError when the port is invalid.
    except ValueError:
        return None
    loopback = url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost")
    if not (url.scheme == "https" or loopback) or not url.hostname:
        return None
    if url.username is not None or url.password is not None or url.query or url.fragment:
        return None
    return url


def load_settings(environ):
    """Return (settings, names of missing or invalid variables)."""
    values = {name: environ.get(name, "").strip() for name in SETTINGS}
    invalid = {name for name, value in values.items() if not value}
    public = secure_url(values["ADMIN_PUBLIC_URL"])
    if public is None or public.path not in ("", "/"):
        invalid.add("ADMIN_PUBLIC_URL")
    if secure_url(values["ADMIN_OIDC_ISSUER"]) is None:
        invalid.add("ADMIN_OIDC_ISSUER")
    if len(values["ADMIN_SESSION_SECRET"]) < 32:
        invalid.add("ADMIN_SESSION_SECRET")
    subjects = frozenset(
        subject.strip() for subject in values["ADMIN_OPERATOR_SUBJECTS"].split(",") if subject.strip()
    )
    if not subjects:
        invalid.add("ADMIN_OPERATOR_SUBJECTS")
    if invalid:
        return None, sorted(invalid)
    default_port = 443 if public.scheme == "https" else 80
    port = f":{public.port}" if public.port not in (None, default_port) else ""
    return Settings(
        origin=f"{public.scheme}://{public.hostname}{port}",
        issuer=values["ADMIN_OIDC_ISSUER"],
        client_id=values["ADMIN_OIDC_CLIENT_ID"],
        client_secret=values["ADMIN_OIDC_CLIENT_SECRET"],
        session_secret=values["ADMIN_SESSION_SECRET"],
        subjects=subjects,
    ), []


def page_number():
    page = request.args.get("page", 1, type=int)
    if not 1 <= page <= 100_000:
        abort(404)
    return page


def paged(db, query, parameters, page, size):
    rows = db.execute(f"{query} LIMIT ? OFFSET ?", (*parameters, size + 1, (page - 1) * size)).fetchall()
    return rows[:size], len(rows) > size


def audit(action, target):
    current_app.logger.info("admin action=%s target=%s operator=%s", action, target, g.operator)


def register(app, path):
    settings, invalid = load_settings(os.environ)
    admin = Blueprint("admin", __name__, url_prefix="/admin", static_folder="admin_static", static_url_path="/static")
    oauth = OAuth()

    if settings is None:
        app.logger.warning("Admin panel is disabled. Missing or invalid: %s", ", ".join(invalid))
    else:
        secure = settings.origin.startswith("https://")
        app.logger.setLevel(logging.INFO)
        app.config.update(
            SECRET_KEY=settings.session_secret,
            SESSION_COOKIE_NAME="__Secure-stickers-admin" if secure else "stickers-admin",
            SESSION_COOKIE_PATH="/admin",
            SESSION_COOKIE_SECURE=secure,
            SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_SAMESITE="Lax",
        )
        oauth.init_app(app)
        oauth.register(
            "oidc",
            client_id=settings.client_id,
            client_secret=settings.client_secret,
            issuer=settings.issuer,
            # Authlib fetches this on the first sign-in.
            server_metadata_url=settings.issuer.rstrip("/") + "/.well-known/openid-configuration",
            client_kwargs={
                "scope": "openid",
                "code_challenge_method": "S256",
                "token_endpoint_auth_method": "client_secret_basic",
                "default_timeout": 5,
            },
        )

    def signed_in_operator():
        subject = session.get("subject")
        if subject in settings.subjects and session.get("expires", 0) > time.time():
            return subject
        return None

    def check_csrf():
        origin = request.headers.get("Origin")
        expected = session.get("csrf", "")
        supplied = request.form.get("csrf_token", "")
        if (origin is not None and origin != settings.origin) or not expected or not hmac.compare_digest(
            supplied.encode("utf-8", "replace"), expected.encode()
        ):
            abort(403, "This form could not be verified. Go back, reload the page and try again.")

    @admin.before_request
    def guard():
        g.operator = None
        if settings is None:
            abort(503, "The admin panel is not configured.")
        request.max_content_length = MAX_FORM_BYTES
        if request.endpoint in OPEN_ENDPOINTS:
            return None
        g.operator = signed_in_operator()
        if g.operator is None:
            return render_template("admin/sign_in.html"), 401
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            check_csrf()
        return None

    @admin.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response

    @admin.errorhandler(HTTPException)
    def http_error(error):
        return render_template("admin/error.html", title=error.name, message=error.description), error.code

    @admin.get("/login")
    def login():
        if signed_in_operator():
            return redirect(url_for("admin.queue"))
        try:
            return oauth.oidc.authorize_redirect(
                settings.origin + url_for("admin.callback"), prompt="select_account"
            )
        except SIGN_IN_ERRORS:
            current_app.logger.exception("Admin sign-in could not start")
            abort(502, "The sign-in service is unavailable. Try again shortly.")

    @admin.get("/auth/callback")
    def callback():
        try:
            claims = oauth.oidc.authorize_access_token().get("userinfo") or {}
        except RequestException:
            current_app.logger.exception("Admin sign-in could not reach the provider")
            abort(502, "The sign-in service is unavailable. Try again shortly.")
        except SIGN_IN_ERRORS as error:
            current_app.logger.warning("Admin sign-in failed: %s", type(error).__name__)
            abort(400, "Sign-in was cancelled, expired or could not be verified. Start again.")
        subject = claims.get("sub")
        session.clear()
        if not isinstance(subject, str) or not subject:
            abort(400, "Sign-in could not be verified. Start again.")
        if subject not in settings.subjects:
            current_app.logger.warning("Admin sign-in refused: not an operator")
            abort(403, f"This account is not a sticker operator. Its user ID is {subject}.")
        session.update(
            subject=subject, csrf=secrets.token_urlsafe(32), expires=int(time.time()) + SESSION_SECONDS
        )
        g.operator = subject
        audit("sign-in", "-")
        return redirect(url_for("admin.queue"))

    @admin.post("/logout")
    def logout():
        audit("sign-out", "-")
        session.clear()
        return redirect(url_for("admin.queue"), 303)

    @admin.get("", strict_slashes=False)
    def queue():
        status = request.args.get("status", "pending")
        if status not in STATUSES:
            abort(404)
        page = page_number()
        with connect(path) as db:
            submissions, more = paged(
                db,
                f"""SELECT s.id, {SUBMISSION_SOURCE} AS source, s.status, s.animated, s.created_at, c.publisher, c.banned
                   FROM submissions s JOIN creators c ON c.id = s.creator_id
                   WHERE s.status = ? ORDER BY s.created_at, s.id""",
                (status,), page, QUEUE_PAGE,
            )
            counts = dict(db.execute("SELECT status, COUNT(*) FROM submissions GROUP BY status").fetchall())
        return render_template(
            "admin/queue.html", submissions=submissions, status=status, statuses=STATUSES,
            counts=counts, page=page, more=more,
        )

    @admin.get("/submissions/<submission_id>/image.webp")
    def image(submission_id):
        with connect(path) as db:
            row = db.execute("SELECT image FROM submissions WHERE id = ?", (submission_id,)).fetchone()
        if row is None:
            abort(404)
        return current_app.response_class(row["image"], mimetype="image/webp")

    @admin.post("/submissions/<submission_id>/decision")
    def decision(submission_id):
        choice = request.form.get("decision")
        if choice not in ("approve", "reject"):
            abort(400, "Choose approve or reject.")
        try:
            moderation.decide(
                path, submission_id, approve=choice == "approve",
                rights_confirmed=request.form.get("rights_confirmed") == "yes",
            )
        except ValueError as error:
            flash(str(error), "error")
        else:
            audit(choice, submission_id)
            flash("Sticker approved." if choice == "approve" else "Sticker rejected.", "success")
        return redirect(url_for("admin.queue"), 303)

    @admin.get("/packs")
    def packs():
        page = page_number()
        with connect(path) as db:
            rows, more = paged(
                db,
                """SELECT p.id, p.name, p.version, p.withdrawn, c.publisher, c.banned,
                       (SELECT COUNT(*) FROM pack_stickers WHERE pack_id = p.id) AS stickers,
                       (SELECT COUNT(*) FROM reports WHERE pack_id = p.id) AS reports,
                       (SELECT submission_id FROM pack_stickers WHERE pack_id = p.id
                        ORDER BY position LIMIT 1) AS cover
                   FROM packs p JOIN creators c ON c.id = p.creator_id ORDER BY p.withdrawn, p.name, p.id""",
                (), page, LIST_PAGE,
            )
        return render_template("admin/packs.html", packs=rows, page=page, more=more)

    def pack_form(creator_id, animated, *, pack=None, values=None):
        """Render the pack editor. values holds rejected input to show again."""
        page = page_number()
        with connect(path) as db:
            creator = db.execute(
                "SELECT id, publisher, banned FROM creators WHERE id = ?", (creator_id,)
            ).fetchone()
            if creator is None:
                abort(404)
            saved = db.execute(
                """SELECT submission_id, emojis FROM pack_stickers WHERE pack_id = ? ORDER BY position""",
                (pack["id"],),
            ).fetchall() if pack else []
            chosen = values["chosen"] if values else {
                row["submission_id"]: (str(index), " ".join(json.loads(row["emojis"])))
                for index, row in enumerate(saved, 1)
            }
            listed = list(dict.fromkeys([*(row["submission_id"] for row in saved), *chosen]))[:100]
            available, more = paged(
                db,
                """SELECT s.id FROM submissions s
                   WHERE s.creator_id = ? AND s.animated = ? AND s.status = 'approved'
                   AND NOT EXISTS (SELECT 1 FROM pack_stickers ps WHERE ps.submission_id = s.id)
                   ORDER BY s.created_at, s.id""",
                (creator_id, animated), page, PICKER_PAGE,
            )
        sticker_ids = list(dict.fromkeys([*listed, *(row["id"] for row in available)]))
        reports = []
        if pack:
            with connect(path) as db:
                reports = db.execute(
                    "SELECT reason, created_at FROM reports WHERE pack_id = ? ORDER BY id DESC LIMIT ?",
                    (pack["id"], LIST_PAGE),
                ).fetchall()
        return render_template(
            "admin/pack.html", pack=pack, creator=creator, animated=animated, sticker_ids=sticker_ids,
            chosen=chosen, reports=reports, page=page, more=more,
            pack_id=values["id"] if values else "",
            name=values["name"] if values else pack["name"] if pack else "",
            version=values["version"] if values else pack["version"] if pack else 0,
        )

    def find_pack(pack_id):
        with connect(path) as db:
            pack = db.execute(
                """SELECT p.id, p.name, p.version, p.withdrawn, p.creator_id,
                       COALESCE((SELECT MAX(s.animated) FROM pack_stickers ps
                                 JOIN submissions s ON s.id = ps.submission_id
                                 WHERE ps.pack_id = p.id), 0) AS animated
                   FROM packs p WHERE p.id = ?""",
                (pack_id,),
            ).fetchone()
        if pack is None:
            abort(404)
        return pack

    @admin.get("/new-pack")
    def new_pack():
        creator_id = request.args.get("creator")
        if creator_id:
            return pack_form(creator_id, int(request.args.get("animated") == "1"))
        with connect(path) as db:
            sources = db.execute(
                """SELECT c.id, c.publisher, s.animated, COUNT(*) AS ready
                   FROM submissions s JOIN creators c ON c.id = s.creator_id
                   WHERE s.status = 'approved' AND c.banned = 0
                   AND NOT EXISTS (SELECT 1 FROM pack_stickers ps WHERE ps.submission_id = s.id)
                   GROUP BY c.id, s.animated ORDER BY c.publisher, s.animated"""
            ).fetchall()
        return render_template("admin/new_pack.html", sources=sources)

    @admin.get("/packs/<pack_id>")
    def pack(pack_id):
        row = find_pack(pack_id)
        return pack_form(row["creator_id"], row["animated"], pack=row)

    def save(existing, creator_id, animated):
        chosen = {
            sticker_id: (
                request.form.get(f"position-{sticker_id}", "").strip(),
                request.form.get(f"emojis-{sticker_id}", "").strip(),
            )
            for sticker_id in request.form.getlist("sticker")
        }
        values = {
            "id": existing["id"] if existing else request.form.get("id", "").strip(),
            "name": request.form.get("name", ""),
            "version": request.form.get("version", type=int) if existing else 0,
            "chosen": chosen,
        }
        try:
            if values["version"] is None:
                raise ValueError("Reload the pack and try again.")
            try:
                pack_id = moderation.slug(values["id"])
            except ValueError as error:
                raise ValueError(f"Pack ID: {error}") from None
            try:
                name = moderation.label(values["name"])
            except ValueError as error:
                raise ValueError(f"Pack name: {error}") from None
            stickers = []
            for sticker_id, (position, tags) in chosen.items():
                emojis = [tag for tag in re.split(r"[,\s]+", tags) if tag]
                if not re.fullmatch(r"[0-9]{1,3}", position) or not moderation.valid_emojis(emojis):
                    raise ValueError("Give each chosen sticker an order number and 1–3 emoji.")
                stickers.append((int(position), sticker_id, emojis))
            if len({position for position, _, _ in stickers}) != len(stickers):
                raise ValueError("Give each chosen sticker a different order number.")
            moderation.publish(
                path, pack_id, creator=creator_id, name=name, expected_version=values["version"],
                stickers=[(sticker_id, emojis) for _, sticker_id, emojis in sorted(stickers)],
            )
        except ValueError as error:
            flash(str(error), "error")
            return pack_form(creator_id, animated, pack=existing, values=values), 422
        audit("publish", pack_id)
        flash("Pack updated." if existing else "Pack published.", "success")
        return redirect(url_for("admin.pack", pack_id=pack_id), 303)

    @admin.post("/new-pack")
    def create_pack():
        return save(None, request.form.get("creator", ""), int(request.form.get("animated") == "1"))

    @admin.post("/packs/<pack_id>")
    def update_pack(pack_id):
        existing = find_pack(pack_id)
        return save(existing, existing["creator_id"], existing["animated"])

    @admin.post("/packs/<pack_id>/takedown")
    def takedown(pack_id):
        if request.form.get("confirm") != "yes":
            flash("Confirm the takedown first.", "error")
        else:
            find_pack(pack_id)
            moderation.takedown(path, pack_id)
            audit("takedown", pack_id)
            flash("Pack taken down.", "success")
        return redirect(url_for("admin.pack", pack_id=pack_id), 303)

    @admin.get("/reports")
    def reports():
        page = page_number()
        with connect(path) as db:
            rows, more = paged(
                db,
                """SELECT r.pack_id, r.reason, r.created_at, p.name, p.withdrawn, c.publisher, c.banned
                   FROM reports r JOIN packs p ON p.id = r.pack_id
                   JOIN creators c ON c.id = p.creator_id ORDER BY r.id DESC""",
                (), page, LIST_PAGE,
            )
        return render_template("admin/reports.html", reports=rows, page=page, more=more)

    app.register_blueprint(admin)
