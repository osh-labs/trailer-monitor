"""End-to-end tests: the trailer simulator feeds the whole cloud service.

The real Core stores what a simulated trailer sends, and the requests of the dashboard
reach that trailer. Only the broker, the phone, and the clock are replaced.

Run: python3 -m unittest tests.test_cloud_e2e
"""
import http.client
import io
import json
import os
import tempfile
import threading
import unittest

from cloud import auth, config, db, service, web
from sim import runner, scenario, sinks
from telemetry import messages

DEV = "dev@example.com"
PHONE = {"TM_PUSHOVER_APP": "app-id", "TM_PUSHOVER_USER": "user-id"}
TICK_S = service.TICK_S
OFFLINE = "Trailer: trailer offline (warning)"


def raw(name):
    """The object of a scenario file, for a test that changes it."""
    with open(os.path.join(scenario.DIR, name + ".json"), encoding="utf-8") as file:
        return json.load(file)


class Alert:
    """One message to the phone. `t` is in seconds from the start of the run."""

    def __init__(self, t, form):
        self.t = t
        self.title = form["title"]
        self.priority = form["priority"]
        self.cleared = form["message"].startswith("Cleared")

    def __repr__(self):
        return "%d s: %s, priority %s%s" % (self.t, self.title, self.priority,
                                            ", cleared" if self.cleared else "")


class Cloud(sinks.Sink):
    """A Core as the sink of a simulator run. `at` is {t: callable(cloud)}."""

    def __init__(self, path, start_s, at=None):
        self.start_s = start_s
        self.t = 0
        self.at = dict(at or {})
        self.alerts = []
        self.calls = []  # the address of each call to the alert service
        self.arrived = []  # (t, kind, record)
        self.published = []  # (topic, text) from the cloud to the trailer
        self.bad_ticks = 0
        self._inbox = []
        settings = config.load(dict(PHONE, TM_DEVICE_LABEL="demo1", TM_CLOUD_DB=path))
        self.conn = db.open(path)
        self.core = service.Core(self.conn, settings, self._send, self._phone,
                                 started_s=start_s)
        self.app = self.core.app(auth.Gate(auth.Dev(DEV), [DEV]), self.now)

    def now(self):
        return self.start_s + self.t

    # The sink. The runner publishes the frames of a second, then polls once.

    def publish(self, sim_t, topic, text, qos, retain):
        self.t = sim_t
        kind = topic.split("/")[-1]
        self.arrived.append((sim_t, kind, messages.parse(kind, text)))
        # A broker clears the retain flag for a client that is already connected.
        self.core.handle(topic, text, False, self.now())

    def poll(self):
        if self.t in self.at:
            self.at.pop(self.t)(self)
        if self.t % TICK_S == 0 and not self.core.tick(self.now()):
            self.bad_ticks += 1
        self.t += 1
        out, self._inbox = self._inbox, []
        return out

    def close(self):
        self.core.close()
        self.conn.close()

    # The outside of Core

    def _send(self, topic, text):
        self.published.append((topic, text))
        self._inbox.append((topic, text))
        return True

    def _phone(self, method, url, form):
        self.calls.append(url)
        if url.endswith("/messages.json"):
            self.alerts.append(Alert(self.t, form))
        return 200, {"status": 1, "receipt": "r1", "acknowledged": 0, "expired": 0}

    def ask(self, method, path, body=None):
        """Return the status and the answer of a web request."""
        data = json.dumps(body or {}).encode("utf-8")
        seen = []
        out = b"".join(self.app(
            {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "",
             "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)),
             "HTTP_X_TM_REQUEST": "1", "wsgi.input": io.BytesIO(data)},
            lambda line, headers: seen.append(int(line[:3]))))
        return seen[0], json.loads(out.decode("utf-8"))

    # What the tests look at

    def rows(self, sql, *values):
        return self.conn.execute(sql, values).fetchall()

    def named(self, words):
        """The alerts about one alarm: (raised or repeated, cleared)."""
        mine = [a for a in self.alerts if a.title.startswith("Trailer: %s (" % words)]
        return [a for a in mine if not a.cleared], [a for a in mine if a.cleared]

    def events(self, name, alarm=None):
        """Arrival time, topic, and record of each event of a name."""
        return [(t, kind, r) for t, kind, r in self.arrived
                if r.get("event_name") == name and alarm in (None, r.get("alarm"))]


