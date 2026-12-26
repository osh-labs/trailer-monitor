"""Tests for the Pushover alerts: rules P1 to P12 of the cloud plan.

Run: python3 -m unittest tests.test_cloud_notifier
"""
import io
import unittest
import urllib.error
from unittest import mock

from cloud import db, notifier
from telemetry import registry

T = 1800000000  # 2027-01-15 08:00 UTC
REG = registry.load()
APP, USER = "demo-app", "demo-user"
SEND = notifier.API + "messages.json"


class Pushover:
    """A fake transport. It accepts everything until told otherwise."""

    def __init__(self):
        self.calls = []
        self.answers = []  # for the next calls
        self.always = None
        self.receipt = {"status": 1, "acknowledged": 0, "expired": 0}
        self.during = None  # called once, inside the next call

    def __call__(self, method, url, form):
        self.calls.append((method, url, dict(form)))
        if self.during is not None:
            during, self.during = self.during, None
            during()
        if self.answers:
            return self.answers.pop(0)
        if self.always is not None:
            return self.always
        if method == "GET":
            return 200, dict(self.receipt)
        if url == SEND and form["priority"] == 2:
            return 200, {"status": 1, "receipt": "r%d" % len(self.calls)}
        return 200, {"status": 1}


class Case(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.push = Pushover()
        self.restart()

    def restart(self, app=APP, user=USER):
        self.notifier = notifier.Notifier(self.conn, "demo1", app, user, self.push, REG)

    def alarm(self, level="critical", **values):
        values = dict({"label": "demo1", "name": "low_voltage", "origin": "device",
                       "level": level, "raised_s": T, "value": 11950, "threshold": 12000,
                       "opened_by": "event", "push_state": "pending", "history": 0}, **values)
        with db.write(self.conn):
            return self.conn.execute("INSERT INTO alarm (%s) VALUES (%s)" % (
                ", ".join(values), ", ".join("?" * len(values))),
                tuple(values.values())).lastrowid

    def clear(self, alarm_id, now_s):
        with db.write(self.conn):
            self.conn.execute("UPDATE alarm SET cleared_s = ?, cleared_by = 'event' "
                              "WHERE id = ?", (now_s, alarm_id))

    def ack(self, alarm_id, now_s):
        self.assertTrue(db.ack_alarm(self.conn, alarm_id, "a@example.com", "dashboard", now_s))

    def row(self, alarm_id):
        return self.conn.execute("SELECT * FROM alarm WHERE id = ?", (alarm_id,)).fetchone()

    def state(self, alarm_id):
        return self.row(alarm_id)["push_state"]

    def tick(self, now_s):
        """Tick once and return the calls it made, in short form."""
        self.push.calls = []
        self.notifier.tick(now_s)
        out = []
        for method, url, form in self.push.calls:
            self.assertEqual(form["token"], APP)
            if url == SEND:
                self.assertEqual((method, form["user"]), ("POST", USER))
                out.append(form["priority"])
            elif url.endswith("/cancel.json"):
                self.assertEqual(method, "POST")
                out.append("cancel " + url.split("/")[-2])
            else:
                self.assertEqual(method, "GET")
                out.append("read " + url.split("/")[-1][:-len(".json")])
        return out


class RuleTest(Case):
    def test_p1_critical(self):
        a = self.alarm()
        self.assertEqual(self.tick(T), [2])
        form = self.push.calls[0][2]
        self.assertEqual((form["retry"], form["expire"]), (60, 3000))
        row = self.row(a)
        self.assertEqual((row["push_state"], row["receipt"], row["push_sent_s"],
                          row["push_count"]), ("repeat", "r1", T, 1))
        self.assertEqual(self.tick(T + 1), [])

    def test_p2_p3_warning_escalates(self):
        a = self.alarm("warning")
        self.assertEqual(self.tick(T), [0])
        self.assertNotIn("retry", self.push.calls[0][2])
        self.assertEqual(self.state(a), "sent")
        self.assertEqual(self.tick(T + 1799), [])
        self.assertEqual(self.tick(T + 1800), [2])
        self.assertEqual((self.state(a), self.row(a)["push_count"]), ("repeat", 2))

    def test_p3_not_if_acknowledged_or_closed(self):
        a, b = self.alarm("warning"), self.alarm("warning", name="shunt_lost")
        self.assertEqual(self.tick(T), [0, 0])
        self.ack(a, T + 5)
        self.clear(b, T + 5)
        self.assertEqual(self.tick(T + 1800), [-1])
        self.assertEqual(self.tick(T + 9000), [])

    def test_p4_poll_interval_and_phone_acknowledgement(self):
        a = self.alarm()
        self.tick(T)
        reads = [s for s in range(T + 1, T + 100) if self.tick(s)]
        self.assertEqual(reads, [T + 30, T + 60, T + 90])
        self.push.receipt["acknowledged"] = 1
        self.push.receipt["expired"] = 1
        self.assertEqual(self.tick(T + 120), ["read r1"])
        row = self.row(a)
        self.assertEqual((row["push_state"], row["ack_via"], row["ack_s"]),
                         ("acked", "pushover", T + 120))
        self.assertEqual(self.tick(T + 9000), [])
        self.clear(a, T + 9001)
        self.assertEqual(self.tick(T + 9001), [-1])

    def test_p4_expired_sends_again(self):
        a = self.alarm()
        self.tick(T)
        self.push.receipt["expired"] = 1
        self.assertEqual(self.tick(T + 3000), ["read r1", 2])
        row = self.row(a)
        self.assertEqual((row["push_state"], row["receipt"], row["push_count"]),
                         ("repeat", "r2", 2))
        self.assertEqual(self.tick(T + 3029), [])

    def test_p4_closed_or_acknowledged_during_the_read(self):
        for change in (self.clear, self.ack):
            a = self.alarm()
            self.tick(T)
            self.push.receipt["expired"] = 1
            self.push.during = lambda: change(a, T + 3000)
            self.assertEqual(len(self.tick(T + 3000)), 1)
            self.assertEqual(self.tick(T + 3001)[0][:6], "cancel")

    def test_p4_unknown_receipt(self):
        a = self.alarm()
        self.tick(T)
        self.push.answers = [(404, {"status": 0})]
        self.assertEqual(self.tick(T + 30), ["read r1"])
        self.assertEqual(self.state(a), "repeat")
        self.push.answers = [(404, {"status": 0})]
        self.assertEqual(self.tick(T + 3000), ["read r1", 2])

    def test_p4_unreadable_receipt(self):
        for answer in ((503, {}), (0, {}), (200, {})):
            with self.subTest(answer=answer):
                a = self.alarm()
                self.tick(T)
                old = self.row(a)["receipt"]
                self.push.answers = [answer]
                self.assertEqual(self.tick(T + 2990), ["read " + old])
                self.push.answers = [answer]
                self.assertEqual(self.tick(T + 3020), ["read " + old, 2])
                row = self.row(a)
                self.assertEqual((row["push_state"], row["push_sent_s"], row["receipt"]),
                                 ("repeat", T + 3020, "r2"))
                self.assertEqual(self.tick(T + 3049), [])
                self.assertEqual(self.tick(T + 3050), ["read r2"])
                self.ack(a, T + 3051)
                self.tick(T + 3051)

    def test_p4_unreadable_receipt_of_a_finished_alarm(self):
        for change in (self.clear, self.ack):
            a = self.alarm()
            self.tick(T)
            self.push.answers = [(503, {})]
            self.push.during = lambda: change(a, T + 3000)
            self.assertEqual(len(self.tick(T + 3000)), 1)
            self.assertEqual(self.tick(T + 3001)[0][:6], "cancel")

    def test_p4_unreadable_receipt_and_failed_message(self):
        self.alarm()
        self.tick(T)
        self.push.always = (503, {})
        self.assertEqual(self.tick(T + 3000), ["read r1", 2])
        tries = [s for s in range(3001, 3200) if self.tick(T + s) == [2]]
        self.assertEqual(tries, [3010, 3040, 3100])

    def test_p5_closed_cancels(self):
        a = self.alarm()
        self.tick(T)
        self.clear(a, T + 10)
        self.assertEqual(self.tick(T + 11), ["cancel r1", -1])
        self.assertEqual(self.state(a), "cancelled")
        self.assertEqual(self.tick(T + 12), [])

    def test_p6_dashboard_acknowledgement_cancels(self):
        a = self.alarm()
        self.tick(T)
        self.ack(a, T + 10)
        self.assertEqual(self.tick(T + 11), ["cancel r1"])
        self.assertEqual((self.state(a), self.row(a)["ack_via"]), ("acked", "dashboard"))
        self.assertEqual(self.tick(T + 4000), [])
        self.clear(a, T + 4001)
        self.assertEqual(self.tick(T + 4001), [-1])
        self.assertEqual(self.tick(T + 4002), [])

    def test_p7_pending_and_closed(self):
        a = self.alarm(cleared_s=T + 60)
        self.assertEqual(self.tick(T + 61), [0])
        self.assertIn("Raised 2027-01-15 08:00 UTC and cleared 2027-01-15 08:01 UTC",
                      self.push.calls[0][2]["message"])
        self.assertEqual(self.state(a), "sent")
        self.assertEqual(self.tick(T + 4000), [])

    def test_p8_cleared_once(self):
        a = self.alarm("warning")
        self.tick(T)
        self.clear(a, T - 60)  # the trailer's time may be before the time of sending
        self.assertEqual(self.tick(T + 1), [-1])
        self.assertIn("Cleared ", self.push.calls[0][2]["message"])
        self.assertEqual(self.tick(T + 2), [])

    def test_p9_not_configured(self):
        for app, user in ((None, USER), (APP, None), ("", "")):
            self.restart(app, user)
            self.assertFalse(self.notifier.configured)
            a = self.alarm()
            self.assertEqual(self.tick(T), [])
            self.assertEqual(self.state(a), "not_configured")
        self.restart()
        self.assertTrue(self.notifier.configured)

    def test_p10_waits(self):
        for answer in ((500, {}), (0, {}), (200, {})):
            with self.subTest(answer=answer):
                a = self.alarm()
                self.push.always = answer
                tries = [s - T for s in range(T, T + 800) if self.tick(s)]
                self.assertEqual(tries, [0, 10, 40, 100, 400, 700])
                self.assertEqual(self.state(a), "pending")
                self.push.always = None
                self.assertEqual(self.tick(T + 1000), [2])
                self.ack(a, T + 1001)
                self.tick(T + 1001)

    def test_p10_a_failure_does_not_delay_another_alarm(self):
        self.push.always = (0, {})
        self.alarm()
        self.tick(T)
        self.alarm(name="battery_hot")
        self.assertEqual(self.tick(T + 1), [2])

    def test_p10_refused(self):
        for answer, note in (((400, {"status": 0, "errors": ["user is invalid", "no"]}),
                              "user is invalid, no"), ((403, {}), "HTTP 403"),
                             ((200, {"status": 0}), "HTTP 200")):
            with self.subTest(note=note):
                a = self.alarm()
                self.push.answers = [answer]
                self.assertEqual(self.tick(T), [2])
                self.assertEqual((self.state(a), self.row(a)["push_note"]), ("failed", note))
                self.assertEqual(self.tick(T + 9000), [])

    def test_p10_quota_waits_an_hour(self):
        for level, priority in (("critical", 2), ("warning", 0)):
            with self.subTest(level=level):
                a = self.alarm(level)
                self.push.always = (429, {"status": 0, "errors": ["over quota"]})
                tries = [s for s in range(0, 7300, 10) if self.tick(T + s)]
                self.assertEqual(tries, [0, 3600, 7200])
                self.assertEqual((self.state(a), self.row(a)["push_note"]),
                                 ("pending", "over quota"))
                self.restart()
                self.assertEqual(self.tick(T + 7301), [priority])
                self.push.always = None
                self.assertEqual(self.tick(T + 10901), [priority])
                self.assertIsNone(self.row(a)["push_note"])
                self.ack(a, T + 10902)
                self.tick(T + 10902)

    def test_p10_quota_ends_when_acknowledged_or_closed(self):
        a, b = self.alarm(), self.alarm()
        self.push.always = (429, {})
        self.assertEqual(self.tick(T), [2, 2])
        self.ack(a, T + 1)
        self.clear(b, T + 1)
        self.assertEqual(self.tick(T + 2), [0])  # b: raised and cleared, tried once
        self.assertEqual((self.state(a), self.state(b)), ("failed", "failed"))
        self.restart()
        self.assertEqual(self.tick(T + 9000), [])

    def test_p10_quota_at_the_emergency_step_of_a_warning(self):
        a = self.alarm("warning")
        self.tick(T)
        self.push.always = (429, {})
        self.assertEqual(self.tick(T + 1800), [2])
        self.assertEqual(self.tick(T + 5399), [])
        self.assertEqual(self.state(a), "sent")
        self.push.always = None
        self.assertEqual(self.tick(T + 5400), [2])
        self.assertEqual(self.state(a), "repeat")

    def test_p10_quota_at_a_new_message_after_expiry(self):
        a = self.alarm()
        self.tick(T)
        self.push.receipt["expired"] = 1
        self.push.answers = [(200, {"status": 1, "expired": 1}), (429, {})]
        self.assertEqual(self.tick(T + 3000), ["read r1", 2])
        self.assertEqual(self.tick(T + 6599), [])
        self.assertEqual(self.tick(T + 6600), [2])
        self.assertEqual((self.state(a), self.row(a)["push_count"]), ("repeat", 2))

    def test_start_queues_again(self):
        self.restart(None, None)
        a = self.alarm()
        self.tick(T)
        self.assertEqual(self.state(a), "not_configured")
        self.restart()
        self.push.answers = [(400, {"status": 0})]
        self.assertEqual(self.tick(T + 1), [2])
        self.assertEqual(self.state(a), "failed")
        self.assertEqual([s for s in range(2, 9000, 100) if self.tick(T + s)], [])
        self.restart()
        self.push.answers = [(400, {"status": 0})]
        self.assertEqual(self.tick(T + 9000), [2])
        self.assertEqual(self.state(a), "failed")
        self.restart()
        self.assertEqual(self.tick(T + 9001), [2])
        self.assertEqual((self.state(a), self.row(a)["push_note"]), ("repeat", None))

    def test_start_does_not_queue_finished_alarms(self):
        for state in ("failed", "not_configured"):
            for values in ({"cleared_s": T}, {"ack_s": T}, {"history": 1},
                           {"level": "information"}, {"label": "demo2"}):
                a = self.alarm(**dict(values, push_state=state, push_note="x"))
                self.restart()
                self.assertEqual(self.tick(T + 1), [])
                self.assertEqual((self.state(a), self.row(a)["push_note"]), (state, "x"))

    def test_start_obeys_the_hourly_limit(self):
        ids = [self.alarm(push_state="failed", push_note="x") for _ in range(31)]
        self.assertEqual(self.tick(T), [2] * 30)
        self.assertEqual((self.state(ids[-1]), self.row(ids[-1])["push_note"]),
                         ("pending", None))

    def test_start_after_a_failed_emergency_step(self):
        a = self.alarm("warning")
        self.tick(T)
        self.push.answers = [(400, {"status": 0})]
        self.assertEqual(self.tick(T + 1800), [2])
        self.assertEqual(self.state(a), "failed")
        self.restart()
        self.assertEqual(self.tick(T + 1801), [2])  # not the first message again
        self.assertEqual((self.state(a), self.row(a)["push_count"]), ("repeat", 2))

    def test_start_after_a_failed_new_message(self):
        a = self.alarm()
        self.tick(T)
        # The second answer is of an application that does not know the receipt.
        for read in ((200, {"status": 1, "expired": 1}), (404, {"status": 0})):
            self.push.answers = [read, (400, {"status": 0})]
            self.assertEqual(self.tick(T + 3000), ["read r1", 2])
            self.assertEqual(self.state(a), "failed")
            self.restart()
            with db.write(self.conn):
                self.conn.execute("UPDATE alarm SET receipt_checked_s = ?", (T,))
        self.push.receipt["expired"] = 1
        self.assertEqual(self.tick(T + 3001), ["read r1", 2])
        self.assertEqual((self.state(a), self.row(a)["push_count"]), ("repeat", 2))

    def test_p10_cancel(self):
        a = self.alarm()
        self.tick(T)
        self.clear(a, T + 5)
        self.push.answers = [(503, {})]
        self.assertEqual(self.tick(T + 5), ["cancel r1"])
        self.assertEqual(self.state(a), "repeat")
        self.assertEqual(self.tick(T + 14), [])
        self.push.answers = [(400, {"status": 0})]
        self.assertEqual(self.tick(T + 15), ["cancel r1", -1])
        self.assertEqual(self.state(a), "cancelled")

    def test_p10_new_message_after_expiry(self):
        self.alarm()
        self.tick(T)
        self.push.answers = [(200, {"status": 1, "expired": 1}), (500, {})]
        self.assertEqual(self.tick(T + 3000), ["read r1", 2])
        self.push.always = (500, {})
        tries = [s for s in range(3001, 3200) if self.tick(T + s)]
        self.assertEqual(tries, [3010, 3040, 3100])

    def test_p11_limit(self):
        ids = [self.alarm("warning") for _ in range(31)]
        self.assertEqual(self.tick(T), [0] * 30)
        self.assertEqual(self.state(ids[-1]), "pending")
        critical = self.alarm()
        self.restart()
        for a in ids[:30]:
            self.ack(a, T + 1)
        self.assertEqual(self.tick(T + 3599), [])
        self.assertEqual(self.tick(T + 3600), [2, 0])
        self.assertEqual(self.state(critical), "repeat")

    def test_no_message(self):
        ids = [self.alarm(history=1), self.alarm("information"), self.alarm(push_state="none"),
               self.alarm(label="demo2")]
        self.assertEqual(self.tick(T), [])
        self.assertEqual([self.state(a) for a in ids], ["pending"] * 2 + ["none", "pending"])

    def test_state_survives_a_restart(self):
        a, b = self.alarm(), self.alarm("warning")
        self.tick(T)
        self.restart()
        self.assertEqual(self.tick(T + 29), [])
        self.assertEqual(self.tick(T + 30), ["read r1"])
        self.clear(a, T + 31)
        self.clear(b, T + 31)
        self.restart()
        self.assertEqual(self.tick(T + 31), ["cancel r1", -1, -1])
        self.restart()
        self.assertEqual(self.tick(T + 9000), [])

    def test_no_write_lock_during_a_call(self):
        self.alarm()
        self.push.during = lambda: self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.tick(T), [2])
        self.assertIsNone(self.push.during)


