"""Contract tests for messages and golden files. Every later slice must pass them.

Run: python3 -m unittest tests.test_telemetry_messages
"""
import copy
import json
import os
import unittest

from sim import alarms
from telemetry import messages, registry

REG = registry.load()
VECTORS = os.path.join(os.path.dirname(messages.__file__), "vectors")
LENGTHS = {"minute": 1004, "status": 1411, "live": 355, "event": 217, "config": 846,
           "backfill_minute": 861, "in_live": 105, "in_thresholds": 182, "in_mode": 122}
HEAD = ("v", "boot", "seq", "time", "time_uncertain", "uptime_s")


def golden(kind):
    with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
        return json.load(f)


def record(kind):
    return golden(kind)["record"]


def event(**names):
    head = {n: v for n, v in record("event").items() if n in HEAD}
    return dict(head, message="event", **names)


def place(rec, name):
    """Return the object that holds a field."""
    return rec if name in rec else rec[REG.fields[name].group]


class MessagesTest(unittest.TestCase):
    def assert_round_trip(self, kind, rec):
        self.assertEqual(messages.check(kind, rec), [])
        text = messages.build(kind, rec)
        self.assertEqual(messages.parse(kind, text), rec)
        self.assertNotIn("[", text)
        self.assertLessEqual(len(text.encode()), messages.LIMIT)
        return text

    def assert_refused(self, kind, rec):
        with self.assertRaises(ValueError):
            messages.build(kind, rec)
        self.assertNotEqual(messages.check(kind, rec), [])

    def test_golden(self):
        self.assertEqual({n[:-5] for n in os.listdir(VECTORS)}, set(LENGTHS))
        for kind, length in LENGTHS.items():
            with self.subTest(kind):
                g = golden(kind)
                self.assertEqual(g["kind"], kind)
                self.assertEqual(self.assert_round_trip(kind, g["record"]), g["text"])
                self.assertEqual(len(g["text"].encode()), length)
                self.assertEqual(json.loads(g["text"])["message"], kind)

    def test_order_does_not_depend_on_the_record(self):
        def backwards(o):
            return {k: backwards(o[k]) for k in reversed(list(o))} if isinstance(o, dict) else o
        for kind in LENGTHS:
            g = golden(kind)
            self.assertEqual(messages.build(kind, backwards(g["record"])), g["text"])

    def test_fixed_decimals(self):
        rec = record("live")
        rec.update(battery_v=13012, battery_a=-5, soc_pct=0, ac_on=False)
        text = self.assert_round_trip("live", rec)
        for part in ('"battery_v":13.012,', '"battery_a":-0.05,', '"soc_pct":0.0,', '"ac_on":false,'):
            self.assertIn(part, text)

    def test_unavailable_soc(self):
        for kind in ("minute", "status", "live"):
            rec = record(kind)
            place(rec, "soc_pct")["soc_pct"] = None
            self.assert_refused(kind, rec)
            rec["not_valid"]["soc_pct"] = {"state": "unavailable", "age_s": 3}
            self.assertIn('"soc_pct":null', self.assert_round_trip(kind, rec))

    def test_never_received_has_no_value(self):
        for kind in ("minute", "status", "live", "backfill_minute"):
            rec = record(kind)
            rec["not_valid"]["soc_pct"] = {"state": "never"}
            self.assert_refused(kind, rec)

    def test_not_valid_decides(self):
        rec = record("live")
        rec["not_valid"]["soc_pct"] = {"state": "stale", "age_s": 9}
        self.assertNotEqual(messages.check("live", rec), [])
        self.assertIsNone(messages.parse("live", messages.build("live", rec))["soc_pct"])
        # In a minute record, part of the window may have been valid.
        rec = record("minute")
        rec["not_valid"]["battery_v"] = {"state": "stale", "age_s": 9}
        self.assert_round_trip("minute", rec)

    def test_unknown_names(self):
        for kind in LENGTHS:
            g = golden(kind)
            got = messages.parse(kind, '{"new":{"x":1.5},' + g["text"][1:])
            self.assertEqual(got.pop("_unknown"), {"new": {"x": "1.5"}})
            self.assertEqual(got, g["record"])
        text = golden("status")["text"].replace('"shunt":{', '"shunt":{"new_v":1,')
        got = messages.parse("status", text)
        self.assertEqual(got["_unknown"], {"shunt.new_v": 1})
        self.assertEqual(messages.build("status", got), golden("status")["text"])
        self.assert_refused("live", dict(record("live"), new=1))

    def test_missing_value_is_none(self):
        text = golden("live")["text"].replace('"soc_pct":87.3,', "")
        self.assertIsNone(messages.parse("live", text)["soc_pct"])
        text = golden("status")["text"].replace('"battery_v":13.020,', "")
        self.assertIsNone(messages.parse("status", text)["shunt"]["battery_v"])
        rec = record("status")
        del rec["shunt"]["battery_v"]
        self.assert_refused("status", rec)

    def test_wrong_message_name(self):
        for kind in LENGTHS:
            self.assert_refused(kind, dict(record(kind), message="other"))
        self.assertRaises(ValueError, messages.build, "other", record("live"))

    def test_wrong_types(self):
        for value in ("87", True, {}, [1]):
            self.assert_refused("live", dict(record("live"), soc_pct=value))
        self.assert_refused("live", dict(record("live"), ac_on=1))
        self.assert_refused("live", dict(record("live"), mode=1))
        self.assertNotEqual(messages.check("live", dict(record("live"), mode="party")), [])

    def test_range_of_each_field(self):
        for f in REG.fields.values():
            if f.lo is None:
                continue
            for kind in ("minute", "status", "live", "backfill_minute"):
                if name_missing(record(kind), f.name):
                    continue
                lo, hi = f.lo, f.hi
                if kind == "backfill_minute" and f.name == "battery_a":
                    lo, hi = -32767, 32767
                elif kind == "backfill_minute" and f.name == "enclosure_temp_c":
                    lo, hi = -40, 100
                parts = place(record(kind), f.name)[f.name]
                for part in parts if isinstance(parts, dict) else (None,):
                    for value, ok in ((lo, 1), (hi, 1), (lo - 1, 0), (hi + 1, 0)):
                        rec = record(kind)
                        rec["not_valid"].pop(f.name, None)
                        where, at = place(rec, f.name), f.name
                        if part:
                            where, at = where[f.name], part
                        where[at] = value
                        with self.subTest(kind=kind, field=f.name, part=part, value=value):
                            self.assertEqual(messages.check(kind, rec) == [], bool(ok))

    def test_range_of_other_numbers(self):
        for kind, path, value in (
                ("live", "v", 2), ("live", "boot", 0), ("live", "uptime_s", -1),
                ("minute", "seq", 0), ("minute", "window_s", 301),
                ("minute", "shunt.coverage_pct", 101), ("status", "solar.age_s", -1),
                ("status", "system.live_s_left", 601), ("config", "reserve_target_pct", 1001),
                ("config", "thresholds.battery_low.raise", 199),
                ("config", "thresholds.battery_cold.raise", 16),
                ("config", "thresholds.soc_not_synced.raise", 121),
                ("in_thresholds", "thresholds.battery_low.delay_s", 3601)):
            rec = where = record(kind)
            *above, last = path.split(".")
            for name in above:
                where = where[name]
            where[last] = value
            with self.subTest(path):
                self.assertEqual(messages.check(kind, rec), [path + ": out of range"])

    def test_not_installed(self):
        for kind in ("minute", "status"):
            rec = record(kind)
            rec["orion"] = {"state": "not_installed"}
            rec["not_valid"].pop("orion_temp_c", None)
            self.assertIn('"orion":{"state":"not_installed"}', self.assert_round_trip(kind, rec))
        self.assert_round_trip("backfill_minute", messages.reduce(dict(
            record("minute"), orion={"state": "not_installed"})))
        rec = record("live")
        del rec["orion_in_v"], rec["orion_out_a"]
        self.assertNotIn("orion", self.assert_round_trip("live", rec))

    def test_largest_status_fits(self):
        # Every value of every group but the totals is lost, with the longest state
        # word, and all alarms are active, even those of different modes. Counters
        # have their largest value.
        most = 2 ** 32 - 1
        rec = dict(record("status"), boot=most, uptime_s=most, mode="vehicle_charge")
        for group in registry.DEVICE_GROUPS:
            rec[group].update(state="lost", age_s=most)
        for f in REG.fields.values():
            if f.group == "totals":
                rec["totals"][f.name] = f.hi
            else:
                rec[f.group][f.name] = None
                rec["not_valid"][f.name] = {"state": "unavailable", "age_s": most}
        rec["totals"]["reset_count"] = most
        rec["system"].update(counter_id=most, backfill_waiting=most, backfill_lost=most,
                             live_s_left=600)
        names = set(REG.alarms) - set(alarms.NEVER_RAISED)
        self.assertEqual(len(names), 17)
        rec["alarms"] = {n: {"level": REG.alarms[n].level or alarms.FAULT_LEVEL,
                             "active_s": most} for n in names}
        self.assertEqual(len(self.assert_round_trip("status", rec)), 4634)

    def test_clock_never_set(self):
        rec = dict(record("live"), time=None, time_uncertain=True)
        self.assertIn('"time":null', self.assert_round_trip("live", rec))
        self.assert_refused("in_live", dict(record("in_live"), expires=None))

    def test_events(self):
        for names in (
                dict(event_name="alarm_raised", alarm="orion_fault", level="warning", value=26,
                     fault_code=26),
                dict(event_name="alarm_raised", alarm="shunt_lost", level="warning", value=60,
                     threshold=60),
                dict(event_name="alarm_raised", alarm="shore_lost", level="warning", value=60,
                     threshold=60),
                dict(event_name="alarm_raised", alarm="soc_not_synced", level="information",
                     value=20161, threshold=20160),
                dict(event_name="alarm_raised", alarm="reserve_low", level="warning", value=699,
                     threshold=700),
                dict(event_name="alarm_cleared", alarm="low_voltage", level="critical",
                     value=12801, active_s=90),
                dict(event_name="mode_changed", mode="shore", previous="event", source="local"),
                dict(event_name="request_rejected", request=1, result="not_allowed"),
                dict(event_name="device_changed", group="orion", state="lost", previous="online"),
                dict(event_name="input_changed", input="ac_on", value=False),
                dict(event_name="boot", reset_reason="power_on", firmware="0.3.0"),
                dict(event_name="clock_set", source="network", step_s=-4),
                dict(event_name="link_restored", outage_s=3600, waiting=60),
                dict(event_name="buffer_overflow", lost=5),
                dict(event_name="thresholds_changed", request=7001, revision=3),
                dict(event_name="final_status", soc_pct=100)):
            with self.subTest(names["event_name"], alarm=names.get("alarm")):
                rec = event(**names)
                self.assert_round_trip("event", rec)
                self.assert_round_trip("backfill_event", dict(rec, message="backfill_event"))
                for name in names:
                    self.assert_refused("event", {n: v for n, v in rec.items() if n != name})
        remote = event(event_name="mode_changed", mode="storage", previous="event",
                       source="remote", request=7003)
        self.assertEqual(len(self.assert_round_trip("event", remote)), 216)

    def test_alarm_engine_events(self):
        engine = alarms.Engine(REG)
        online = dict.fromkeys(registry.DEVICE_GROUPS, "online")
        low = {"soc_pct": 200, "battery_v": 11000, "battery_temp_c": 0, "enclosure_temp_c": 450,
               "since_full_charge_min": 200000, "ac_on": False, "inverter_cmd": False,
               "shunt_alarm_bits": 1, "orion_error": 26, "solar_fault_bits": 4}
        good = {"soc_pct": 900, "battery_v": 13200, "battery_temp_c": 20, "enclosure_temp_c": 200,
                "since_full_charge_min": 0, "ac_on": True, "inverter_cmd": False,
                "shunt_alarm_bits": 0, "orion_error": 0, "solar_fault_bits": 0}
        seen = set()
        for now in range(700):
            for body in engine.update(now, low if now < 400 else good, "storage", online):
                seen.add((body["event_name"], body["alarm"]))
                self.assert_round_trip("event", event(**body))
        self.assertEqual(len(seen), 22)  # 11 alarms, raised and cleared

    def test_threshold_requests(self):
        text = golden("in_thresholds")["text"]
        engine = alarms.Engine(REG)

        def answer(old, new):
            return engine.apply(messages.parse("in_thresholds", text.replace(old, new)))[0]
        self.assertEqual(answer("35.0", "35"), "applied")
        self.assertEqual(engine.thresholds()["battery_low"]["raise"], 350)
        self.assertEqual(answer("35.0", "3.5e1"), "applied")
        self.assertEqual(answer("battery_low", "no_such_alarm"), "unknown_alarm")
        self.assertEqual(answer("battery_low", "orion_fault"), "not_allowed")
        for bad in ("35.05", '"35.0"', "true", "1e999999999", "1e-999999999"):
            self.assertEqual(answer("35.0", bad), "malformed", bad)
        part = messages.parse("in_thresholds", text.replace('"clear":40.0,', ""))
        self.assert_round_trip("in_thresholds", part)

    def test_config_answers(self):
        rec = dict(record("config"), result="unknown_alarm",
                   rejected={"no_such_alarm": "unknown_alarm"})
        self.assert_round_trip("config", rec)
        self.assert_round_trip("config", dict(record("config"), request=None, result=None))

    def test_not_an_object(self):
        for text in ("", "[]", "1", "null", "{", '{"v":NaN}', "[" * 100000):
            self.assertRaises(ValueError, messages.parse, "in_live", text)
        self.assertNotEqual(messages.check("live", None), [])

    def test_reduce(self):
        rec = record("minute")
        before = copy.deepcopy(rec)
        self.assertEqual(messages.reduce(rec), record("backfill_minute"))
        self.assertEqual(rec, before)
        for tenths, whole in ((294, 29), (295, 30), (-4, 0), (-5, -1), (-14, -1), (-15, -2)):
            rec["plc"]["enclosure_temp_c"] = tenths
            self.assertEqual(messages.reduce(rec)["plc"]["enclosure_temp_c"], whole)
        rec["shunt"]["battery_a"] = {"avg": -32768, "min": -50000, "max": 40000}
        rec["shunt"]["soc_pct"] = rec["solar"]["pv_w"] = rec["solar"]["pv_v"] = None
        for name in ("soc_pct", "pv_w", "pv_v"):
            rec["not_valid"][name] = {"state": "stale", "age_s": 40}
        got = messages.reduce(rec)
        self.assertEqual(got["shunt"]["battery_a"], {"avg": -32767, "min": -32767, "max": 32767})
        self.assertEqual(got["not_valid"], {n: {"state": "stale"} for n in ("soc_pct", "pv_w")})
        self.assert_round_trip("backfill_minute", got)

    def test_topics(self):
        self.assertEqual(set(messages.KINDS), set(REG.topics))
        self.assertEqual(messages.topic("demo1", "minute"), "tm/demo1/minute")
        self.assertEqual(messages.topic("demo1", "in_live"), "tm/demo1/in/live")
        for label in ("", "a/b", "+", "#"):
            self.assertRaises(ValueError, messages.topic, label, "minute")


def name_missing(rec, name):
    return name not in rec and name not in rec.get(REG.fields[name].group, {})


if __name__ == "__main__":
    unittest.main()