class Run:
    """One simulator run into a Core, made once for the class, and what every run must meet.

    A class gives SCENARIO, the object of a scenario file, and AT, what the test does and when.
    """
    SCENARIO = None
    AT = {}

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        scn = scenario.parse(cls.SCENARIO)
        cls.start_s = scn.start_utc
        cls.cloud = Cloud(os.path.join(folder.name, "cloud.db"), scn.start_utc, cls.AT)
        cls.addClassCleanup(cls.cloud.close)
        runner.run(scn, cls.cloud)

    def test_nothing_is_rejected_or_lost(self):
        self.assertEqual([tuple(r) for r in self.cloud.rows("SELECT topic, reason FROM reject")],
                         [])
        self.assertEqual((self.cloud.core.failures, self.cloud.bad_ticks), (0, 0))
        self.assertEqual(self.cloud.at, {})  # everything in AT was done

    def test_every_record_of_every_boot_is_stored_once(self):
        newest = {}
        for _, _, record in self.cloud.arrived:
            if "seq" in record:
                newest[record["boot"]] = max(record["seq"], newest.get(record["boot"], 0))
        stored = {}
        for row in self.cloud.rows("SELECT boot, seq FROM minute UNION ALL "
                                   "SELECT boot, seq FROM event"):
            stored.setdefault(row["boot"], []).append(row["seq"])
        self.assertTrue(newest)
        self.assertEqual({boot: sorted(seqs) for boot, seqs in stored.items()},
                         {boot: list(range(1, last + 1)) for boot, last in newest.items()})


class Outage(Run, unittest.TestCase):
    SCENARIO = raw("lte_outage_backfill")
    DOWN, UP, ACK = 3600, 14400, 14700

    def acknowledge(self):
        """Acknowledge solar_lost, which would else be sent again after 1,800 s (P3)."""
        for alarm in self.ask("GET", "/api/now")[1]["alarms"]:
            if alarm["name"] == "solar_lost":
                self.acked = self.ask("POST", "/api/alarms/%d/ack" % alarm["id"])
        self.waiting = [r for _, k, r in self.arrived if k == "status"][-1][
            "system"]["backfill_waiting"]

    AT = {ACK: acknowledge}

    def test_one_offline_alert_and_one_cleared_message(self):
        last = max(t for t, _, _ in self.cloud.arrived if t <= self.DOWN)
        self.assertGreater(last, self.DOWN - 120)
        # Nobody acknowledges the alert, so it is also sent once as an emergency (P3).
        (raised, repeated), (cleared,) = self.cloud.named("trailer offline")
        self.assertEqual((raised.title, raised.priority), (OFFLINE, 0))
        self.assertTrue(900 <= raised.t - last <= 910, raised)
        self.assertEqual((repeated.t - raised.t, repeated.priority), (1800, 2))
        self.assertTrue(self.UP <= cleared.t <= self.UP + TICK_S, cleared)

    def test_no_alert_for_the_alarm_that_came_and_went_in_the_outage(self):
        kinds = {kind for name in ("alarm_raised", "alarm_cleared")
                 for _, kind, _ in self.cloud.events(name, "orion_lost")}
        self.assertEqual(kinds, {"backfill_event"})
        self.assertEqual(self.cloud.named("orion lost"), ([], []))
        row, = self.cloud.rows("SELECT * FROM alarm WHERE name = 'orion_lost'")
        self.assertEqual((row["history"], row["push_state"]), (1, "none"))
        self.assertTrue(self.DOWN < row["raised_s"] - self.start_s
                        < row["cleared_s"] - self.start_s < self.UP)

    def test_one_alert_for_the_alarm_that_is_active_at_the_reconnect(self):
        # The history had arrived before the acknowledgement, and gave no second alert.
        self.assertEqual(self.cloud.waiting, 0)
        self.assertEqual(self.cloud.acked, (200, {"acked": True}))
        (raised,), (cleared,) = self.cloud.named("solar lost")
        self.assertEqual(raised.priority, 0)
        self.assertTrue(self.UP <= raised.t <= self.UP + TICK_S, raised)
        end, = self.cloud.events("alarm_cleared", "solar_lost")
        self.assertTrue(end[0] <= cleared.t <= end[0] + TICK_S, cleared)
        self.assertEqual(len(self.cloud.rows("SELECT 1 FROM alarm WHERE name = 'solar_lost'")), 1)

    def test_duplicates_arrived(self):
        keys = [(r["boot"], r["seq"]) for _, _, r in self.cloud.arrived if "seq" in r]
        self.assertEqual(len(keys) - len(set(keys)), 2)


