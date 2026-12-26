"""The Cloudflare Access login check, and the role of each user.

Cloudflare signs a statement about the user and sends it in one header of each
request. Access checks that statement; Gate turns the address in it into a
role. Every refusal is a Denied with one word, and never says why: the reason
could hold the team name.

The clock is always the owner's. It must be the real time, not the data time
of a demonstration, or old logins would pass.
"""
import json
import re
import threading
import urllib.request
from typing import NamedTuple

import jwt
from jwt.algorithms import RSAAlgorithm

HEADER = "cf-access-jwt-assertion"
VIEW, CONTROL = "view", "control"

ALGORITHM = "RS256"  # never taken from the login itself
LEEWAY_S = 30
KEEP_S = 3600        # Cloudflare keeps the previous key valid for 7 days
FETCH_GAP_S = 60     # between any two fetches, failed ones included
FETCH_LIMIT_S = 5
FETCH_MAX_BYTES = 1 << 20


class Denied(Exception):
    """A refused request. `word` is no_login or forbidden."""

    def __init__(self, word):
        super().__init__(word)
        self.word = word


class Identity(NamedTuple):
    email: str
    role: str


def _lower(address):
    # Outside ASCII, lower() can turn one address into another: the Kelvin
    # sign becomes a plain k.
    address = address.strip()
    return address.lower() if address.isascii() else address


def _fetch(url):
    with urllib.request.urlopen(url, timeout=FETCH_LIMIT_S) as answer:
        return answer.read(FETCH_MAX_BYTES).decode("utf-8")


def _read_keys(text):
    """The RSA signing keys of a key set, by key ID. Others are left out."""
    keys = {}
    for item in json.loads(text)["keys"]:
        if item.get("kty") != "RSA" or not isinstance(item.get("kid"), str):
            continue
        try:
            keys[item["kid"]] = RSAAlgorithm.from_jwk(item)
        except (jwt.PyJWTError, ValueError):
            continue
    return keys


class Access:
    """Checks the login that Cloudflare Access adds to each request."""

    def __init__(self, team, aud, fetch=None, clock=None):
        if not re.fullmatch(r"[A-Za-z0-9-]+", team or ""):
            raise ValueError("the Access team must be a plain name")
        if not aud:
            raise ValueError("the Access audience is missing")
        if clock is None:
            raise ValueError("a clock is required")
        self._issuer = "https://%s.cloudflareaccess.com" % team
        self._url = self._issuer + "/cdn-cgi/access/certs"
        self._aud = aud
        self._fetch = fetch or _fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._keys = {}
        self._keys_s = None   # when the keys were read
        self._tried_s = None  # when a fetch was last tried

    def email(self, headers):
        try:
            address = self._check(headers.get(HEADER))
        except Exception:  # whatever a hostile header causes is a refusal
            address = None
        # Raised here, not above, so that it does not carry the cause.
        if address is None:
            raise Denied("no_login")
        return address

    def _check(self, login):
        if not login:
            return None
        now_s = self._clock()
        key = self._key(jwt.get_unverified_header(login).get("kid"), now_s)
        if key is None:
            return None
        # PyJWT would read the wall clock for the times; they are checked below.
        claims = jwt.decode(
            login, key, algorithms=[ALGORITHM],
            audience=self._aud, issuer=self._issuer,
            options={"require": ["exp", "aud", "iss"], "verify_exp": False,
                     "verify_nbf": False, "verify_iat": False})
        if now_s > claims["exp"] + LEEWAY_S:
            return None
        if now_s < claims.get("nbf", now_s) - LEEWAY_S:
            return None
        return _lower(claims["email"]) or None

    def _key(self, key_id, now_s):
        with self._lock:
            if not self._within(self._keys_s, KEEP_S, now_s):
                self._keys = {}
            if (key_id not in self._keys
                    and not self._within(self._tried_s, FETCH_GAP_S, now_s)):
                self._tried_s = now_s
                self._refresh(now_s)
            return self._keys.get(key_id)

    def _refresh(self, now_s):
        """Replace the keys. A failed fetch keeps those that are still fresh."""
        try:
            keys = _read_keys(self._fetch(self._url))
        except Exception:
            return
        if keys:
            self._keys, self._keys_s = keys, now_s

    @staticmethod
    def _within(since_s, limit_s, now_s):
        # A clock that was set back must not keep keys, or block a fetch.
        return since_s is not None and 0 <= now_s - since_s < limit_s


class Dev:
    """No check: every request is the given address. For development only."""

    def __init__(self, email):
        self._email = email

    def email(self, headers):
        return self._email


class Gate:
    """Says who sent a request, and what that user may do."""

    def __init__(self, verifier, control_emails):
        self._verifier = verifier
        self._control = frozenset(_lower(e) for e in control_emails)

    @property
    def dev(self):
        return isinstance(self._verifier, Dev)

    def identify(self, headers):
        email = _lower(self._verifier.email(headers))
        return Identity(email, CONTROL if email in self._control else VIEW)

    def require(self, identity, role):
        if role != VIEW and identity.role != CONTROL:
            raise Denied("forbidden")
