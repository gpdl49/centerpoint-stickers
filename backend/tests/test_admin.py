import io
import os
import re
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fake_oidc import CLIENT_ID, CLIENT_SECRET, FakeProvider
from joserfc.jwk import RSAKey
from PIL import Image
from sticker_backend import moderation
from sticker_backend.admin import SESSION_SECONDS, SETTINGS, load_settings
from sticker_backend.app import create_app
from sticker_backend.images import normalize
from sticker_backend.store import MATRIX_CREATOR, connect, database_path

ORIGIN = "https://stickers.example"


class AdminCase(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.provider = self.enterContext(FakeProvider())
        self.environ = {
            "DATA_DIR": directory,
            "ADMIN_PUBLIC_URL": ORIGIN,
            "ADMIN_OIDC_ISSUER": self.provider.issuer,
            "ADMIN_OIDC_CLIENT_ID": CLIENT_ID,
            "ADMIN_OIDC_CLIENT_SECRET": CLIENT_SECRET,
            "ADMIN_SESSION_SECRET": "s" * 32,
            "ADMIN_OPERATOR_SUBJECTS": "operator-1, operator-2",
        }
        self.app, self.client = self.start()

    def start(self, **changes):
        with patch.dict(os.environ, {**self.environ, **changes}):
            app = create_app()
        app.logger.disabled = True
        return app, app.test_client()

    def get(self, path, client=None):
        return (client or self.client).get(path, base_url=ORIGIN)

    def begin(self, client=None):
        """Start signing in and return the callback path that the provider redirects to."""
        response = self.get("/admin/login", client)
        self.assertEqual(response.status_code, 302)
        callback = urlsplit(self.provider.authorize(urlsplit(response.location).query))
        self.assertEqual(f"{callback.scheme}://{callback.netloc}", ORIGIN)
        return f"{callback.path}?{callback.query}"

    def sign_in(self, client=None):
        response = self.get(self.begin(client), client)
        self.assertEqual((response.status_code, response.location), (302, "/admin"))

    def token(self):
        return re.search(r'name="csrf_token" value="([^"]+)"', self.get("/admin").text)[1]

    def post(self, path, data=None, *, token=None, origin=ORIGIN):
        return self.client.post(
            path, base_url=ORIGIN, headers={"Origin": origin} if origin else {},
            data={"csrf_token": self.token() if token is None else token, **(data or {})},
        )

    def add(self, sticker_id, source="invite", status="pending", animated=False, color="orange"):
        stream = io.BytesIO()
        Image.new("RGB", (40, 40), color).save(stream, "PNG")
        with connect(database_path_for(self.environ), write=True) as db:
            creator = MATRIX_CREATOR if source == "matrix" else "artist"
            db.execute("INSERT OR IGNORE INTO creators (id, publisher) VALUES ('artist', '<b>Artist</b>')")
            db.execute(
                "INSERT INTO submissions (id, creator_id, source, status, image, animated) VALUES (?, ?, ?, ?, ?, ?)",
                (sticker_id, creator, source, status, normalize(stream.getvalue()).data, animated),
            )

    def status(self, sticker_id):
        with connect(database_path_for(self.environ)) as db:
            return db.execute("SELECT status FROM submissions WHERE id = ?", (sticker_id,)).fetchone()[0]

    def catalog(self):
        return {pack["id"]: pack for pack in self.get("/v1/packs").json["packs"]}


def database_path_for(environ):
    with patch.dict(os.environ, environ):
        return database_path()


class ConfigurationTests(AdminCase):
    def test_incomplete_configuration_disables_only_the_panel(self):
        for name in SETTINGS:
            with self.subTest(name):
                _, client = self.start(**{name: ""})
                for path in ("/admin", "/admin/", "/admin/login", "/admin/auth/callback", "/admin/packs",
                             "/admin/submissions/signal-hi/image.webp", "/admin/static/admin.css"):
                    response = self.get(path, client)
                    self.assertEqual(response.status_code, 503, path)
                    self.assertNotIn("Set-Cookie", response.headers)
                self.assertEqual(client.post("/admin/logout").status_code, 503)
                self.assertEqual(self.get("/healthz", client).status_code, 200)
                self.assertEqual(len(self.get("/v1/packs", client).json["packs"]), 1)

    def test_invalid_settings(self):
        for name, value in (
            ("ADMIN_PUBLIC_URL", "http://stickers.example"),
            ("ADMIN_PUBLIC_URL", "https://stickers.example/admin"),
            ("ADMIN_PUBLIC_URL", "https://user@stickers.example"),
            ("ADMIN_PUBLIC_URL", "https://stickers.example:port"),
            ("ADMIN_OIDC_ISSUER", "http://issuer.example"),
            ("ADMIN_SESSION_SECRET", "short"),
            ("ADMIN_OPERATOR_SUBJECTS", " , "),
        ):
            with self.subTest(name=name, value=value):
                self.assertEqual(load_settings({**self.environ, name: value}), (None, [name]))
        settings, _ = load_settings({**self.environ, "ADMIN_PUBLIC_URL": "https://Stickers.example:443/"})
        self.assertEqual(settings.origin, ORIGIN)

    def test_provider_is_contacted_only_at_sign_in(self):
        self.get("/admin")
        self.assertEqual(self.provider.requests, [])
        _, client = self.start(ADMIN_OIDC_ISSUER="http://127.0.0.1:1")
        self.assertEqual(self.get("/v1/packs", client).status_code, 200)
        self.assertEqual(self.get("/admin/login", client).status_code, 502)


class SignInTests(AdminCase):
    def test_every_page_needs_an_operator(self):
        self.add("private")
        for path in ("/admin", "/admin/packs", "/admin/packs/signal-sprites", "/admin/new-pack",
                     "/admin/reports", "/admin/submissions/private/image.webp"):
            response = self.get(path)
            self.assertEqual(response.status_code, 401, path)
            self.assertNotIn("private", response.text)
        response = self.client.post("/admin/submissions/private/decision", data={"decision": "approve"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.status("private"), "pending")

    def test_authorization_request_and_session_cookie(self):
        response = self.get("/admin/login")
        query = parse_qs(urlsplit(response.location).query)
        self.assertEqual(query["redirect_uri"], [f"{ORIGIN}/admin/auth/callback"])
        self.assertEqual((query["scope"], query["code_challenge_method"]), (["openid"], ["S256"]))
        self.assertTrue(query["state"] and query["nonce"] and query["code_challenge"])

        self.sign_in()
        page = self.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", page.headers["Content-Security-Policy"])
        cookie = self.client.get_cookie("__Secure-stickers-admin", "stickers.example", "/admin")
        self.assertTrue(cookie.secure and cookie.http_only)
        self.assertEqual(cookie.same_site, "Lax")
        self.assertIsNone(self.client.get_cookie("__Secure-stickers-admin", "stickers.example", "/"))

    def test_other_accounts_are_refused(self):
        self.provider.subject = "stranger"
        response = self.get(self.begin())
        self.assertEqual(response.status_code, 403)
        self.assertIn("stranger", response.text)
        self.assertEqual(self.get("/admin").status_code, 401)

    def test_unverifiable_responses_are_refused(self):
        other_client = self.app.test_client()
        self.assertEqual(self.get(self.begin(other_client)).status_code, 400)
        self.assertEqual(self.get("/admin/auth/callback?error=access_denied&state=x").status_code, 400)
        for claims in (
            {"nonce": "wrong"}, {"aud": ["other"], "azp": "other"}, {"iss": "https://other.example"},
            {"exp": int(time.time()) - 3600},
        ):
            with self.subTest(claims):
                self.provider.claims = claims
                self.assertEqual(self.get(self.begin()).status_code, 400)
        self.provider.claims = {}
        self.provider.signing_key = RSAKey.generate_key(2048, parameters={"kid": "test"}, private=True)
        self.assertEqual(self.get(self.begin()).status_code, 400)
        self.assertEqual(self.get("/admin").status_code, 401)

    def test_callback_cannot_be_replayed(self):
        callback = self.begin()
        self.assertEqual(self.get(callback).status_code, 302)
        self.assertEqual(self.get(callback).status_code, 400)

    def test_session_ends_on_expiry_removal_and_sign_out(self):
        self.sign_in()
        now = time.time()
        with patch("sticker_backend.admin.time.time", return_value=now + SESSION_SECONDS + 1):
            self.assertEqual(self.get("/admin").status_code, 401)
        self.assertEqual(self.get("/admin").status_code, 200)

        cookie = self.client.get_cookie("__Secure-stickers-admin", "stickers.example", "/admin").value
        for subjects, expected in (("operator-1", 200), ("operator-2", 401)):
            _, client = self.start(ADMIN_OPERATOR_SUBJECTS=subjects)
            client.set_cookie("__Secure-stickers-admin", cookie, domain="stickers.example", path="/admin", secure=True)
            self.assertEqual(self.get("/admin", client).status_code, expected)

        self.assertEqual(self.post("/admin/logout").status_code, 303)
        self.assertEqual(self.get("/admin").status_code, 401)

    def test_forms_need_a_token_and_the_right_origin(self):
        self.add("target")
        self.sign_in()
        path, data = "/admin/submissions/target/decision", {"decision": "approve"}
        self.assertEqual(self.post(path, data, token="").status_code, 403)
        self.assertEqual(self.post(path, data, token="é").status_code, 403)
        self.assertEqual(self.post(path, data, origin="https://evil.example").status_code, 403)
        self.assertEqual(self.post(path, data, origin="null").status_code, 403)
        self.assertEqual(self.get(path).status_code, 405)
        self.assertEqual(self.status("target"), "pending")
        self.assertEqual(self.post(path, data, origin=None).status_code, 303)
        self.assertEqual(self.status("target"), "approved")


class ModerationTests(AdminCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def pack_fields(self, ids, **changes):
        fields = {"creator": "artist", "animated": "0", "id": "guest-pack", "name": "Guest", "sticker": ids}
        for index, sticker_id in enumerate(ids, 1):
            fields |= {f"position-{sticker_id}": str(index), f"emojis-{sticker_id}": "🙂 👋"}
        return {**fields, **changes}

    def test_private_preview_and_decisions(self):
        self.add("first")
        self.add("second")
        preview = self.get("/admin/submissions/first/image.webp")
        self.assertEqual((preview.status_code, preview.mimetype), (200, "image/webp"))
        self.assertEqual(preview.headers["Cache-Control"], "no-store")
        page = self.get("/admin").text
        self.assertIn("&lt;b&gt;Artist&lt;/b&gt;", page)
        self.assertNotIn("<b>Artist", page)

        self.post("/admin/submissions/first/decision", {"decision": "approve"})
        self.post("/admin/submissions/second/decision", {"decision": "reject"})
        self.assertEqual((self.status("first"), self.status("second")), ("approved", "rejected"))
        self.post("/admin/submissions/second/decision", {"decision": "approve"})
        self.assertEqual(self.status("second"), "rejected")
        self.assertIn("Choose a pending submission.", self.get("/admin?status=rejected").text)
        self.assertEqual(self.post("/admin/submissions/first/decision").status_code, 400)

    def test_queue_labels_each_source(self):
        self.add("invited")
        self.add("chat", source="matrix")
        self.add("account")
        with connect(database_path_for(self.environ), write=True) as db:
            db.execute("INSERT INTO creators (id, publisher) VALUES ('member', 'Member')")
            db.execute("INSERT INTO submitter_accounts (digest, creator_id) VALUES ('digest', 'member')")
            db.execute("UPDATE submissions SET creator_id = 'member' WHERE id = 'account'")

        def labels(status):
            page = self.get(f"/admin?status={status}").text
            return {
                re.search(r"<code>(.+?)</code>", card)[1]: re.search(r'<p class="meta">(.+?) ·', card)[1]
                for card in page.split('<li class="card">')[1:]
            }

        self.assertEqual(labels("pending"), {
            "invited": "Invited upload", "chat": "Matrix chat", "account": "Signed-in upload",
        })
        self.assertEqual(set(labels("approved").values()), {"Starter pack"})

    def test_matrix_images_need_rights_confirmation(self):
        self.add("chat", source="matrix")
        path = "/admin/submissions/chat/decision"
        self.post(path, {"decision": "approve"})
        self.assertEqual(self.status("chat"), "pending")
        self.post(path, {"decision": "approve", "rights_confirmed": "yes"})
        self.assertEqual(self.status("chat"), "approved")

    def test_publish_update_and_takedown(self):
        ids = ["one", "two", "three"]
        for sticker_id in ids:
            self.add(sticker_id, status="approved")
        self.add("four")
        self.assertIn("creator=artist", self.get("/admin/new-pack").text)
        form = self.get("/admin/new-pack?creator=artist&animated=0").text
        self.assertIn('value="one"', form)
        self.assertNotIn('value="four"', form)

        for changes in (
            {"id": "Bad ID"}, {"name": " "}, {"position-two": "1"}, {"emojis-two": ""},
            {"sticker": ids[:2]}, {"sticker": ["one", "two", "four"], "position-four": "4", "emojis-four": "🙂"},
            {"id": "signal-sprites"},
        ):
            with self.subTest(changes):
                self.assertEqual(self.post("/admin/new-pack", self.pack_fields(ids, **changes)).status_code, 422)
        rejected = self.post("/admin/new-pack", self.pack_fields(ids, name="Kept name", id="Bad ID"))
        self.assertIn('value="Kept name"', rejected.text)
        self.assertNotIn("guest-pack", self.catalog())

        fields = self.pack_fields(ids, **{"position-three": "0"})
        self.assertEqual(self.post("/admin/new-pack", fields).status_code, 303)
        pack = self.catalog()["guest-pack"]
        self.assertEqual([sticker["id"] for sticker in pack["stickers"]], ["three", "one", "two"])
        self.assertEqual(pack["stickers"][0]["emojis"], ["🙂", "👋"])
        self.assertEqual(self.post("/admin/new-pack", fields).status_code, 422)

        update = self.pack_fields(ids, name="Renamed", version="1")
        self.assertEqual(self.post("/admin/packs/guest-pack", update).status_code, 303)
        self.assertEqual(self.post("/admin/packs/guest-pack", update).status_code, 422)
        pack = self.catalog()["guest-pack"]
        self.assertEqual((pack["name"], pack["version"]), ("Renamed", "2"))

        self.client.post("/v1/reports", json={"pack_id": "guest-pack", "reason": "<script>bad</script>"})
        for path in ("/admin/reports", "/admin/packs/guest-pack"):
            self.assertIn("&lt;script&gt;bad", self.get(path).text)
        self.post("/admin/packs/guest-pack/takedown")
        self.assertIn("guest-pack", self.catalog())
        self.post("/admin/packs/guest-pack/takedown", {"confirm": "yes"})
        self.assertNotIn("guest-pack", self.catalog())
        self.assertEqual(self.get(pack["tray_url"]).status_code, 404)
        self.assertEqual(self.post("/admin/packs/guest-pack", self.pack_fields(ids, version="2")).status_code, 422)
        self.assertEqual(self.get("/admin/packs/guest-pack").status_code, 200)

    def test_public_api_ignores_the_admin_session(self):
        self.add("hidden")
        self.assertEqual(self.get("/media/signal-sprites/hidden.webp").status_code, 404)
        response = self.get("/v1/packs")
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertEqual(self.client.post("/v1/submissions").json, {"error": "A bearer credential is required."})
        self.assertEqual(self.client.post("/v1/submissions").headers["WWW-Authenticate"], "Bearer")

    def test_unversioned_cli_publish_still_updates(self):
        path = database_path_for(self.environ)
        for sticker_id in ("one", "two", "three"):
            self.add(sticker_id, status="approved")
        for _ in range(2):
            moderation.publish(
                path, "cli-pack", creator="artist", name="CLI",
                stickers=[(sticker_id, ["🙂"]) for sticker_id in ("one", "two", "three")],
            )
        self.assertEqual(self.catalog()["cli-pack"]["version"], "2")


if __name__ == "__main__":
    unittest.main()