class Restart(Run, unittest.TestCase):
    # The file has no alarm, so a device is lost before the restart and returns after it.
    SCENARIO = raw("restart")
    SCENARIO["actions"] += [{"at": 3300, "do": "device", "device": "orion", "to": "lost"},
                            {"at": 4500, "do": "device", "device": "orion", "to": "restore"}]
    RESTART = 3630

    def test_an_alarm_across_the_restart_gives_one_alert(self):
        raised_at = [t for t, _, _ in self.cloud.events("alarm_raised", "orion_lost")]
        self.assertLess(raised_at[0], self.RESTART)
        # The new boot starts without the alarm: this is what could give a second alert.
        after = [r for t, k, r in self.cloud.arrived if k == "status" and t >= self.RESTART]
        self.assertEqual((after[0]["boot"], after[0]["alarms"]), (2, {}))
        self.assertTrue(any("orion_lost" in r["alarms"] for r in after))
        (raised,), (cleared,) = self.cloud.named("orion lost")
        self.assertTrue(raised_at[0] <= raised.t <= raised_at[0] + TICK_S, raised)
        self.assertGreater(cleared.t, 4500)
        self.assertEqual(len(self.cloud.alerts), 2, self.cloud.alerts)


class ClockNotSet(Run, unittest.TestCase):
    SCENARIO = raw("clock_not_set")

    def count(self):
        """The rows without a time."""
        return sum(self.rows("SELECT count(*) AS n FROM %s WHERE time_s IS NULL" % table)[0]["n"]
                   for table in ("minute", "event"))

    def before(self):
        self.without_before = ClockNotSet.count(self)

    def after(self):
        self.without_after = ClockNotSet.count(self)

    AT = {1829: before, 1840: after}

    def test_every_row_gets_its_time_when_the_clock_is_set(self):
        self.assertGreater(self.cloud.without_before, 0)
        self.assertEqual(self.cloud.without_after, 0)
        self.assertEqual(ClockNotSet.count(self.cloud), 0)

    def test_the_times_are_right(self):
        # The run has one boot, at its start. So the uptime is the time of the run.
        for table in ("minute", "event"):
            rows = self.cloud.rows("SELECT time_s, uptime_s, placed FROM " + table)
            self.assertTrue(any(r["placed"] for r in rows))
            for row in rows:
                self.assertAlmostEqual(row["time_s"] - self.start_s, row["uptime_s"], delta=1)


class ShoreLoss(Run, unittest.TestCase):
    SCENARIO = raw("shore_loss")

    def test_one_warning_and_no_emergency_if_it_clears_first(self):
        (raised,), (cleared,) = self.cloud.named("shore lost")
        self.assertEqual(raised.priority, 0)
        self.assertTrue(1260 <= raised.t <= 1270, raised)
        self.assertTrue(2400 <= cleared.t <= 2410, cleared)
        # The second loss of shore power is in event mode.
        self.assertEqual(len(self.cloud.alerts), 2, self.cloud.alerts)


class ShoreLossLong(Run, unittest.TestCase):
    # In the file the shore power returns before the 1,800 s are over.
    SCENARIO = dict(raw("shore_loss"), actions=[
        {"at": 1200, "do": "shore", "on": False}, {"at": 3900, "do": "shore", "on": True}])

    def test_one_warning_and_one_emergency_send_after_1800_s(self):
        (warning, emergency), (cleared,) = self.cloud.named("shore lost")
        self.assertEqual((warning.priority, emergency.priority), (0, 2))
        self.assertTrue(1260 <= warning.t <= 1270, warning)
        self.assertTrue(1800 <= emergency.t - warning.t <= 1800 + TICK_S, emergency)
        self.assertTrue(3900 <= cleared.t <= 3910, cleared)
        self.assertEqual(sum(url.endswith("/cancel.json") for url in self.cloud.calls), 1)
        self.assertEqual(len(self.cloud.alerts), 3, self.cloud.alerts)


