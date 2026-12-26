"""Contract tests for the report and energy paths.

Run: python3 -m unittest tests.test_cloud_api_reports
"""
import io
import json
import tempfile
import unittest
from wsgiref.util import setup_testing_defaults

from cloud import api_reports, auth, db, web

LABEL = "demo1"
VIEWER, OWNER = "viewer@example.com", "owner@example.com"
T = 1_800_000_000


class HeaderVerifier:
    """Takes the address straight from the login header."""

    def email(self, headers):
        return headers[auth.HEADER]


class ApiReportsTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.now_s = T
        with tempfile.TemporaryDirectory() as folder:
            self.app = web.App(api_reports.routes(self.conn, LABEL, lambda: self.now_s),
                               auth.Gate(HeaderVerifier(), [OWNER]), folder)
        with db.write(self.conn):
            self.conn.executemany(
                "INSERT INTO totals (label, time_s, reset_count, solar_wh, orion_wh, load_wh) "
                "VALUES (?, ?, 0, ?, ?, ?)",
                [(LABEL, T, 10, 20, 30), (LABEL, T + 600, 11, 22, 60)])

    def call(self, method, path, body=None, user=OWNER, query=""):
        data = json.dumps(body or {}).encode()
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "HTTP_CF_ACCESS_JWT_ASSERTION": user, "CONTENT_TYPE": "application/json",
                   "CONTENT_LENGTH": str(len(data)), "HTTP_X_TM_REQUEST": "1",
                   "wsgi.input": io.BytesIO(data)}
        setup_testing_defaults(environ)
        statuses = []
        chunks = self.app(environ, lambda status, headers: statuses.append(int(status[:3])))
        return statuses[0], json.loads(b"".join(chunks))

    def test_report_from_start_to_summary(self):
        status, answer = self.call("POST", "/api/reports", {"name": "Show"})
        self.assertEqual((status, list(answer)), (200, ["id"]))
        path = "/api/reports/%d" % answer["id"]
        self.assertEqual(self.call("POST", "/api/reports", {"name": "Other"}),
                         (409, {"error": "conflict"}))
        self.now_s = T + 600
        self.assertEqual(self.call("POST", path + "/stop"), (200, answer))
        self.assertEqual(self.call("POST", path + "/stop"), (409, {"error": "conflict"}))
        self.assertEqual(self.call("GET", "/api/reports", user=VIEWER), (200, {"reports": [
            {"id": answer["id"], "name": "Show", "start_s": T, "stop_s": T + 600,
             "started_by": OWNER, "stopped_by": OWNER}]}))
        status, out = self.call("GET", path, user=VIEWER)
        self.assertEqual(status, 200)
        self.assertEqual(set(out), {
            "id", "name", "start_s", "stop_s", "started_by", "stopped_by", "open", "duration_s",
            "load_wh", "solar_wh", "orion_wh", "estimated", "load_a_avg", "load_a_peak",
            "load_w_avg", "soc_start", "soc_end", "minutes_present", "minutes_expected",
            "decimals"})
        self.assertEqual((out["load_wh"], out["load_w_avg"], out["estimated"]), (30, 180, False))
        self.assertEqual(out["decimals"], {
            "solar_wh": 0, "orion_wh": 0, "load_wh": 0, "load_w_avg": 0, "load_a_avg": 2,
            "load_a_peak": 2, "soc_start": 1, "soc_end": 1})

    def test_start_and_stop_need_control(self):
        _, answer = self.call("POST", "/api/reports", {"name": "Show"})
        for path in ("/api/reports", "/api/reports/%d/stop" % answer["id"]):
            self.assertEqual(self.call("POST", path, {"name": "x"}, user=VIEWER),
                             (403, {"error": "forbidden"}))
        _, out = self.call("GET", "/api/reports/%d" % answer["id"], user=VIEWER)
        self.assertTrue(out["open"])

    def test_bad_name(self):
        for body in ({}, {"name": ""}, {"name": 5}, {"name": "x" * 81}):
            self.assertEqual(self.call("POST", "/api/reports", body),
                             (422, {"error": "bad_name"}))
        self.assertEqual(self.call("POST", "/api/reports", {"name": "x" * 80})[0], 200)

    def test_unknown_report(self):
        for method, path in (("GET", "/api/reports/9"), ("POST", "/api/reports/9/stop")):
            self.assertEqual(self.call(method, path), (404, {"error": "not_found"}))

    def test_energy(self):
        self.now_s = T + 600
        status, out = self.call("GET", "/api/energy", user=VIEWER, query="days=2&tz_min=-300")
        self.assertEqual((status, len(out["days"])), (200, 2))
        self.assertEqual(out["days"][1], {
            "day": "2027-01-15", "start_s": T - 3 * 3600, "solar_wh": 1, "orion_wh": 2,
            "load_wh": 30, "estimated": True})  # no total before the local midnight
        self.assertEqual(out["decimals"], {"solar_wh": 0, "orion_wh": 0, "load_wh": 0})

    def test_energy_query(self):
        self.assertEqual(len(self.call("GET", "/api/energy")[1]["days"]), 30)
        self.assertEqual(len(self.call("GET", "/api/energy", query="days=999")[1]["days"]), 366)
        for query in ("days=0", "days=x", "days=", "tz_min=1.5", "tz_min=9999"):
            self.assertEqual(self.call("GET", "/api/energy", query=query),
                             (400, {"error": "bad_request"}))


if __name__ == "__main__":
    unittest.main()
