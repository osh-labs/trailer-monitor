"""Contract tests for the wiring of the cloud service, and its command line.

Run: python3 -m unittest tests.test_cloud_service
"""
import contextlib
import copy
import io
import json
import logging
import os
import tempfile
import threading
import unittest
from unittest import mock

from cloud import __main__ as command
from cloud import auth, config, db, service
from telemetry import messages

VECTORS = os.path.join(os.path.dirname(messages.__file__), "vectors")
T = 1800033660  # time of the golden records
DEV = "dev@example.com"
PLACE = "private-place"  # stands for every setting that must not be logged
BASE = {"TM_DEVICE_LABEL": "demo1", "TM_CLOUD_DB": ":memory:"}


def golden(kind, **changes):
    with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
        return dict(json.load(f)["record"], **changes)


def status(boot=42, counter_id=None, **changes):
    record = copy.deepcopy(golden("status", boot=boot, alarms={}, **changes))
    if counter_id is not None:
        record["system"]["counter_id"] = counter_id
    return record


def raised(seq=9000, **changes):
    return dict({n: golden("event")[n] for n in ("v", "boot", "time", "time_uncertain",
                                                 "uptime_s")},
                message="event", seq=seq, event_name="alarm_raised", alarm="battery_low",
                level="critical", value=399, threshold=400, **changes)


def settings(**names):
    return config.load(dict(BASE, **names))


def alerts_on(**names):
    return settings(TM_PUSHOVER_APP="app-" + PLACE, TM_PUSHOVER_USER="user-" + PLACE, **names)


def lock_is_free():
    """Whether another thread can take the write lock now."""
    got = []

    def take():
        got.append(db._LOCK.acquire(timeout=1))
        if got[0]:
            db._LOCK.release()

    thread = threading.Thread(target=take)
    thread.start()
    thread.join()
    return got[0]


class Phone:
    """A fake Pushover transport."""

    def __init__(self):
        self.calls = []
        self.free = []

    def __call__(self, method, url, form):
        self.free.append(lock_is_free())
        self.calls.append((method, url, dict(form)))
        return 200, {"status": 1, "receipt": "r1", "acknowledged": 0, "expired": 0}

    def priorities(self):
        return [form["priority"] for method, url, form in self.calls
                if url.endswith("messages.json")]


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.published = []
        self.publish_free = []

    def path(self, name="cloud.db"):
        return os.path.join(self.folder, name)

    def publish(self, topic, text):
        self.publish_free.append(lock_is_free())
        self.published.append(topic)
        return True

    def core(self, set_=None, transport=None, path=None, **kw):
        self.conn = db.open(path or self.path())
        self.addCleanup(self.conn.close)
        core = service.Core(self.conn, set_ or settings(), self.publish, transport,
                            started_s=T, **kw)
        self.addCleanup(core.close)
        return core

    def send(self, core, record, now_s=T, retain=False):
        kind = record["message"]
        return core.handle(messages.topic("demo1", kind), messages.build(kind, record), retain,
                           now_s)

    def count(self, table):
        return self.conn.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"]