class TextTest(Case):
    def text(self, **values):
        return notifier.text(self.row(self.alarm(**values)), REG)

    def test_p12_text(self):
        title, body = self.text()
        self.assertEqual(title, "Trailer: low voltage (critical)")
        self.assertEqual(body, "Raised 2027-01-15 08:00 UTC\nValue: 11.950 V\n"
                               "Threshold: 12.000 V")

    def test_p12_values(self):
        for name, value, expected in (
                ("battery_low", 395, "39.5 %"), ("battery_cold", -3, "-3 C"),
                ("enclosure_hot", -5, "-0.5 C"), ("runtime_short", 90, "90 min"),
                ("shore_lost", 60, "60 s"), ("orion_lost", 61, "61 s"),
                ("trailer_offline", 900, "900 s"), ("pack_offline", 1, "1")):
            with self.subTest(name=name):
                body = self.text(name=name, value=value, threshold=None)[1]
                self.assertEqual(body.split("\n")[1:], ["Value: " + expected])

    def test_p12_missing_values_and_fault(self):
        self.assertEqual(self.text(value=None, threshold=None)[1], "Raised 2027-01-15 08:00 UTC")
        body = self.text(name="orion_fault", value=26, threshold=None, fault_code=26)[1]
        self.assertEqual(body.split("\n")[1:], ["Fault code: 26"])

    def test_p12_no_label(self):
        for name in tuple(REG.alarms) + ("trailer_offline",):
            for values in ({}, {"cleared_s": T}, {"cleared_s": T, "push_state": "sent"}):
                self.assertNotIn("demo1", "".join(self.text(name=name, **values)))


