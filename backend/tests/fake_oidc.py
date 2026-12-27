"""A loopback OpenID provider for tests. It signs in the current `subject` without asking."""

import base64
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

from joserfc import jwt
from joserfc.jwk import RSAKey

CLIENT_ID = "sticker-admin"
CLIENT_SECRET = "test-client-secret"


class FakeProvider:
    def __init__(self, subject="operator-1", port=0):
        self.subject = subject
        self.claims = {}  # Overrides for the ID token.
        self.signing_key = self.key = RSAKey.generate_key(2048, parameters={"kid": "test"}, private=True)
        self.codes = {}
        self.requests = []
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, status=200):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlsplit(self.path)
                provider.requests.append(url.path)
                if url.path == "/.well-known/openid-configuration":
                    self.reply(provider.metadata())
                elif url.path == "/keys":
                    self.reply({"keys": [provider.key.as_dict(private=False)]})
                elif url.path == "/authorize":
                    self.send_response(302)
                    self.send_header("Location", provider.authorize(url.query))
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.reply({}, 404)

            def do_POST(self):
                provider.requests.append(self.path)
                form = self.rfile.read(int(self.headers["Content-Length"])).decode()
                status, body = provider.token(self.headers.get("Authorization"), parse_qs(form))
                self.reply(body, status)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.issuer = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def metadata(self):
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "jwks_uri": f"{self.issuer}/keys",
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    def authorize(self, query):
        """Record an authorization request and return the callback URL."""
        params = {name: values[0] for name, values in parse_qs(query).items()}
        code = secrets.token_urlsafe(16)
        self.codes[code] = params
        return params["redirect_uri"] + "?" + urlencode({"code": code, "state": params["state"]})

    def token(self, authorization, form):
        expected = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        params = self.codes.pop(form["code"][0], None)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(form.get("code_verifier", [""])[0].encode()).digest()
        ).rstrip(b"=").decode()
        if (
            authorization != f"Basic {expected}" or params is None
            or params.get("code_challenge_method") != "S256" or params["code_challenge"] != challenge
            or form["redirect_uri"][0] != params["redirect_uri"]
        ):
            return 400, {"error": "invalid_grant"}
        now = int(time.time())
        claims = {
            "iss": self.issuer, "sub": self.subject, "aud": [CLIENT_ID, "project"], "azp": CLIENT_ID,
            "nonce": params["nonce"], "iat": now, "exp": now + 300, **self.claims,
        }
        return 200, {
            "access_token": secrets.token_urlsafe(16), "token_type": "Bearer", "expires_in": 300,
            "id_token": jwt.encode({"alg": "RS256", "kid": "test"}, claims, self.signing_key),
        }