class Messages(Case):
    def test_a_live_critical_alarm_gives_one_emergency_send(self):
        for path in (self.path(), ":memory:"):
            with self.subTest(path=path):
                phone = Phone()
                core = self.core(alerts_on(), phone, path)
                self.send(core, status())
                self.send(core, raised())
                for n in range(3):
                    self.assertTrue(core.tick(T + 10 * n))
                self.assertEqual(phone.priorities(), [2])
                self.assertTrue(all(phone.free))

    def test_an_exception_is_logged_without_text_and_the_next_message_is_stored(self):
        core = self.core()
        self.send(core, status(boot=42))
        boot = core._book._boot
        with mock.patch.object(core._outbound, "observe", side_effect=RuntimeError(PLACE)):
            with self.assertLogs("cloud.service", logging.ERROR) as logs:
                facts = self.send(core, status(boot=43), T + 1)
        self.assertEqual(facts, [])
        self.assertEqual(core.failures, 1)
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn(PLACE, "".join(logs.output))
        # Nothing of the message is left, and the book still sees the restart later.
        self.assertEqual(db.device(self.conn, "demo1")["boot"], 42)
        self.assertEqual(core._book._boot, boot)
        self.send(core, raised(), T + 2)
        self.send(core, status(boot=43, time=T + 3), T + 3)
        row = self.conn.execute("SELECT cleared_s, hold_until_s FROM alarm").fetchone()
        self.assertEqual(tuple(row), (None, T + 3 + 900))

    def test_an_answer_of_the_trailer_reaches_the_request(self):
        core = self.core()
        number = core._outbound.send_live(DEV, T)
        self.send(core, golden("live"), T + 1)
        row = self.conn.execute("SELECT result FROM request WHERE request = ?",
                                (number,)).fetchone()
        self.assertEqual(row["result"], "applied")

    def test_a_retained_config_before_the_status_of_new_counters_is_kept(self):
        core = self.core()
        self.send(core, status(boot=42, counter_id=1))
        self.send(core, golden("config", boot=42))
        self.send(core, golden("config", boot=1, uptime_s=5), T + 1, retain=True)
        self.send(core, status(boot=1, counter_id=2, uptime_s=6), T + 1, retain=True)
        stored = db.device(self.conn, "demo1")["config_text"]
        self.assertEqual(messages.parse("config", stored)["boot"], 1)

    def test_a_retained_config_from_before_the_new_counters_is_not_kept(self):
        core = self.core()
        self.send(core, status(boot=42, counter_id=1))
        self.send(core, golden("config", boot=42), T, retain=True)
        self.send(core, status(boot=1, counter_id=2), T, retain=True)
        self.send(core, golden("config", boot=1, uptime_s=5), T + 1)
        stored = db.device(self.conn, "demo1")["config_text"]
        self.assertEqual(messages.parse("config", stored)["boot"], 1)

    def test_a_failed_part_of_a_tick_does_not_stop_the_others(self):
        phone = Phone()
        core = self.core(alerts_on(), phone)
        self.send(core, raised())
        with mock.patch.object(core._book, "tick", side_effect=RuntimeError(PLACE)):
            with self.assertLogs("cloud.service", logging.ERROR) as logs:
                self.assertFalse(core.tick(T))
        self.assertEqual(phone.priorities(), [2])
        self.assertNotIn(PLACE, "".join(logs.output))


