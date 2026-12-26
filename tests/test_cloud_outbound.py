"""Tests for the requests to the trailer (rules R1 to R6).

Run: python3 -m unittest tests.test_cloud_outbound
"""
import json
import unittest

from cloud import db
from cloud.ingest import Fact
from cloud.outbound import Outbound, Refused
from telemetry import messages, registry

LABEL = "demo1"
BY = "owner@example.com"
T = 1_800_000_000
GOOD = '{"battery_low": {"raise": 35.0}}'


def fact(kind, retained=False, **record):
    return Fact(kind, record, not kind.startswith("backfill_"), True, False, retained)


class OutboundTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.sent = []
        self.delivered = True
        self.out = Outbound(self.conn, LABEL, self.publish)

    def publish(self, topic, text):
        self.assertFalse(self.conn.in_transaction)
        self.sent.append((topic, text))
        return self.delivered

    def row(self, number):
        return self.conn.execute("SELECT * FROM request WHERE request = ?", (number,)).fetchone()

    def result(self, number):
        row = self.row(number)
        return row["result"], row["answered_s"]

    def count(self):
        return self.conn.execute("SELECT COUNT(*) FROM request").fetchone()[0]

    def refused(self, word, call, *args):
        with self.assertRaises(Refused) as caught:
            call(*args, BY, T)
        self.assertEqual(caught.exception.word, word)
        self.assertEqual((self.sent, self.count()), ([], 0))
        return caught.exception.problems

    def test_r1_number_is_the_time_or_the_next_one(self):
        self.assertEqual(self.out.send_mode("storage", BY, T), T)
        self.assertEqual(self.out.send_mode("event", BY, T), T + 1)
        self.assertEqual(self.out.send_mode("shore", BY, T - 500), T + 2)
        self.assertEqual(self.out.send_mode("shore", BY, T + 9), T + 9)

    def test_r2_expiry_and_published_text(self):
        numbers = [self.out.send_mode("storage", BY, T), self.out.send_thresholds(GOOD, BY, T),
                   self.out.send_live(BY, T)]
        extras = [{"mode": "storage"}, {"thresholds": {"battery_low": {"raise": 350}}}, {}]
        kinds = [("in_mode", 300), ("in_thresholds", 300), ("in_live", 60)]
        for number, extra, (kind, life_s), sent in zip(numbers, extras, kinds, self.sent):
            with self.subTest(kind):
                record = dict({"v": 1, "message": kind, "request": number, "time": T,
                               "expires": T + life_s}, **extra)
                self.assertEqual(messages.check(kind, record), [])
                self.assertEqual(sent, (messages.topic(LABEL, kind),
                                        messages.build(kind, record)))
                self.assertEqual(tuple(self.row(number)), (
                    number, LABEL, kind, sent[1], BY, T, T + life_s, None, None))
        self.assertEqual(len(self.sent), 3)

    def test_r3_mode_not_allowed(self):
        for mode in ("bypass", "party", "", None, 3, ["storage"], {}):
            with self.subTest(mode):
                self.refused("not_allowed", self.out.send_mode, mode)

    def test_every_other_mode_is_sent(self):
        for mode in registry.load().modes:
            if mode != "bypass":
                self.out.send_mode(mode, BY, T)
        self.assertEqual(len(self.sent), len(registry.load().modes) - 1)

    def test_r3_bad_thresholds(self):
        cases = {
            '{"battery_low": {"raise": 90.0}}': "thresholds.battery_low.raise: out of range",
            '{"battery_low": {"raise": 1e300}}': "thresholds.battery_low.raise: not an integer",
            '{"battery_low": {"raise": 35.05}}': "thresholds.battery_low.raise: not an integer",
            '{"battery_low": {"raise": "35"}}': "thresholds.battery_low.raise: not an integer",
            '{"battery_low": {"raise": true}}': "thresholds.battery_low.raise: not an integer",
            '{"battery_low": {"raise": null}}': "thresholds.battery_low.raise: missing",
            '{"battery_low": 35}': "thresholds.battery_low: not an object",
            '{"battery_low": {"raise": 35, "power": 1}}':
                "thresholds.battery_low.power: unknown name",
            '{"battery_flat": {"raise": 35}}': "thresholds.battery_flat: not a settable alarm",
            '{"shunt_fault": {"raise": 35}}': "thresholds.shunt_fault: not a settable alarm",
            "[]": "thresholds: not an object",
            "null": "thresholds: missing",
            "NaN": "thresholds: not readable",
            "{": "thresholds: not readable",
            '{}, "request": 5': "thresholds: not readable",
            '{"battery_low": %s1%s}' % ("[" * 5000, "]" * 5000): None,
        }
        for text, problem in cases.items():
            with self.subTest(text[:50]):
                problems = self.refused("bad_thresholds", self.out.send_thresholds, text)
                if problem is None:
                    self.assertTrue(problems)
                else:
                    self.assertIn(problem, problems)

    def test_thresholds_use_the_decimals_of_the_registry(self):
        for given, sent in (("35.0", "35.0"), ("35", "35.0"), ("3.51e1", "35.1")):
            self.out.send_thresholds('{"battery_low": {"raise": %s}}' % given, BY, T)
            self.assertIn('{"raise":%s}' % sent, self.sent[-1][1])
        self.out.send_thresholds('{"battery_cold": {"raise": 4.0}, "low_voltage": {"raise": 12.1}}',
                                 BY, T)
        self.assertIn('"battery_cold":{"raise":4}', self.sent[-1][1])
        self.assertIn('"low_voltage":{"raise":12.100}', self.sent[-1][1])

    def test_r4_live_once_in_60_s(self):
        first = self.out.send_live(BY, T)
        self.out.send_mode("storage", BY, T + 10)
        self.assertEqual(self.out.send_live("viewer@example.com", T + 59), first)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.out.send_live(BY, T + 60), T + 60)
        self.assertEqual(len(self.sent), 3)

    def test_r4_holds_after_a_restart_and_a_failure(self):
        self.delivered = False
        first = self.out.send_live(BY, T)
        again = Outbound(self.conn, LABEL, self.publish)
        self.assertEqual(again.send_live(BY, T + 30), first)
        self.assertEqual(len(self.sent), 1)

    def test_r5_config(self):
        number = self.out.send_thresholds(GOOD, BY, T)
        self.out.observe(fact("config", request=None, result=None), T + 1)
        self.out.observe(fact("config", request=number - 1, result="applied"), T + 1)
        self.assertEqual(self.result(number), (None, None))
        self.out.observe(fact("config", request=number, result="wrong_order"), T + 2)
        self.assertEqual(self.result(number), ("wrong_order", T + 2))
        self.out.observe(fact("config", request=number, result="applied"), T + 3)
        self.assertEqual(self.result(number), ("wrong_order", T + 2))

    def test_r5_events(self):
        for kind in ("event", "backfill_event"):
            with self.subTest(kind):
                done = self.out.send_mode("storage", BY, T)
                refused = self.out.send_mode("event", BY, T)
                self.out.observe(fact(kind, event_name="mode_changed", source="local"), T + 1)
                self.out.observe(fact(kind, event_name="boot"), T + 1)
                self.assertEqual(self.result(done), (None, None))
                self.out.observe(fact(kind, event_name="mode_changed", request=done), T + 2)
                self.out.observe(fact(kind, event_name="request_rejected", request=refused,
                                      result="expired"), T + 3)
                self.assertEqual(self.result(done), ("applied", T + 2))
                self.assertEqual(self.result(refused), ("expired", T + 3))

    def test_r5_live(self):
        mode = self.out.send_mode("storage", BY, T)
        number = self.out.send_live(BY, T)
        self.out.observe(fact("live", retained=True), T + 1)
        self.assertEqual(self.result(number), (None, None))
        self.out.observe(fact("live"), T + 2)
        self.out.observe(fact("live"), T + 7)
        self.assertEqual(self.result(number), ("applied", T + 2))
        self.assertEqual(self.result(mode), (None, None))

    def test_r5_live_does_not_answer_an_old_request(self):
        number = self.out.send_live(BY, T)
        self.out.tick(T + 120)
        self.out.observe(fact("live"), T + 120)
        self.assertEqual(self.result(number), ("no_answer", None))

    def test_answer_that_arrives_during_publish(self):
        def publish(topic, text):
            self.out.observe(fact("event", event_name="mode_changed",
                                  request=json.loads(text)["request"]), T)
            return False
        self.out = Outbound(self.conn, LABEL, publish)
        self.assertEqual(self.result(self.out.send_mode("storage", BY, T)), ("applied", T))

    def test_r6_no_answer(self):
        number = self.out.send_mode("storage", BY, T)
        self.out.tick(T + 359)
        self.assertEqual(self.result(number), (None, None))
        self.out.tick(T + 360)
        self.assertEqual(self.result(number), ("no_answer", None))
        self.out.observe(fact("event", event_name="mode_changed", request=number), T + 400)
        self.out.tick(T + 500)
        self.assertEqual(self.result(number), ("applied", T + 400))

    def test_r6_not_sent(self):
        self.delivered = False
        mode, live = self.out.send_mode("storage", BY, T), self.out.send_live(BY, T)
        self.out.tick(T + 1000)
        self.assertEqual(self.result(mode), ("not_sent", None))
        self.assertEqual(self.result(live), ("not_sent", None))
        # The client kept the message and delivered it after a reconnect.
        self.out.observe(fact("event", event_name="mode_changed", request=mode), T + 1001)
        self.assertEqual(self.result(mode), ("applied", T + 1001))

    def test_publish_that_raises_is_not_sent(self):
        def publish(topic, text):
            raise OSError
        with self.assertRaises(OSError):
            Outbound(self.conn, LABEL, publish).send_mode("storage", BY, T)
        self.assertEqual(self.result(T), ("not_sent", None))


if __name__ == "__main__":
    unittest.main()