class EventLoad(Run, unittest.TestCase):
    SCENARIO = raw("event_load")

    def start(self):
        self.report = self.ask("POST", "/api/reports", {"name": "Show"})[1]["id"]

    def ask_mode(self):
        self.mode_answer = self.ask("POST", "/api/mode", {"mode": "emergency"})

    def ask_thresholds(self):
        self.threshold_answer = self.ask("POST", "/api/thresholds", {
            "thresholds": {"battery_low": {"raise": 99.0}}})

    def stop(self):
        self.ask("POST", "/api/reports/%d/stop" % self.report)

    AT = {0: start, 3000: ask_mode, 3100: ask_thresholds, SCENARIO["duration_s"]: stop}

    def test_the_energy_of_the_report(self):
        used = [r["totals"]["load_wh"] for _, k, r in self.cloud.arrived if k == "status"]
        expected = used[-1] - used[0]
        self.assertGreater(expected, 1000)
        code, report = self.cloud.ask("GET", "/api/reports/%d" % self.cloud.report)
        self.assertEqual((code, report["open"], report["duration_s"]),
                         (200, False, self.SCENARIO["duration_s"]))
        self.assertLessEqual(abs(report["load_wh"] - expected) * 100, 2 * expected)

    def test_the_mode_request_is_applied(self):
        code, answer = self.cloud.mode_answer
        self.assertEqual(code, 200)
        request, = self.cloud.ask("GET", "/api/requests")[1]["requests"]
        self.assertEqual((request["request"], request["result"]), (answer["request"], "applied"))
        (_, _, record), = self.cloud.events("mode_changed")
        self.assertEqual((record["mode"], record["source"], record["request"]),
                         ("emergency", "remote", answer["request"]))

    def test_the_threshold_outside_its_range_never_reaches_the_trailer(self):
        code, answer = self.cloud.threshold_answer
        self.assertEqual(code, 422)
        self.assertTrue(answer["problems"])
        self.assertEqual([topic for topic, _ in self.cloud.published],
                         [messages.topic("demo1", "in_mode")])
        self.assertEqual(self.cloud.events("request_rejected"), [])


class StorageTopup(Run, unittest.TestCase):
    # The file has no outage. Two are added after the charge: in storage and in event mode.
    SCENARIO = raw("storage_topup")
    SCENARIO["actions"] += [{"at": 200000, "do": "link", "up": False},
                            {"at": 203000, "do": "link", "up": True},
                            {"at": 300000, "do": "mode", "mode": "event"},
                            {"at": 310000, "do": "link", "up": False},
                            {"at": 311500, "do": "link", "up": True}]

    def test_the_offline_limit_follows_the_mode(self):
        alerts = [a for a in self.cloud.named("trailer offline")[0] if a.priority == 0]
        self.assertEqual(len(alerts), 2, alerts)
        for alert, down, limit in zip(alerts, (200000, 310000), (1200, 900)):
            last = max(t for t, _, _ in self.cloud.arrived if t <= down)
            self.assertTrue(limit <= alert.t - last <= limit + TICK_S, (alert, last))


class LostDevice(Run, unittest.TestCase):
    SCENARIO = raw("lost_device")

    def test_one_warning_and_one_cleared_message(self):
        (raised,), (cleared,) = self.cloud.named("orion lost")
        self.assertEqual(raised.priority, 0)
        for alert, name in ((raised, "alarm_raised"), (cleared, "alarm_cleared")):
            (t, _, _), = self.cloud.events(name, "orion_lost")
            self.assertTrue(t <= alert.t <= t + TICK_S, alert)
        self.assertEqual(len(self.cloud.alerts), 2, self.cloud.alerts)


class Socket(unittest.TestCase):
    def test_a_request_over_a_loopback_socket(self):
        cloud = Cloud(":memory:", 1800000000)
        self.addCleanup(cloud.close)
        server = web.serve(cloud.app, "127.0.0.1", 0)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.shutdown)
        client = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        self.addCleanup(client.close)
        client.request("GET", "/api/me")
        answer = client.getresponse()
        self.assertEqual((answer.status, answer.getheader("Content-Type")),
                         (200, "application/json"))
        self.assertEqual(json.loads(answer.read().decode("utf-8"))["email"], DEV)


if __name__ == "__main__":
    unittest.main()