class Web(Case):
    def app(self, core, email=DEV):
        return core.app(auth.Gate(auth.Dev(email), [DEV]), lambda: T)

    def ask(self, app, method, path, body=None):
        path, _, query = path.partition("?")
        data = json.dumps(body or {}).encode("utf-8")
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)),
                   "HTTP_X_TM_REQUEST": "1", "wsgi.input": io.BytesIO(data)}
        seen = []
        out = b"".join(app(environ, lambda line, headers: seen.append(int(line[:3]))))
        return seen[0], json.loads(out.decode("utf-8"))

    def test_every_path_of_section_7_answers(self):
        for path in (self.path(), ":memory:"):
            with self.subTest(path=path):
                core = self.core(path=path)
                self.send(core, status())
                self.send(core, golden("minute"))
                self.send(core, golden("config"))
                self.send(core, raised())
                app = self.app(core)
                for method, url, body, name in (
                        ("GET", "/api/me", None, "notices"),
                        ("GET", "/api/now", None, "link"),
                        ("GET", "/api/trend?range=24h&fields=soc_pct", None, "fields"),
                        ("GET", "/api/alarms?state=all", None, "alarms"),
                        ("GET", "/api/events", None, "events"),
                        ("GET", "/api/health", None, "devices"),
                        ("GET", "/api/config", None, "config"),
                        ("POST", "/api/live", None, "request"),
                        ("POST", "/api/mode", {"mode": "storage"}, "request"),
                        ("POST", "/api/thresholds", {
                            "thresholds": {"battery_low": {"raise": 35.0, "delay_s": 60}}},
                         "request"),
                        ("GET", "/api/requests", None, "requests"),
                        ("POST", "/api/alarms/1/ack", None, "acked"),
                        ("POST", "/api/reports", {"name": "Show"}, "id"),
                        ("GET", "/api/reports", None, "reports"),
                        ("GET", "/api/reports/1", None, "load_wh"),
                        ("POST", "/api/reports/1/stop", None, "id"),
                        ("GET", "/api/energy?days=2&tz_min=-300", None, "days")):
                    with self.subTest(method=method, url=url):
                        code, answer = self.ask(app, method, url, body)
                        self.assertEqual(code, 200, answer)
                        self.assertIn(name, answer)
                self.assertEqual(len(self.ask(app, "GET", "/api/requests")[1]["requests"]), 3)
        self.assertEqual(len(self.published), 6)
        self.assertTrue(all(self.publish_free))

    def test_the_roles_and_the_errors_pass_through(self):
        core = self.core()
        viewer = self.app(core, "guest@example.com")
        self.assertEqual(self.ask(viewer, "POST", "/api/mode", {"mode": "storage"})[0], 403)
        self.assertEqual(self.ask(viewer, "GET", "/api/trend?range=9y")[0], 400)
        app = self.app(core)
        self.assertEqual(self.ask(app, "POST", "/api/reports/7/stop")[0], 404)
        self.assertEqual(self.ask(app, "POST", "/api/reports", {"name": "A"})[0], 200)
        self.assertEqual(self.ask(app, "POST", "/api/reports", {"name": "B"})[0], 409)
        self.assertEqual(self.ask(app, "GET", "/api/now")[0], 200)

    def test_a_read_does_not_wait_for_a_write_or_see_half_of_it(self):
        core = self.core()
        app = self.app(core)
        answers = []
        with db.write(self.conn):
            self.conn.execute("INSERT INTO report (label, name, start_s) "
                              "VALUES ('demo1', 'x', 1)")
            thread = threading.Thread(
                target=lambda: answers.append(self.ask(app, "GET", "/api/reports")))
            thread.start()
            thread.join(5)
            self.assertEqual(answers, [(200, {"reports": []})])
        self.assertEqual(len(self.ask(app, "GET", "/api/reports")[1]["reports"]), 1)

    def test_notices(self):
        self.assertEqual(self.core(alerts_on(), connected=lambda: True).notices(), [])
        core = self.core(settings(TM_AUTH_DEV_EMAIL=DEV), connected=lambda: False)
        self.assertEqual(core.notices(), ["alerts_not_configured", "dev_login", "broker_down"])


class Reason:
    is_failure = False


class Broker:
    """A fake paho client. It accepts the connection after `failures` errors."""

    def __init__(self, failures=0):
        self.failures = failures
        self.tries = 0

    def __call__(self, client_id, clean_session):
        return self

    def tls_set(self, **names):
        pass

    def connect(self, host, port, keepalive):
        self.tries += 1
        if self.tries <= self.failures:
            raise ConnectionRefusedError(host)

    def loop_start(self):
        self.on_connect(self, None, None, Reason(), None)

    def loop_stop(self):
        pass

    def subscribe(self, topics):
        pass

    def disconnect(self):
        pass


class Threads(Case):
    def service(self, broker, get, **names):
        set_ = alerts_on(TM_MQTT_HOST=PLACE + ".example.com",
                         TM_HEARTBEAT_URL="https://example.com/" + PLACE, **names)
        self.conn = db.open(self.path())
        self.addCleanup(self.conn.close)
        made = service.Service(self.conn, set_, lambda: T, broker, Phone(), get)
        self.addCleanup(made.core.close)
        return made

    def test_the_heartbeat_needs_the_broker_and_a_good_tick(self):
        beats = []
        made = self.service(Broker(), beats.append)
        made.step(T)
        self.assertEqual(beats, [])  # the broker is down
        made._client.start()
        with mock.patch.object(made.core._book, "tick", side_effect=RuntimeError):
            with self.assertLogs("cloud.service", logging.ERROR):
                made.step(T + 10)
        self.assertEqual(beats, [])
        for at in (20, 30, 319, 320):
            made.step(T + at)
        self.assertEqual(len(beats), 2)
        made._client.stop()
        made.step(T + 1000)
        self.assertEqual(len(beats), 2)

    def test_the_first_connection_is_tried_again_and_logs_hold_no_setting(self):
        def get(url):
            raise OSError(url)

        broker = Broker(failures=2)
        with mock.patch.object(service, "RETRY_S", (0,)):
            with self.assertLogs(level=logging.INFO) as logs:
                made = self.service(broker, get)
                made._connect()
                self.assertTrue(made._client.connected)
                made.step(T)
                made._on_message("tm/demo1/" + PLACE, PLACE, False)
                with mock.patch.object(made.core._ingest, "handle",
                                       side_effect=ValueError(PLACE)):
                    made._on_message("tm/demo1/status", PLACE, False)
        self.assertEqual(broker.tries, 3)
        text = "\n".join(logs.output)
        self.assertIn("the heartbeat failed", text)
        self.assertIn("a message was lost", text)
        self.assertNotIn(PLACE, text)
        self.assertNotIn("demo1", text)

    def test_start_and_stop(self):
        made = self.service(Broker(), lambda url: None)
        made.start()
        self.assertTrue(made.stop())
        self.assertFalse(made._client.connected)


