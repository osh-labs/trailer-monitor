"""Contract tests for the web core. Run: python3 -m unittest tests.test_cloud_web"""
import io
import json
import os
import tempfile
import unittest
import warnings
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from cloud import auth, web

HOST = "trailer.example.com"
VIEWER, OWNER = "viewer@example.com", "owner@example.com"
SAFE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class HeaderVerifier:
    """Takes the address straight from the login header."""

    def email(self, headers):
        if not headers.get(auth.HEADER):
            raise auth.Denied("no_login")
        return headers[auth.HEADER]


class Answer:
    def __init__(self, status, headers, data):
        self.status, self.headers, self.data = status, headers, data

    @property
    def json(self):
        return json.loads(self.data)


class WebTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = os.path.join(folder.name, "web")
        os.makedirs(os.path.join(self.dir, "part"))
        os.mkdir(os.path.join(folder.name, "cloud"))
        self.write("../cloud/db.py", "outside")
        self.write("index.html", "<p>start</p>")
        self.write("app.js", "let a;")
        self.write("part/style.css", "p {}")
        self.write(".hidden", "hidden")
        os.symlink(os.path.join(folder.name, "cloud", "db.py"),
                   os.path.join(self.dir, "link.js"))
        self.calls = []
        self.result = {"ok": True}
        self.app = web.App([
            ("GET", "/api/now", auth.VIEW, self.handler),
            ("POST", "/api/live", auth.VIEW, self.handler),
            ("POST", "/api/mode", auth.CONTROL, self.handler),
            ("GET", "/api/reports/<id>", auth.VIEW, self.handler),
            ("POST", "/api/alarms/<id>/ack", auth.CONTROL, self.handler),
        ], auth.Gate(HeaderVerifier(), [OWNER]), self.dir)

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w") as file:
            file.write(text)

    def handler(self, request):
        self.calls.append(request)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def call(self, method, path, user=VIEWER, query="", data=None, lint=True,
             **changes):
        """Send one request. A change to None removes that variable.

        lint=False leaves out the WSGI check, which refuses a bad length.
        """
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path,
                   "SCRIPT_NAME": "",
                   "QUERY_STRING": query, "HTTP_HOST": HOST,
                   "HTTP_CF_ACCESS_JWT_ASSERTION": user}
        if method == "POST":
            data = b"{}" if data is None else data
            environ.update(CONTENT_TYPE="application/json",
                           CONTENT_LENGTH=str(len(data)),
                           HTTP_X_TM_REQUEST="1")
        environ["wsgi.input"] = io.BytesIO(data or b"")
        environ.update(changes)
        environ = {k: v for k, v in environ.items() if v is not None}
        setup_testing_defaults(environ)
        started = []

        def start_response(status, headers, exc_info=None):
            started.append((int(status[:3]), dict(headers)))

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # unknown methods are meant
            app = validator(self.app) if lint else self.app
            chunks = app(environ, start_response)
            try:
                body = b"".join(chunks)
            finally:
                if lint:
                    chunks.close()
        self.assertEqual(len(started), 1)
        status, headers = started[0]
        for name, value in SAFE_HEADERS.items():
            self.assertEqual(headers.get(name), value)
        if path.startswith("/api/"):
            self.assertEqual(headers["Cache-Control"], "no-store")
        return Answer(status, headers, body)

    def assertError(self, answer, status, word):
        self.assertEqual((answer.status, answer.json),
                         (status, {"error": word}))


class LoginTest(WebTest):
    def test_no_login_is_401_everywhere(self):
        for method, path in (("GET", "/api/now"), ("POST", "/api/mode"),
                             ("GET", "/"), ("GET", "/app.js"),
                             ("GET", "/absent"), ("BREW", "/")):
            with self.subTest(path=path, method=method):
                self.assertError(self.call(method, path, user=None),
                                 401, "no_login")
        self.assertEqual(self.calls, [])

    def test_roles(self):
        self.assertError(self.call("POST", "/api/mode"), 403, "forbidden")
        self.assertError(self.call("POST", "/api/alarms/3/ack"),
                         403, "forbidden")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.call("POST", "/api/live").status, 200)
        self.assertEqual(self.call("POST", "/api/mode", OWNER).status, 200)
        self.assertEqual([(c.email, c.role) for c in self.calls],
                         [(VIEWER, auth.VIEW), (OWNER, auth.CONTROL)])