class TransportTest(unittest.TestCase):
    def call(self, method, **behaviour):
        with mock.patch("urllib.request.urlopen", **behaviour) as urlopen:
            answer = notifier._http(method, SEND, {"title": "a b"})
        self.assertEqual(urlopen.call_args[1], {"timeout": 10})
        return answer, urlopen.call_args[0][0]

    def response(self, raw):
        response = mock.MagicMock(status=200)
        response.__enter__.return_value = response
        response.read.return_value = raw
        return response

    def test_requests(self):
        answer, request = self.call("POST", return_value=self.response(b'{"status": 1}'))
        self.assertEqual(answer, (200, {"status": 1}))
        self.assertEqual((request.full_url, request.data), (SEND, b"title=a+b"))
        answer, request = self.call("GET", return_value=self.response(b"[]"))
        self.assertEqual(answer, (200, {}))
        self.assertEqual((request.full_url, request.data), (SEND + "?title=a+b", None))

    def test_never_raises(self):
        for error in (urllib.error.URLError("no route"), TimeoutError(), ValueError()):
            self.assertEqual(self.call("POST", side_effect=error)[0], (0, {}))
        for raw, answer in ((b'{"status": 0}', {"status": 0}), (b"<html>", {}), (b"\xff", {})):
            error = urllib.error.HTTPError(SEND, 400, "Bad Request", {}, io.BytesIO(raw))
            self.assertEqual(self.call("POST", side_effect=error)[0], (400, answer))


if __name__ == "__main__":
    unittest.main()
