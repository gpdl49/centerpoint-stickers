"""Submitter accounts, authenticated with JWT access tokens from a trusted OpenID provider."""

import json
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import uuid4

import jwt
from jwt.exceptions import PyJWKClientConnectionError, PyJWKSetError, PyJWTError

SETTINGS = (
    "SUBMISSION_OIDC_ISSUER",
    "SUBMISSION_OIDC_AUDIENCE",
    "SUBMISSION_OIDC_CLIENT_IDS",
)
ALGORITHMS = ["RS256"]
REQUIRED_CLAIMS = ["iss", "sub", "aud", "exp", "iat", "nbf", "jti", "client_id"]
# Zitadel gives ID and access tokens the same typ, audience and client_id. In v4.19.2 it sets jti on
# every JWT access token and never on an ID token, but an action could add one there. It also sets azp
# on every ID token, which an action can't remove, and never on an access token. The other claims also
# mark ID tokens, except act, which means someone is acting for the subject.
FORBIDDEN_CLAIMS = {"azp", "nonce", "at_hash", "c_hash", "auth_time", "amr", "acr", "sid", "act"}
CLOCK_SKEW_SECONDS = 30


class InvalidToken(Exception):
    pass


class KeysUnavailable(Exception):
    pass


def https_origin(value):
    try:
        url = urlsplit(value)
        port = url.port or 443
    except ValueError:
        return None
    if url.scheme != "https" or not url.hostname or "@" in url.netloc or url.query or url.fragment:
        return None
    return url.hostname, port


@dataclass(frozen=True)
class TokenVerifier:
    issuer: str
    audience: str
    client_ids: frozenset
    keys: jwt.PyJWKClient

    def account_key(self, token):
        """Verify an access token and return an opaque key for its issuer and subject."""
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") not in ALGORITHMS or not header.get("kid"):
                raise InvalidToken
            claims = jwt.decode(
                token, self.keys.get_signing_key(header["kid"]), algorithms=ALGORITHMS,
                issuer=self.issuer, audience=self.audience, leeway=CLOCK_SKEW_SECONDS,
                options={"require": REQUIRED_CLAIMS},
            )
        # PyJWKClient lets a ValueError through when the response is not JSON.
        except (PyJWKClientConnectionError, PyJWKSetError, OSError, ValueError) as error:
            raise KeysUnavailable from error
        except PyJWTError as error:
            raise InvalidToken from error
        client_id = claims["client_id"]
        if (
            not claims["sub"] or not claims["jti"] or FORBIDDEN_CLAIMS & claims.keys()
            or not isinstance(client_id, str) or client_id not in self.client_ids
        ):
            raise InvalidToken
        return sha256(json.dumps([claims["iss"], claims["sub"]]).encode()).hexdigest()


def load_verifier(environ):
    """Return (verifier, names of missing or invalid variables)."""
    values = {name: environ.get(name, "").strip() for name in SETTINGS}
    invalid = {name for name, value in values.items() if not value}
    issuer = values["SUBMISSION_OIDC_ISSUER"]
    jwks_url = environ.get("SUBMISSION_OIDC_JWKS_URL", "").strip() or issuer.rstrip("/") + "/oauth/v2/keys"
    origin = https_origin(issuer)
    if origin is None:
        invalid.add("SUBMISSION_OIDC_ISSUER")
    elif https_origin(jwks_url) != origin:
        invalid.add("SUBMISSION_OIDC_JWKS_URL")
    client_ids = frozenset(
        client_id.strip() for client_id in values["SUBMISSION_OIDC_CLIENT_IDS"].split(",") if client_id.strip()
    )
    if not client_ids:
        invalid.add("SUBMISSION_OIDC_CLIENT_IDS")
    if invalid:
        return None, sorted(invalid)
    return TokenVerifier(
        issuer=issuer, audience=values["SUBMISSION_OIDC_AUDIENCE"], client_ids=client_ids,
        # Keys are fetched on first use, so a provider outage doesn't affect startup.
        keys=jwt.PyJWKClient(jwks_url, timeout=5, headers={"User-Agent": "centerpoint-stickers"}),
    ), []


def is_jwt(credential):
    """Tell a signed JWT from an invite, which never contains dots."""
    return credential.count(".") == 2


def find_creator(db, account_key):
    return db.execute(
        """SELECT c.id, c.banned FROM submitter_accounts a
           JOIN creators c ON c.id = a.creator_id WHERE a.digest = ?""",
        (account_key,),
    ).fetchone()


def add_creator(db, account_key):
    """Create a creator with a random public label that reveals nothing about the account."""
    name = uuid4().hex
    creator_id = f"account-{name}"
    db.execute("INSERT INTO creators (id, publisher) VALUES (?, ?)", (creator_id, f"Contributor {name[:12]}"))
    db.execute("INSERT INTO submitter_accounts (digest, creator_id) VALUES (?, ?)", (account_key, creator_id))
    return creator_id
