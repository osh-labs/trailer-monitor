"""Contract tests for the read paths: the shapes that the dashboard relies on.

Run: python3 -m unittest tests.test_cloud_api_read
"""
import json
import os
import tempfile
import unittest
from unittest import mock
from wsgiref.util import setup_testing_defaults

from cloud import api_read, auth, db, ingest, query, web
from telemetry import messages

VECTORS = os.path.join(os.path.dirname(messages.__file__), "vectors")
LABEL = "demo1"
VIEWER = "viewer@example.com"
T = 1800033660  # time of the golden records


class HeaderVerifier:
    """Takes the address straight from the login header."""

    def email(self, headers):
        return headers[auth.HEADER]


class ApiReadTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.ingest = ingest.Ingest(self.conn, LABEL)
        self.now_s = T
        self.routes = api_read.routes(self.conn, LABEL, lambda: self.now_s, self.ingest,
                                      lambda: ["broker_down"])
        with tempfile.TemporaryDirectory() as folder:
            self.app = web.App(self.routes, auth.Gate(HeaderVerifier(), []), folder)

    def fill(self):
        for kind in ("status", "live", "minute", "event", "config"):
            with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
                self.ingest.handle(messages.topic(LABEL, kind), json.load(f)["text"], False, T)
        with db.write(self.conn):
            self.conn.execute(
                "INSERT INTO alarm (label, name, origin, level, raised_s) "
                "VALUES (?, 'trailer_offline', 'cloud', 'warning', ?)", (LABEL, T))
            self.conn.execute("INSERT INTO request (request, label, kind, body) "
                              "VALUES (1, ?, 'in_live', '{}')", (LABEL,))

    def get(self, path, query_text=""):
        environ = {"REQUEST_METHOD": "GET", "PATH_INFO": path, "QUERY_STRING": query_text,
                   "HTTP_CF_ACCESS_JWT_ASSERTION": VIEWER}
        setup_testing_defaults(environ)
        statuses = []
        chunks = self.app(environ, lambda status, headers: statuses.append(int(status[:3])))
        return statuses[0], json.loads(b"".join(chunks))

    def good(self, path, query_text=""):
        status, answer = self.get(path, query_text)
        self.assertEqual(status, 200, answer)
        return answer

    def test_routes(self):
        self.assertEqual([r[:3] for r in self.routes], [
            ("GET", "/api/" + name, "view") for name in (
                "me", "now", "trend", "alarms", "events", "health", "config", "requests")])

    def test_empty_database(self):
        for path in ("me", "now", "alarms", "events", "health", "config", "requests"):
            self.good("/api/" + path)
        self.good("/api/trend", "range=24h&fields=load_a")

    def test_me(self):
        self.assertEqual(self.good("/api/me"),
                         {"email": VIEWER, "role": "view", "notices": ["broker_down"]})

    def test_now(self):
        self.fill()
        out = self.good("/api/now")
        self.assertEqual(set(out), {"now_s", "link", "mode", "status", "status_age_s", "live",
                                    "alarms", "requests_open"})
        self.assertEqual(out["link"], {"last_seen_s": T, "age_s": 0, "offline": True})
        self.assertEqual(out["status"]["shunt"]["soc_pct"], 87.3)
        self.assertEqual(out["live"]["soc_pct"], 87.3)
        self.assertEqual(set(out["alarms"][0]), {
            "id", "name", "origin", "level", "raised_s", "value", "threshold", "fault_code",
            "opened_by", "cleared_s", "cleared_by", "history", "ack_s", "ack_by", "ack_via",
            "push_state", "push_sent_s", "push_count", "push_note", "unit", "decimals"})
        self.assertEqual(out["requests_open"][0]["request"], 1)
        self.now_s = T + 16
        self.assertIsNone(self.good("/api/now")["live"])

    def test_trend(self):
        self.fill()
        out = self.good("/api/trend", "range=24h&fields=load_a,soc_pct")
        self.assertEqual(set(out), {"bucket_s", "t", "fields"})
        self.assertEqual((out["bucket_s"], len(out["t"]), out["t"][-1]), (60, 1440, T))
        load, soc = out["fields"]["load_a"], out["fields"]["soc_pct"]
        self.assertEqual(set(load), {"unit", "decimals", "avg", "min", "max"})
        self.assertEqual(set(soc), {"unit", "decimals", "last"})
        self.assertEqual((load["avg"][-1], soc["last"][-2:]), (7000, [None, 873]))

    def test_lists(self):
        self.fill()
        self.assertEqual(len(self.good("/api/alarms", "state=all&limit=5")["alarms"]), 1)
        self.assertEqual(self.good("/api/alarms", "before=1")["alarms"], [])
        event, = self.good("/api/events", "limit=5")["events"]
        self.assertEqual(set(event), {
            "counter_id", "boot", "seq", "time_s", "placed", "time_uncertain", "uptime_s",
            "event_name", "source", "late", "received_s", "body", "unit", "decimals"})
        self.assertEqual(self.good("/api/events", "before_s=%d" % T)["events"], [])
        self.assertEqual(len(self.good("/api/requests", "limit=999999")["requests"]), 1)

    def test_health(self):
        self.fill()
        out = self.good("/api/health")
        self.assertEqual(set(out), {
            "now_s", "minute_time_s", "minute_age_s", "status_age_s", "devices", "plc", "system",
            "boot", "boot_seen_s", "uptime_s", "last_24h"})
        self.assertEqual(set(out["devices"]), {"shunt", "orion", "solar"})
        self.assertEqual(out["last_24h"], {"rows": {"minute": 1, "event": 1}, "rejects": {},
                                           "missing_seq": 0})

    def test_config(self):
        self.fill()
        out = self.good("/api/config")
        self.assertEqual(set(out), {"config", "config_received_s", "alarms", "modes"})
        self.assertEqual(len(out["alarms"]), 19)
        self.assertEqual(out["config"]["revision"], 3)

    def test_bad_arguments(self):
        for path, text in (("trend", ""), ("trend", "range=24h"), ("trend", "fields=load_a"),
                           ("trend", "range=1h&fields=load_a"),
                           ("trend", "range=24h&fields=other"),
                           ("trend", "range=24h&fields=load_a,"),
                           ("alarms", "state=closed"), ("alarms", "limit=0"),
                           ("alarms", "limit=-1"), ("alarms", "before=x"),
                           ("events", "limit=x"), ("events", "before_s=1.5"),
                           ("requests", "limit=")):
            self.assertEqual(self.get("/api/" + path, text), (400, {"error": "bad_request"}),
                             (path, text))

    def test_other_error_is_not_the_callers(self):
        with mock.patch.object(query, "health", side_effect=ValueError("private")), \
                self.assertLogs("cloud.web", "ERROR"):
            self.assertEqual(self.get("/api/health"), (500, {"error": "internal"}))


if __name__ == "__main__":
    unittest.main()