class CommandLine(Case):
    def main(self, *argv, **environ):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = command.main(list(argv), dict(BASE, TM_CLOUD_DB=self.path(), **environ))
        return code, out.getvalue(), err.getvalue()

    def recording(self, *lines):
        """Write a simulator file of (t, retain, record)."""
        with open(self.path("run.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"t":0,"samples":{}}\n')
            for t, retain, record in lines:
                f.write('{"t":%d,"topic":"%s","qos":1,"retain":%s,"message":%s}\n' % (
                    t, messages.topic("other", record["message"]), json.dumps(retain),
                    messages.build(record["message"], record)))
        return self.path("run.jsonl")

    def test_serve_without_a_login_check_does_not_start(self):
        with mock.patch.object(service.web, "serve") as serve:
            code, out, err = self.main("serve")
        self.assertEqual(code, 1)
        self.assertIn("no login check", err)
        serve.assert_not_called()
        self.assertFalse(os.path.exists(self.path()))

    def test_check_env_lists_words_and_no_value(self):
        code, out, err = self.main("check-env", TM_MQTT_HOST=PLACE)
        self.assertEqual(code, 1)
        self.assertLessEqual({"no_login_check", "no_alerts"}, set(out.split()))
        for value in ("demo1", self.folder, PLACE):
            self.assertNotIn(value, out + err)

    def test_initdb_and_the_overrides(self):
        code, _, _ = self.main("initdb", "--db", self.path("b.db"), "--label", "demo2")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(self.path("b.db")))
        self.assertFalse(os.path.exists(self.path()))
        code, _, err = self.main("initdb", "--label", "not a label")
        self.assertEqual(code, 1)
        self.assertNotIn("not a label", err)

    def test_replay_stores_the_file_as_live_messages_and_sends_nothing(self):
        path = self.recording((0, True, status(time=None)), (60, True, status()),
                              (70, False, raised()), (2000, False, golden("minute")))
        with mock.patch("cloud.notifier._http") as call:
            code, out, err = self.main("replay", path, TM_PUSHOVER_APP="a", TM_PUSHOVER_USER="b")
        self.assertEqual((code, err), (0, ""))
        call.assert_not_called()
        counts = {line.split()[1]: int(line.split()[0]) for line in out.splitlines()}
        # The gap of 1930 s also raised trailer_offline.
        self.assertEqual(counts, {"minute": 1, "event": 1, "totals": 1, "alarm": 2, "reject": 0,
                                  "failed": 0})
        conn = db.open(self.path())
        self.addCleanup(conn.close)
        # The second status has the time T and t = 60.
        self.assertEqual(service.newest_time(conn, "demo1"), T - 60 + 2000)
        self.assertEqual({r["push_state"] for r in conn.execute("SELECT push_state FROM alarm")},
                         {"not_configured"})

    def test_replay_with_a_start_and_with_a_bad_file(self):
        path = self.recording((5, False, status(time=None)))
        self.assertEqual(self.main("replay", path)[0], 1)
        code, _, _ = self.main("replay", path, "--start", "2027-01-15T00:00:00Z")
        self.assertEqual(code, 0)
        conn = db.open(self.path())
        self.addCleanup(conn.close)
        self.assertEqual(service.newest_time(conn, "demo1"), 1799971205)
        with open(path, "a", encoding="utf-8") as f:
            f.write("something else\n")
        self.assertIn("line 3", self.main("replay", path)[2])
        self.assertEqual(self.main("replay", self.path("absent"))[0], 1)


if __name__ == "__main__":
    unittest.main()
