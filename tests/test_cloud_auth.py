"""Contract tests for the login check. Run: python3 -m unittest tests.test_cloud_auth"""
import base64
import hashlib
import hmac
import json
import traceback
import unittest

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from cloud import auth

NOW = 1800000000
TEAM = "demoteam"
AUD = "demo-audience"
ISSUER = "https://demoteam.cloudflareaccess.com"
USER = "user@example.com"


def new_pair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


ONE, TWO = new_pair(), new_pair()


def key_set(**pairs):
    items = []
    for kid, pair in pairs.items():
        item = json.loads(RSAAlgorithm.to_jwk(pair.public_key()))
        item.update(kid=kid, alg="RS256", use="sig")
        items.append(item)
    return json.dumps({"keys": items})


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def claims(**changes):
    out = {"aud": [AUD], "iss": ISSUER, "email": USER, "type": "app",
           "iat": NOW - 60, "nbf": NOW - 60, "exp": NOW + 600}
    out.update(changes)
    return {k: v for k, v in out.items() if v is not None}


def login(pair=ONE, kid="one", **changes):
    return jwt.encode(claims(**changes), pair, algorithm="RS256",
                      headers={"kid": kid})


class Rig:
    """An Access with a stepped clock and a key server in memory."""

    def __init__(self):
        self.now = NOW
        self.urls = []
        self.text = key_set(one=ONE)
        self.error = None
        self.access = auth.Access(TEAM, AUD, self.fetch, lambda: self.now)

    def fetch(self, url):
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.text

    def email(self, value):
        return self.access.email({"cf-access-jwt-assertion": value})