class RoutingTest(WebTest):
    def test_request_fields(self):
        self.call("GET", "/api/reports/12", query="range=24h&fields=a%2Cb&x=")
        self.assertEqual(self.calls, [web.Request(
            "GET", "/api/reports/12", {"id": 12},
            {"range": "24h", "fields": "a,b", "x": ""}, {},
            VIEWER, auth.VIEW)])

    def test_body(self):
        self.call("POST", "/api/mode", OWNER, data=b'{"mode": "a", "n": 1.5}',
                  CONTENT_TYPE="Application/JSON; charset=utf-8")
        self.assertEqual(self.calls[0].body, {"mode": "a", "n": 1.5})

    def test_id_is_digits_only(self):
        for part in ("", "x", "-1", "1x", "1\n", "\u00b2", "1/2", "9" * 19):
            with self.subTest(part=part):
                self.assertError(self.call("GET", "/api/reports/" + part),
                                 404, "not_found")
        self.assertEqual(self.calls, [])

    def test_too_many_query_fields(self):
        self.assertError(self.call("GET", "/api/now", query="a=1&" * 60),
                         400, "bad_request")

    def test_handler_status(self):
        self.result = (202, {"id": 4})
        answer = self.call("GET", "/api/now")
        self.assertEqual((answer.status, answer.json), (202, {"id": 4}))

    def test_error_gives_status_and_word(self):
        self.result = web.Error(409, "conflict")
        self.assertError(self.call("GET", "/api/now"), 409, "conflict")
        self.result = web.Error(422, "bad_value", {"problems": ["a"]})
        answer = self.call("GET", "/api/now")
        self.assertEqual((answer.status, answer.json),
                         (422, {"error": "bad_value", "problems": ["a"]}))

    def test_failure_shows_no_exception_text(self):
        for result in (RuntimeError("private words"), ["private words"],
                       {"private words": float("nan")}):
            with self.subTest(result=result):
                self.result = result
                with self.assertLogs("cloud.web", "ERROR") as logs:
                    answer = self.call("GET", "/api/now")
                self.assertError(answer, 500, "internal")
                self.assertNotIn("private words", "".join(logs.output))

    def test_other_methods(self):
        for method in ("PUT", "DELETE", "OPTIONS", "BREW"):
            for path in ("/", "/api/now"):
                with self.subTest(method=method, path=path):
                    self.assertError(self.call(method, path),
                                     404, "not_found")
        self.assertError(self.call("GET", "/api/live"), 404, "not_found")
        self.assertError(self.call("POST", "/"), 404, "not_found")

    def test_head(self):
        for path in ("/", "/api/now", "/absent"):
            with self.subTest(path=path):
                full, head = self.call("GET", path), self.call("HEAD", path)
                self.assertEqual((head.status, head.headers, head.data),
                                 (full.status, full.headers, b""))

    def test_bad_routes_are_refused(self):
        for route in (("PUT", "/api/a", auth.VIEW, self.handler),
                      ("GET", "/a", auth.VIEW, self.handler),
                      ("GET", "/api/a", "other", self.handler)):
            with self.subTest(route=route[:3]), \
                    self.assertRaises(ValueError):
                web.App([route], None, self.dir)


class PostTest(WebTest):
    def refused(self, status=400, word="bad_request", **changes):
        self.assertError(self.call("POST", "/api/live", **changes),
                         status, word)
        self.assertEqual(self.calls, [])

    def test_request_header(self):
        self.refused(HTTP_X_TM_REQUEST=None)
        self.refused(HTTP_X_TM_REQUEST="0")

    def test_content_type(self):
        for kind in (None, "text/plain", "application/x-www-form-urlencoded",
                     "text/plain; application/json"):
            with self.subTest(kind=kind):
                self.refused(CONTENT_TYPE=kind)

    def test_size(self):
        frame = len(b'{"a":""}')
        self.refused(data=b'{"a":"%s"}' % (b"x" * (16384 - frame + 1)))
        answer = self.call("POST", "/api/live",
                           data=b'{"a":"%s"}' % (b"x" * (16384 - frame)))
        self.assertEqual(answer.status, 200)

    def test_length(self):
        for length in (None, "", "-1", "+2", "x", "3", "9" * 5000):
            with self.subTest(length=length):
                self.refused(CONTENT_LENGTH=length, lint=False)

    def test_not_an_object(self):
        for data in (b"", b"[]", b"1", b"null", b'"a"', b"{", b"\xff\xfe",
                     b'{"a": NaN}', b'{"a": -Infinity}', b'{"a": 1e999}',
                     b"[" * 16000):
            with self.subTest(data=data[:20]):
                self.refused(data=data)

    def test_origin(self):
        for origin in ("https://other.example.com", "null", "", HOST,
                       "https://%s.example.com" % HOST,
                       "https://%s:444" % HOST, "https://[",
                       "https://%s@other.example.com" % HOST):
            with self.subTest(origin=origin):
                self.refused(403, "forbidden", HTTP_ORIGIN=origin)
        answer = self.call("POST", "/api/live",
                           HTTP_ORIGIN="https://" + HOST)
        self.assertEqual(answer.status, 200)


class StaticTest(WebTest):
    def test_files(self):
        for path, kind, data in (
                ("/", "text/html", b"<p>start</p>"),
                ("/index.html", "text/html", b"<p>start</p>"),
                ("/app.js", "text/javascript", b"let a;"),
                ("/part/style.css", "text/css", b"p {}")):
            with self.subTest(path=path):
                answer = self.call("GET", path)
                self.assertEqual((answer.status, answer.data), (200, data))
                self.assertEqual(
                    answer.headers["Content-Type"].split(";")[0], kind)

    def test_paths_outside_the_list(self):
        self.write("late.js", "late")
        for path in ("/../cloud/db.py", "/%2e%2e/cloud/db.py",
                     "/..%2fcloud%2fdb.py", "/part/../app.js", "//app.js",
                     "/part", "/part/", "/late.js", "/.hidden", "/link.js",
                     "/app.js\0", "/..\\cloud\\db.py"):
            with self.subTest(path=path):
                self.assertError(self.call("GET", path), 404, "not_found")


class ServeTest(WebTest):
    def test_refuses_other_hosts(self):
        for host in ("0.0.0.0", "", "::", "192.0.2.1", "example.com"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                web.serve(self.app, host, 0)


if __name__ == "__main__":
    unittest.main()
