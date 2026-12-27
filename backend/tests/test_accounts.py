import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from unittest.mock import patch
from urllib.error import URLError

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from PIL import Image
from sticker_backend import app as app_module
from sticker_backend.accounts import load_verifier
from sticker_backend.app import create_app
from sticker_backend.operator import main
from sticker_backend.store import SCHEMA, connect, database_path
from werkzeug.test import EnvironBuilder

ISSUER = "https://identity.example"
PROJECT = "submissions-project"
IOS, ANDROID = "ios-client", "android-client"
SUBJECT = "private-subject-123"
SETTINGS = {
    "SUBMISSION_OIDC_ISSUER": ISSUER,
    "SUBMISSION_OIDC_JWKS_URL": "",
    "SUBMISSION_OIDC_AUDIENCE": PROJECT,
    "SUBMISSION_OIDC_CLIENT_IDS": f"{IOS}, {ANDROID}",
}
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(key, kid):
    return {
        **jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True),
        "kid": kid, "use": "sig", "alg": "RS256",
    }


def access_claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": ISSUER, "sub": SUBJECT, "aud": [IOS, ANDROID, PROJECT], "client_id": IOS,
        "jti": "token-1", "iat": now, "nbf": now, "exp": now + 300, **overrides,
    }
    return {name: value for name, value in claims.items() if value is not None}


def id_claims():
    return access_claims(
        jti=None, nbf=None, azp=IOS, auth_time=int(time.time()), amr=["pwd"], at_hash="hash", sid="session",
    )


def sign(claims, key=KEY, kid="current", algorithm="RS256"):
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": kid} if kid else None)


def picture():
    stream = io.BytesIO()
    Image.new("RGB", (64, 64), "orange").save(stream, "PNG")
    return stream.getvalue()


class AccountTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DATA_DIR": directory, "MATRIX_CANDIDATE_TOKEN": "collector", **SETTINGS,
        }))
        self.keys = {"keys": [jwk(KEY, "current")]}
        self.fetches = []
        self.enterContext(patch("urllib.request.OpenerDirector.open", self.fetch))
        self.app = create_app()

    def fetch(self, request, *args, **kwargs):
        self.fetches.append(request.full_url)
        if isinstance(self.keys, Exception):
            raise self.keys
        return io.BytesIO(self.keys if isinstance(self.keys, bytes) else json.dumps(self.keys).encode())

    def submit(self, token, *, route="/v1/submissions", app=None, data=None, **fields):
        fields = {"terms_accepted": "true", "rights_confirmed": "true", **fields}
        with closing(EnvironBuilder(
            path=route, method="POST", headers={"Authorization": f"Bearer {token}"},
            data={"file": (io.BytesIO(data or picture()), "sticker.png"), **fields},
        )) as request:
            environ = request.get_environ()
            with environ["wsgi.input"]:
                return (app or self.app).test_client().open(environ)

    def operator(self, *args):
        output = io.StringIO()
        with redirect_stdout(output), patch("sys.argv", ["operator", *args]):
            main()
        return output.getvalue()

    def query(self, sql, *parameters):
        with connect(database_path()) as db:
            return [tuple(row) for row in db.execute(sql, parameters)]

    def test_both_apps_submit_as_one_private_creator(self):
        first = self.submit(sign(access_claims(email="person@example.com", name="Real Name")))
        second = self.submit(sign(access_claims(client_id=ANDROID, jti="token-2", groups=["admin"])))
        self.assertEqual((first.status_code, first.json["status"]), (202, "pending"))
        self.assertEqual(second.status_code, 202)
        self.assertEqual(self.fetches, [f"{ISSUER}/oauth/v2/keys"])

        rows = json.loads(self.operator("review-list"))
        self.assertEqual({row["id"] for row in rows}, {first.json["id"], second.json["id"]})
        self.assertEqual({row["source"] for row in rows}, {"account"})
        self.assertEqual(len({row["creator_id"] for row in rows}), 1)
        with closing(sqlite3.connect(database_path())) as db:
            dump = "\n".join(line for line in db.iterdump())
        for private in (SUBJECT, ISSUER, "person@example.com", "Real Name", "token-1"):
            self.assertNotIn(private, dump)

    def test_review_list_tells_sources_apart(self):
        invite = self.operator("issue-invite", "artist", "--publisher", "Artist").strip()
        expected = {
            self.submit(sign(access_claims())).json["id"]: "account",
            self.submit(invite).json["id"]: "invite",
            self.submit("collector", route="/v1/internal/candidates", event_id="e").json["id"]: "matrix",
        }
        rows = json.loads(self.operator("review-list"))
        self.assertEqual({row["id"]: row["source"] for row in rows}, expected)
        self.assertEqual(
            {row["source"] for row in json.loads(self.operator("review-list", "--status", "approved"))}, {"seed"}
        )

    def test_creators_are_separated_by_subject_and_issuer(self):
        self.assertEqual(self.submit(sign(access_claims())).status_code, 202)
        self.assertEqual(self.submit(sign(access_claims(sub="someone-else"))).status_code, 202)
        with patch.dict(os.environ, {"SUBMISSION_OIDC_ISSUER": "https://other.example"}):
            other = create_app()
        self.assertEqual(self.submit(sign(access_claims(iss="https://other.example")), app=other).status_code, 202)
        self.assertEqual(self.query("SELECT COUNT(DISTINCT creator_id) FROM submissions WHERE source = 'invite'"), [(3,)])

    def test_id_tokens_are_refused(self):
        self.assertEqual(self.submit(sign(id_claims())).status_code, 401)
        # A Zitadel action can add a jti to an ID token, but can't remove azp.
        self.assertEqual(self.submit(sign(access_claims(azp=IOS, jti="from-action"))).status_code, 401)
        # An ID token stays refused if a provider adds access token claims to it.
        for name, value in (
            ("azp", IOS), ("nonce", "n"), ("at_hash", "h"), ("c_hash", "h"), ("auth_time", 1), ("amr", ["pwd"]),
            ("acr", "1"), ("sid", "s"), ("act", {"sub": "admin"}),
        ):
            with self.subTest(claim=name):
                self.assertEqual(self.submit(sign(access_claims(**{name: value}))).status_code, 401)

    def test_invalid_access_tokens_are_refused(self):
        now = int(time.time())
        cases = {
            "issuer": access_claims(iss=ISSUER + "/"),
            "audience": access_claims(aud=[IOS, ANDROID]),
            "other client": access_claims(client_id="admin-client"),
            "client type": access_claims(client_id=[IOS]),
            "expired": access_claims(exp=now - 60),
            "not yet valid": access_claims(nbf=now + 120),
            "empty subject": access_claims(sub=""),
            "numeric subject": access_claims(sub=5),
            **{f"no {name}": access_claims(**{name: None}) for name in (
                "iss", "sub", "aud", "exp", "iat", "nbf", "jti", "client_id",
            )},
        }
        tokens = {name: sign(claims) for name, claims in cases.items()}
        header, payload, signature = sign(access_claims()).split(".")
        tokens.update({
            "wrong key": sign(access_claims(), key=OTHER_KEY),
            "unknown kid": sign(access_claims(), kid="unknown"),
            "no kid": sign(access_claims(), kid=None),
            "unsigned": sign(access_claims(), key=None, algorithm="none"),
            "HMAC": sign(access_claims(), key="s" * 32, algorithm="HS256"),
            "tampered": ".".join((header, sign(access_claims(sub="x")).split(".")[1], signature)),
            "malformed": "a.b.c",
        })
        for name, token in tokens.items():
            with self.subTest(name):
                response = self.submit(token)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
        self.assertEqual(self.query("SELECT COUNT(*) FROM submitter_accounts"), [(0,)])

    def test_key_rotation_and_refetch_limit(self):
        with patch("jwt.jwks_client.time.monotonic", return_value=1000.0) as clock:
            self.assertEqual(self.submit(sign(access_claims())).status_code, 202)
            for kid in ("a", "b", "c"):
                self.assertEqual(self.submit(sign(access_claims(), kid=kid)).status_code, 401)
            self.assertEqual(len(self.fetches), 1)
            self.keys = {"keys": [jwk(OTHER_KEY, "next")]}
            clock.return_value += 60
            self.assertEqual(self.submit(sign(access_claims(), key=OTHER_KEY, kid="next")).status_code, 202)
        self.assertEqual(len(self.fetches), 2)

    def test_unavailable_keys_do_not_look_like_a_bad_token(self):
        for keys in (URLError("down"), TimeoutError(), ConnectionResetError(), b"<html>", {"keys": []}):
            with self.subTest(repr(keys)):
                self.keys = keys
                self.assertEqual(self.submit(sign(access_claims())).status_code, 503)
        invite = self.operator("issue-invite", "artist", "--publisher", "Artist").strip()
        self.assertEqual(self.submit(invite).status_code, 202)

    def test_ban_applies_to_the_account_even_during_upload(self):
        token = sign(access_claims())
        self.assertEqual(self.submit(token).status_code, 202)
        (creator_id,), = self.query("SELECT creator_id FROM submitter_accounts")
        normalize = app_module.normalize

        def ban_then_normalize(data):
            self.operator("ban-creator", creator_id)
            return normalize(data)

        with patch.object(app_module, "normalize", ban_then_normalize):
            self.assertEqual(self.submit(token).status_code, 403)
        with patch.object(app_module, "normalize", side_effect=AssertionError("decoded an image")):
            self.assertEqual(self.submit(sign(access_claims(client_id=ANDROID, jti="new"))).status_code, 403)
        self.assertEqual(self.submit(sign(access_claims(sub="someone-else"))).status_code, 202)
        self.assertEqual(self.query("SELECT COUNT(*) FROM submissions WHERE creator_id = ?", creator_id), [(1,)])

    def test_concurrent_first_submissions_share_a_creator(self):
        token = sign(access_claims())
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = [response.status_code for response in pool.map(lambda _: self.submit(token), range(4))]
        self.assertEqual(statuses, [202] * 4)
        self.assertEqual(self.query("SELECT COUNT(*) FROM submitter_accounts"), [(1,)])

    def test_refused_uploads_do_not_create_a_creator(self):
        token = sign(access_claims())
        self.assertEqual(self.submit(token, terms_accepted="false").status_code, 400)
        self.assertEqual(self.submit(token, rights_confirmed="false").status_code, 400)
        self.assertEqual(self.submit(token, data=b"not an image").status_code, 422)
        self.assertEqual(self.query("SELECT COUNT(*) FROM submitter_accounts"), [(0,)])

    def test_credentials_stay_separate(self):
        self.assertEqual(self.submit("collector").status_code, 401)
        self.assertEqual(
            self.submit(sign(access_claims()), route="/v1/internal/candidates", event_id="e").status_code, 401
        )
        self.assertEqual(self.submit(sign(access_claims())).status_code, 202)
        (creator_id,), = self.query("SELECT creator_id FROM submitter_accounts")
        with self.assertRaises(SystemExit), patch("sys.stderr", new=io.StringIO()):
            self.operator("issue-invite", creator_id)

    def test_missing_or_unsafe_settings_disable_only_accounts(self):
        cases = [(name, "") for name in SETTINGS if name != "SUBMISSION_OIDC_JWKS_URL"] + [
            ("SUBMISSION_OIDC_ISSUER", "http://identity.example"),
            ("SUBMISSION_OIDC_ISSUER", "https://user@identity.example"),
            ("SUBMISSION_OIDC_JWKS_URL", "http://identity.example/keys"),
            ("SUBMISSION_OIDC_JWKS_URL", "https://elsewhere.example/keys"),
            ("SUBMISSION_OIDC_JWKS_URL", "https://identity.example:8443/keys"),
            ("SUBMISSION_OIDC_CLIENT_IDS", " , "),
        ]
        for name, value in cases:
            with self.subTest(name=name, value=value):
                self.assertEqual(load_verifier({**SETTINGS, name: value}), (None, [name]))
        with patch.dict(os.environ, {"SUBMISSION_OIDC_AUDIENCE": ""}):
            app = create_app()
        self.assertEqual(self.submit(sign(access_claims()), app=app).status_code, 503)
        invite = self.operator("issue-invite", "artist", "--publisher", "Artist").strip()
        self.assertEqual(self.submit(invite, app=app).status_code, 202)
        self.assertEqual(self.fetches, [])

    def test_upgrade_keeps_existing_data_and_allows_rollback(self):
        invite = self.operator("issue-invite", "artist", "--publisher", "Artist").strip()
        self.assertEqual(self.submit(invite).status_code, 202)
        tables = ("creators", "invites", "submissions", "packs", "pack_stickers", "reports")
        with connect(database_path(), write=True) as db:
            db.execute("DROP TABLE submitter_accounts")
        before = {table: self.query(f"SELECT * FROM {table}") for table in tables}
        schema = self.query("SELECT sql FROM sqlite_master WHERE name = 'submissions'")

        app = create_app()
        self.assertEqual({table: self.query(f"SELECT * FROM {table}") for table in tables}, before)
        self.assertEqual(self.query("SELECT sql FROM sqlite_master WHERE name = 'submissions'"), schema)
        self.assertEqual(self.submit(invite, app=app).status_code, 202)
        self.assertEqual(self.submit(sign(access_claims()), app=app).status_code, 202)
        # Earlier versions only know the old sources, so account rows must satisfy that constraint.
        self.assertIn("source IN ('invite', 'matrix', 'seed')", SCHEMA)
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])


if __name__ == "__main__":
    unittest.main()
