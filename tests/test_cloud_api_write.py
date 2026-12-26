"""Contract tests for the paths that write.

Run: python3 -m unittest tests.test_cloud_api_write
"""
import io
import json
import tempfile
import unittest
from wsgiref.util import setup_testing_defaults

from cloud import api_write, auth, db, web
from cloud.outbound import Outbound
from telemetry import messages

LABEL = "demo1"
VIEWER, OWNER = "viewer@example.com", "owner@example.com"
T = 1_800_000_000
GOOD = {"thresholds": {"battery_low": {"raise": 35.0, "delay_s": 60}}}


class HeaderVerifier:
    """Takes the address straight from the login header."""

    def email(self, headers):
        return headers[auth.HEADER]


class ApiWriteTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.sent = []
        outbound = Outbound(self.conn, LABEL, lambda *message: not self.sent.append(message))
        with tempfile.TemporaryDirectory() as folder:
            self.app = web.App(api_write.routes(self.conn, LABEL, lambda: T, outbound),
                               auth.Gate(HeaderVerifier(), [OWNER]), folder)

    def call(self, path, body=None, user=OWNER):
        data = (body if isinstance(body, str) else json.dumps(body or {})).encode()
        environ = {"REQUEST_METHOD": "POST", "PATH_INFO": path,
                   "HTTP_CF_ACCESS_JWT_ASSERTION": user, "CONTENT_TYPE": "application/json",
                   "CONTENT_LENGTH": str(len(data)), "HTTP_X_TM_REQUEST": "1",
                   "wsgi.input": io.BytesIO(data)}
        setup_testing_defaults(environ)
        statuses = []
        chunks = self.app(environ, lambda status, headers: statuses.append(int(status[:3])))
        return statuses[0], json.loads(b"".join(chunks))

    def alarm(self, label=LABEL):
        with db.write(self.conn):
            return self.conn.execute(
                "INSERT INTO alarm (label, name, raised_s) VALUES (?, 'battery_low', ?)",
                (label, T)).lastrowid

    def test_requests_hold_the_user(self):
        self.assertEqual(self.call("/api/live", user=VIEWER), (200, {"request": T}))
        self.assertEqual(self.call("/api/live"), (200, {"request": T}))
        self.assertEqual(self.call("/api/mode", {"mode": "storage"}), (200, {"request": T + 1}))
        self.assertEqual(self.call("/api/thresholds", GOOD), (200, {"request": T + 2}))
        self.assertEqual([tuple(r) for r in self.conn.execute(
            'SELECT kind, "by" FROM request ORDER BY request')],
            [("in_live", VIEWER), ("in_mode", OWNER), ("in_thresholds", OWNER)])
        self.assertEqual([topic for topic, _ in self.sent],
                         [messages.topic(LABEL, k) for k in ("in_live", "in_mode",
                                                             "in_thresholds")])
        for topic, text in self.sent:
            self.assertTrue(topic.startswith("tm/%s/in/" % LABEL))
            kind = json.loads(text)["message"]
            record = messages.parse(kind, text)
            self.assertEqual(messages.check(kind, record), [])
            self.assertEqual(messages.build(kind, record), text)
        self.assertIn('"raise":35.0', self.sent[-1][1])

    def test_viewer_cannot_control(self):
        alarm = self.alarm()
        for path, body in (("/api/mode", {"mode": "storage"}), ("/api/thresholds", GOOD),
                           ("/api/alarms/%d/ack" % alarm, {})):
            with self.subTest(path):
                self.assertEqual(self.call(path, body, VIEWER), (403, {"error": "forbidden"}))
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.conn.execute("SELECT ack_s FROM alarm").fetchone()[0])

    def test_refused_mode(self):
        for mode in ("bypass", "party", 1, None, ["storage"]):
            with self.subTest(mode):
                self.assertEqual(self.call("/api/mode", {"mode": mode}),
                                 (422, {"error": "not_allowed"}))
        self.assertEqual(self.sent, [])

    def test_refused_thresholds(self):
        for value, problem in (
                ({"battery_low": {"raise": 90}}, "thresholds.battery_low.raise: out of range"),
                ({"battery_low": {"raise": "x"}}, "thresholds.battery_low.raise: not an integer"),
                ({"battery_low": {"topic": 1}}, "thresholds.battery_low.topic: unknown name"),
                ({"other": {"raise": 1}}, "thresholds.other: not a settable alarm"),
                (7, "thresholds: not an object")):
            with self.subTest(problem):
                self.assertEqual(self.call("/api/thresholds", {"thresholds": value}),
                                 (422, {"error": "bad_thresholds", "problems": [problem]}))
        self.assertEqual(self.sent, [])

    def test_wrong_names_in_the_body(self):
        for path, body in (("/api/mode", {}), ("/api/thresholds", {}),
                           ("/api/mode", {"mode": "storage", "topic": "x"}),
                           ("/api/thresholds", dict(GOOD, request=1))):
            with self.subTest(path=path, body=body):
                self.assertEqual(self.call(path, body), (400, {"error": "bad_request"}))
        self.assertEqual(self.sent, [])

    def test_deeply_nested_thresholds(self):
        for depth in (500, 950, 7000):
            with self.subTest(depth):
                body = '{"thresholds": {"battery_low": %s%s}}' % ("[" * depth, "]" * depth)
                self.assertIn(self.call("/api/thresholds", body)[0], (400, 422))
        self.assertEqual(self.sent, [])

    def test_acknowledge(self):
        path = "/api/alarms/%d/ack" % self.alarm()
        self.assertEqual(self.call(path), (200, {"acked": True}))
        self.assertEqual(self.call(path), (200, {"acked": False}))
        self.assertEqual(tuple(self.conn.execute(
            "SELECT ack_s, ack_by, ack_via FROM alarm").fetchone()), (T, OWNER, "dashboard"))
        for unknown in (999, self.alarm("demo2")):
            self.assertEqual(self.call("/api/alarms/%d/ack" % unknown),
                             (404, {"error": "not_found"}))

    def test_no_other_path_writes(self):
        for path in ("/api/command", "/api/in/command", "/api/mode/x", "/api/alarms/x/ack"):
            self.assertEqual(self.call(path), (404, {"error": "not_found"}))
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
