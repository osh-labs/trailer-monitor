"""Contract tests for ingest: rules I1 to I12 of the cloud plan.

Run: python3 -m unittest tests.test_cloud_ingest
"""
import copy
import json
import os
import unittest
from unittest import mock

from cloud import db, ingest
from telemetry import messages, registry

REG = registry.load()
VECTORS = os.path.join(os.path.dirname(messages.__file__), "vectors")
T = 1800033660  # time of the golden records
UP = 1092660  # their uptime
COUNTER = 1511506898


def golden(kind, **changes):
    with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
        record = json.load(f)["record"]
    record.update(changes)
    return record


def status(counter_id=COUNTER, **changes):
    record = golden("status", **changes)
    record["system"]["counter_id"] = counter_id
    return record


class Case(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.ingest = ingest.Ingest(self.conn, "demo1")

    def send(self, record, now_s=T, retain=False):
        kind = record["message"]
        return self.raw(messages.topic("demo1", kind), messages.build(kind, record), now_s, retain)

    def raw(self, topic, text, now_s=T, retain=False):
        return self.ingest.handle(topic, text, retain, now_s)

    def new(self, record, **kw):
        fact, = self.send(record, **kw)
        return fact.new

    def rows(self, table):
        return [dict(r) for r in self.conn.execute("SELECT * FROM %s ORDER BY rowid" % table)]

    def row(self, table):
        row, = self.rows(table)
        return row

    def reasons(self):
        return [r["reason"] for r in self.rows("reject")]


class TopicTest(Case):  # I1
    def test_other_label_and_inbound_are_ignored(self):
        text = messages.build("minute", golden("minute"))
        for topic in ("tm/demo2/minute", "tm/demo1/in/live", "tm/demo1/in/other",
                      "other/demo1/minute", "tm/demo1", ""):
            self.assertEqual(self.raw(topic, text), [], topic)
        self.assertEqual(self.rows("reject") + self.rows("minute") + self.rows("device"), [])

    def test_unknown_suffix_is_rejected(self):
        self.assertEqual(self.raw("tm/demo1/other", "{}", now_s=5), [])
        self.assertEqual(self.row("reject"), {
            "id": 1, "received_s": 5, "topic": "tm/demo1/other", "reason": "unknown_topic",
            "size": 2})


class RejectTest(Case):  # I2, I3
    def refuse(self, reason, text, kind="minute"):
        before = len(self.rows("reject"))
        self.assertEqual(self.raw("tm/demo1/" + kind, text), [])
        self.assertEqual(self.reasons()[before:], [reason])
        self.assertEqual(self.rows("minute") + self.rows("event") + self.rows("device"), [])

    def changed(self, kind="minute", **changes):
        """The golden JSON with changes that build() would refuse."""
        with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
            raw = json.loads(json.load(f)["text"])
        raw.update(changes)
        return json.dumps(raw)

    def test_text(self):
        self.refuse("not_text", None)
        self.assertIsNone(self.row("reject")["size"])
        self.refuse("not_text", "\ud800")

    def test_length_is_in_bytes(self):
        text = messages.build("minute", golden("minute"))
        limit = messages.LIMIT
        self.refuse("too_long", text + " " * (limit + 1 - len(text)))
        self.assertEqual(self.row("reject")["size"], 6145)
        self.refuse("too_long", '"' + "\u00e9" * (limit // 2) + '"')
        self.assertEqual(len(self.raw("tm/demo1/minute", text + " " * (limit - len(text)))), 1)

    def test_not_an_object(self):
        for text in ("", "{", "[]", "1", '{"v":NaN}', "[" * 3000,
                     '{"x":' + "[" * 900 + "]" * 900 + "}"):
            self.assertEqual(self.raw("tm/demo1/minute", text), [])
        reasons = self.reasons()
        self.assertEqual(len(reasons), 7)
        self.assertEqual(set(reasons[:6]), {"not_json"})

    def test_wrong_message(self):
        self.refuse("wrong_message", messages.build("event", golden("event")))
        self.refuse("wrong_message", "{}")

    def test_version(self):
        for version in (2, 0, True, "1", None):
            self.refuse("unsupported_version", self.changed(v=version))

    def test_form(self):
        self.refuse("bad_form", self.changed(seq=None))
        self.refuse("bad_form", self.changed(seq="1"))
        self.refuse("bad_form", self.changed(shunt=None))
        self.refuse("bad_form", self.changed(time="yesterday"))
        self.refuse("bad_form", self.changed("event", event_name="other"), "event")
        self.refuse("bad_form", self.changed("status", system={}), "status")

    def test_value_that_sqlite_cannot_hold(self):
        self.refuse("bad_form", self.changed(uptime_s=2 ** 70))
        self.refuse("bad_form", self.changed(mode="\ud800"))

    def test_range_is_accepted(self):
        record = golden("minute", mode="other")
        record["shunt"]["battery_v"]["max"] = 25000
        self.assertTrue(messages.check("minute", record))
        self.assertTrue(self.new(record))
        self.assertEqual(self.row("minute")["battery_v_max"], 25000)

    def test_unknown_name_is_accepted(self):
        fact, = self.raw("tm/demo1/minute", self.changed(extra={"a": [1.5]}))
        self.assertEqual(fact.record[messages.UNKNOWN], {"extra": {"a": ["1.5"]}})
        self.assertEqual(self.row("minute")["battery_v_avg"], 13012)

    def test_only_the_newest_are_kept(self):
        with db.write(self.conn):
            for n in range(1003):
                self.raw("tm/demo1/other", "x", now_s=n)
        rows = self.rows("reject")
        self.assertEqual((len(rows), rows[0]["received_s"]), (1000, 3))


class DeviceTest(Case):  # I4, I10, I11
    def test_last_seen(self):
        self.send(status(), now_s=T)
        self.send(status(uptime_s=UP + 60), now_s=T + 60, retain=True)
        self.assertEqual(self.row("device")["last_seen_s"], T)
        for n, kind in enumerate(("minute", "event", "live", "config", "backfill_minute"), 1):
            self.send(golden(kind), now_s=T + n)
            self.assertEqual(self.row("device")["last_seen_s"], T + n, kind)

    def test_mode(self):
        for kind in ("minute", "status", "live"):
            self.send(golden(kind, mode="shore"))
            self.assertEqual(self.row("device")["mode"], "shore", kind)
            self.conn.execute("UPDATE device SET mode = NULL")
        self.send(golden("backfill_minute", seq=1))
        self.send(golden("minute"))  # a duplicate
        self.assertIsNone(self.row("device")["mode"])

    def test_config(self):
        self.send(status())
        self.assertTrue(self.new(golden("config"), now_s=T))
        self.assertFalse(self.new(golden("config"), now_s=T + 1))
        self.assertFalse(self.new(golden("config", uptime_s=UP - 1, revision=2)))
        self.assertFalse(self.new(golden("config", boot=41, uptime_s=UP + 9, revision=2)))
        row = self.row("device")
        self.assertEqual(row["config_text"], messages.build("config", golden("config")))
        self.assertEqual(row["config_received_s"], T)
        newer = golden("config", boot=43, uptime_s=1, revision=4)
        self.assertTrue(self.new(newer))
        self.assertEqual(self.row("device")["config_text"], messages.build("config", newer))

    def test_config_after_a_new_counter_id(self):
        self.send(status())
        self.send(golden("config"))
        self.send(status(7, boot=1))
        self.assertIsNone(self.row("device")["config_text"])
        self.assertTrue(self.new(golden("config", boot=1)))

    def test_live_is_in_memory_only(self):
        self.assertIsNone(self.ingest.live)
        fact, = self.send(golden("live"), now_s=T + 2)
        self.assertTrue(fact.live and fact.new)
        self.assertEqual(self.ingest.live, (golden("live"), T + 2))
        self.assertEqual(self.rows("minute") + self.rows("event"), [])


class StatusTest(Case):  # I5, I9
    def test_newest_is_kept(self):
        self.assertTrue(self.new(status(), now_s=T))
        self.assertFalse(self.new(status(), now_s=T + 1))
        self.assertFalse(self.new(status(uptime_s=UP - 1, time=T - 1, mode="shore")))
        self.assertFalse(self.new(status(boot=41, uptime_s=UP + 5, time=T - 2)))
        row = self.row("device")
        self.assertEqual(row["status_text"], messages.build("status", status()))
        self.assertEqual([row[n] for n in ("counter_id", "boot", "uptime_s", "status_time_s",
                                           "status_received_s", "boot_seen_s", "mode")],
                         [COUNTER, 42, UP, T, T, T, "event"])
        self.assertTrue(self.new(status(reason="alarm")))  # in the same second

    def test_new_boot_and_new_counter_id(self):
        self.send(status(), now_s=T)
        self.send(status(uptime_s=UP + 60), now_s=T + 60)
        self.assertEqual(self.row("device")["boot_seen_s"], T)
        self.assertTrue(self.new(status(boot=43, uptime_s=5), now_s=T + 90))
        self.assertEqual(self.row("device")["boot_seen_s"], T + 90)
        older = status(7, boot=1, uptime_s=3)
        self.assertTrue(self.new(older, now_s=T + 99))
        row = self.row("device")
        self.assertEqual((row["counter_id"], row["boot"], row["boot_seen_s"]), (7, 1, T + 99))
        self.assertEqual(row["status_text"], messages.build("status", older))

    def test_totals(self):
        self.send(status())
        self.send(status(uptime_s=UP + 1, time=None, time_uncertain=True))
        self.send(status(uptime_s=UP + 2, time_uncertain=True))
        self.assertEqual(self.row("totals"), {
            "label": "demo1", "time_s": T, "counter_id": COUNTER, "boot": 42, "reset_count": 1,
            "solar_wh": 1234567, "orion_wh": 2345678, "load_wh": 3456789,
            "shunt_discharged_wh": 412360, "shunt_charged_wh": 436100})
        self.send(status(uptime_s=UP + 3, time=T + 3, shunt={"state": "not_installed"}))
        self.assertIsNone(self.rows("totals")[1]["shunt_charged_wh"])

    def test_records_before_the_first_status_are_rekeyed(self):
        self.send(golden("minute"))
        self.send(golden("event"))
        self.assertEqual([self.row(t)["counter_id"] for t in ("minute", "event", "boot_ref")],
                         [0, 0, 0])
        self.send(status())
        self.assertEqual([self.row(t)["counter_id"] for t in ("minute", "event", "boot_ref")],
                         [COUNTER] * 3)
        self.assertFalse(self.new(golden("minute")))
        self.assertFalse(self.new(golden("event")))

    def test_rekeyed_row_that_collides_is_dropped(self):
        self.send(golden("event"))
        self.conn.execute("INSERT INTO event (label, counter_id, boot, seq, event_name) "
                          "VALUES ('demo1', ?, 42, 18212, 'first')", (COUNTER,))
        self.send(status())
        self.assertEqual(self.row("event")["event_name"], "first")

    def test_counter_id_zero(self):
        self.send(golden("minute"))
        self.send(status(0))
        self.assertEqual(self.row("minute")["counter_id"], 0)

    def test_same_seq_under_a_new_counter_id_is_new(self):
        self.send(status())
        self.send(golden("minute"))
        self.send(status(7))
        self.assertTrue(self.new(golden("minute")))
        self.assertEqual(len(self.rows("minute")), 2)


class MinuteTest(Case):  # I6
    def check_live_row(self):
        row = self.row("minute")
        self.assertEqual(row["source"], "live")
        self.assertEqual([c for c, v in row.items() if v is None], [])
        record = golden("minute")
        for column, name, part in db.minute_columns(REG):
            value = record[REG.fields[name].group][name]
            self.assertEqual(row[column], value if part == "last" else value[part], column)

    def test_duplicate(self):
        self.assertTrue(self.new(golden("minute"), now_s=T))
        self.assertFalse(self.new(golden("minute"), now_s=T + 1))
        self.check_live_row()
        row = self.row("minute")
        self.assertEqual([row[n] for n in ("time_s", "placed", "time_uncertain", "uptime_s",
                                           "window_s", "mode", "received_s", "alarms",
                                           "not_valid", "ac_on", "shunt_device_state",
                                           "solar_state", "solar_coverage")],
                         [T, 0, 0, UP, 60, "event", T, "", "{}", 1, "online", 2, 100])

    def test_backfill_then_live(self):
        fact, = self.send(golden("backfill_minute"))
        self.assertEqual((fact.live, fact.new, fact.late), (False, True, False))
        row = self.row("minute")
        self.assertEqual(row["source"], "backfill")
        self.assertEqual((row["orion_in_a_avg"], row["orion_in_a_max"]), (None, 0))
        self.assertIsNone(row["solar_temp_c"])
        self.assertEqual(row["enclosure_temp_c"], 290)  # whole degrees in the message
        self.assertFalse(self.new(golden("backfill_minute")))
        self.assertTrue(self.new(golden("minute")))
        self.check_live_row()

    def test_live_then_backfill(self):
        self.send(golden("minute"))
        self.assertFalse(self.new(golden("backfill_minute")))
        self.check_live_row()

    def test_values_that_are_not_valid_are_null(self):
        record = golden("minute", alarms={"solar_lost": True, "battery_low": True},
                        not_valid={"soc_pct": {"state": "unavailable", "age_s": 9},
                                   "battery_v": {"state": "never"}},
                        solar={"state": "not_installed"})
        record["shunt"].update(soc_pct=None, battery_v=None)
        self.send(record)
        row = self.row("minute")
        for column in ("soc_pct", "battery_v_avg", "battery_v_max", "pv_w_avg", "solar_state",
                       "solar_coverage"):
            self.assertIsNone(row[column], column)
        self.assertEqual(row["solar_device_state"], "not_installed")
        self.assertEqual(row["alarms"], "battery_low,solar_lost")
        self.assertEqual(json.loads(row["not_valid"]), record["not_valid"])


class EventTest(Case):  # I7 and the facts
    def test_first_copy_wins(self):
        for first, second, source in (("event", "backfill_event", "live"),
                                      ("backfill_event", "event", "backfill")):
            self.conn.execute("DELETE FROM event")
            record = golden("event", message=first)
            self.assertTrue(self.new(record))
            self.assertFalse(self.new(dict(record, message=second)))
            row = self.row("event")
            self.assertEqual((row["source"], row["event_name"]), (source, "alarm_raised"))
            self.assertEqual(json.loads(row["body"]), {
                "alarm": "battery_low", "level": "warning", "value": 399, "threshold": 400})

    def test_late(self):
        for seq, (age, changes, late) in enumerate((
                (300, {}, False), (301, {}, True), (301, {"time_uncertain": True}, False),
                (301, {"time": None, "time_uncertain": True}, False),
                (301, {"message": "backfill_event"}, False)), 1):
            fact, = self.send(golden("event", seq=seq, **changes), now_s=T + age)
            self.assertEqual(fact.late, late, seq)
            self.assertEqual(self.rows("event")[-1]["late"], int(late), seq)

    def test_fact(self):
        fact, = self.send(status(), retain=True)
        self.assertEqual(fact, ingest.Fact("status", status(), True, True, False, True))


class PlaceTest(Case):  # I8
    def unplaced(self, seq, uptime_s, kind="minute"):
        self.send(golden(kind, seq=seq, uptime_s=uptime_s, time=None, time_uncertain=True))

    def times(self, table="minute"):
        return [(r["seq"], r["time_s"], r["placed"])
                for r in self.conn.execute("SELECT * FROM %s ORDER BY seq" % table)]

    def test_placed_by_a_later_record(self):
        self.send(status(time=None, time_uncertain=True, uptime_s=50))
        self.unplaced(1, 60)
        self.unplaced(2, 120)
        self.unplaced(3, 130, "event")
        self.send(golden("minute", seq=9, boot=41))  # another boot
        self.send(golden("minute", seq=8, uptime_s=170, time_uncertain=True))
        self.assertEqual(self.times()[:2], [(1, None, 0), (2, None, 0)])
        self.send(golden("minute", seq=4, uptime_s=180))
        self.assertEqual(self.times()[:3], [(1, T - 120, 1), (2, T - 60, 1), (4, T, 0)])
        self.assertEqual(self.times("event"), [(3, T - 50, 1)])
        self.unplaced(5, 240)
        self.assertEqual(self.times()[3], (5, T + 60, 1))

    def test_first_reference_is_kept(self):
        self.send(status(uptime_s=100))
        self.send(status(uptime_s=200, time=T + 500))
        self.unplaced(1, 160)
        self.assertEqual(self.times(), [(1, T + 60, 1)])

    def test_placed_by_the_first_status(self):
        self.unplaced(1, 60)
        self.send(status(uptime_s=100))
        self.assertEqual(self.times(), [(1, T - 40, 1)])
        self.assertEqual(self.row("minute")["counter_id"], COUNTER)


class TransactionTest(Case):  # I12
    def test_all_or_nothing(self):
        self.send(status())
        before = copy.deepcopy(self.rows("device"))
        with mock.patch.object(self.ingest, "_place", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.send(golden("minute"), now_s=T + 60)
        self.assertEqual(self.rows("minute"), [])
        self.assertEqual(self.rows("device"), before)
        self.assertTrue(self.new(golden("minute")))


if __name__ == "__main__":
    unittest.main()