class Base(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()

    def refused(self, value):
        with self.assertRaises(auth.Denied) as caught:
            self.rig.email(value)
        self.assertEqual(caught.exception.word, "no_login")
        return caught.exception


class LoginTest(Base):
    def test_good_login(self):
        self.assertEqual(self.rig.email(login()), USER)
        self.assertEqual(self.rig.urls, [ISSUER + "/cdn-cgi/access/certs"])

    def test_address_is_lower_case(self):
        self.assertEqual(self.rig.email(login(email="User@Example.com")), USER)

    def test_no_header(self):
        with self.assertRaises(auth.Denied) as caught:
            self.rig.access.email({})
        self.assertEqual(caught.exception.word, "no_login")
        self.refused("")
        self.assertEqual(self.rig.urls, [])

    def test_not_a_login(self):
        for value in ("x", "a.b.c", "...", "\u00e9.\u00e9.\u00e9"):
            with self.subTest(value=value):
                self.refused(value)

    def test_wrong_claims(self):
        self.rig.email(login())
        for changes in ({"aud": ["other"]}, {"aud": None}, {"aud": []},
                        {"iss": "https://other.cloudflareaccess.com"},
                        {"iss": None}, {"exp": None}, {"exp": "soon"},
                        {"email": None}, {"email": ""}, {"email": " "},
                        {"email": 5}, {"email": [USER]}):
            with self.subTest(changes=changes):
                self.refused(login(**changes))

    def test_expiry_allows_30_s(self):
        self.assertEqual(self.rig.email(login(exp=NOW - 30)), USER)
        self.refused(login(exp=NOW - 31))

    def test_not_before_allows_30_s(self):
        self.assertEqual(self.rig.email(login(nbf=NOW + 30)), USER)
        self.refused(login(nbf=NOW + 31))
        self.assertEqual(self.rig.email(login(nbf=None)), USER)

    def test_signed_by_another_key(self):
        self.refused(login(TWO))

    def test_changed_after_signing(self):
        head, _, signature = login().split(".")
        body = b64(json.dumps(claims(email="other@example.com")).encode())
        self.refused(".".join((head, body, signature)))

    def test_algorithm_none(self):
        self.rig.email(login())
        self.refused(jwt.encode(claims(), None, algorithm="none",
                                headers={"kid": "one"}))

    def test_hs256_with_the_public_key(self):
        # Built by hand: PyJWT refuses to sign with a PEM as the shared value.
        self.rig.email(login())
        pem = ONE.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo)
        head = b64(json.dumps({"alg": "HS256", "typ": "JWT",
                               "kid": "one"}).encode())
        signed = head + "." + b64(json.dumps(claims()).encode())
        mac = hmac.new(pem, signed.encode(), hashlib.sha256).digest()
        self.refused(signed + "." + b64(mac))

    def test_settings_must_be_complete(self):
        for args in ((None, AUD), ("", AUD), ("a.example.com/", AUD),
                     (TEAM, None), (TEAM, "")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                auth.Access(*args, fetch=self.rig.fetch, clock=lambda: NOW)
        with self.assertRaises(ValueError):
            auth.Access(TEAM, AUD)


class KeysTest(Base):
    def test_kept_for_an_hour(self):
        value = login(exp=NOW + 9000)
        for step in (0, 1, 61, 3599):
            self.rig.now = NOW + step
            self.rig.email(value)
        self.assertEqual(len(self.rig.urls), 1)
        self.rig.now = NOW + 3600
        self.rig.email(value)
        self.assertEqual(len(self.rig.urls), 2)

    def test_removed_key_ends_within_the_hour(self):
        value = login(exp=NOW + 9000)
        self.rig.email(value)
        self.rig.text = key_set(two=TWO)
        self.rig.now = NOW + 3600
        self.refused(value)

    def test_unknown_key_fetches_once_per_minute(self):
        self.rig.email(login())
        self.rig.now = NOW + 60
        for step in (60, 61, 119):
            self.rig.now = NOW + step
            self.refused(login(TWO, "two"))
        self.assertEqual(len(self.rig.urls), 2)
        self.rig.text = key_set(one=ONE, two=TWO)
        self.rig.now = NOW + 120
        self.assertEqual(self.rig.email(login(TWO, "two")), USER)
        self.assertEqual(self.rig.email(login()), USER)
        self.assertEqual(len(self.rig.urls), 3)

    def test_failed_fetch(self):
        self.rig.error = OSError("no route to " + ISSUER)
        error = self.refused(login())
        shown = "".join(traceback.format_exception(
            type(error), error, error.__traceback__))
        self.assertNotIn(TEAM, shown + repr(error))
        self.assertIsNone(error.__context__)
        self.rig.error = None
        self.rig.now = NOW + 60
        self.assertEqual(self.rig.email(login()), USER)

    def test_failed_fetch_keeps_fresh_keys(self):
        self.rig.email(login())
        self.rig.error = OSError("down")
        self.rig.now = NOW + 60
        self.refused(login(TWO, "two"))
        self.assertEqual(self.rig.email(login()), USER)

    def test_expired_keys_are_not_used_when_the_fetch_fails(self):
        value = login(exp=NOW + 9000)
        self.rig.email(value)
        self.rig.error = OSError("down")
        self.rig.now = NOW + 3600
        self.refused(value)

    def test_unusable_key_set(self):
        for text in ("", "<html>", "[]", "{}", '{"keys": []}',
                     '{"keys": [{"kid": "one", "kty": "RSA"}]}'):
            with self.subTest(text=text):
                self.rig = Rig()
                self.rig.text = text
                self.refused(login())

    def test_one_bad_entry_does_not_hide_the_others(self):
        keys = json.loads(self.rig.text)
        keys["keys"][:0] = [{"kid": "bad", "kty": "RSA"}, {"kty": "EC"}]
        self.rig.text = json.dumps(keys)
        self.assertEqual(self.rig.email(login()), USER)

    def test_clock_set_back(self):
        self.rig.now = NOW + 500
        self.rig.email(login())
        self.rig.now = NOW
        self.assertEqual(self.rig.email(login()), USER)
        self.assertEqual(len(self.rig.urls), 2)


class GateTest(Base):
    def test_roles(self):
        gate = auth.Gate(self.rig.access, ("Boss@Example.com",))
        for address, role in (("boss@example.com", "control"),
                              ("BOSS@example.COM", "control"),
                              (USER, "view"),
                              ("bo\u017fs@example.com", "view")):
            with self.subTest(address=address):
                who = gate.identify(
                    {"cf-access-jwt-assertion": login(email=address)})
                self.assertEqual(who, auth.Identity(address.lower(), role))
        self.assertFalse(gate.dev)

    def test_look_alike_letter_is_another_address(self):
        gate = auth.Gate(auth.Dev("\u212aim@example.com"), ("kim@example.com",))
        self.assertEqual(gate.identify({}).role, "view")

    def test_no_login_passes_through(self):
        with self.assertRaises(auth.Denied) as caught:
            auth.Gate(self.rig.access, (USER,)).identify({})
        self.assertEqual(caught.exception.word, "no_login")

    def test_require(self):
        gate = auth.Gate(self.rig.access, ())
        view = auth.Identity(USER, "view")
        control = auth.Identity(USER, "control")
        gate.require(view, "view")
        gate.require(control, "view")
        gate.require(control, "control")
        with self.assertRaises(auth.Denied) as caught:
            gate.require(view, "control")
        self.assertEqual(caught.exception.word, "forbidden")

    def test_dev(self):
        gate = auth.Gate(auth.Dev("dev@example.com"), ("dev@example.com",))
        self.assertTrue(gate.dev)
        self.assertEqual(gate.identify({}),
                         auth.Identity("dev@example.com", "control"))


if __name__ == "__main__":
    unittest.main()
