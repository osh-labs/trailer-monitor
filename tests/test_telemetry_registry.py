"""Contract tests for the telemetry registry. Every later slice must pass them.

Run: python3 -m unittest tests.test_telemetry_registry
"""
import json
import os
import tempfile
import unittest

from telemetry import registry

SUFFIXES = ("_v", "_a", "_w", "_wh", "_ah", "_pct", "_c", "_s", "_min", "_dbm", "_kb")
NO_UNIT = {"shunt_alarm_bits", "orion_off_bits", "solar_fault_bits", "orion_state", "solar_state",
           "orion_error", "ac_on", "inverter_cmd", "ac_source"}
AMM = ("avg", "min", "max")


class RegistryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = registry.load()

    def test_valid_and_complete(self):
        g = self.reg
        self.assertEqual(registry.check(g), [])
        self.assertEqual((g.version, len(g.fields), len(g.alarms), len(g.topics), len(g.events)),
                         (1, 43, 19, 10, 12))
        self.assertEqual(sum(f.live for f in g.fields.values()), 12)

    def test_no_name_used_twice(self):
        # json.load alone would hide a duplicate, so look at the raw pairs.
        with open(registry.PATH, encoding="utf-8") as f:
            pairs = json.load(f, object_pairs_hook=list)
        for section, value in pairs:
            if section in ("fields", "alarms", "events", "topics"):
                names = [n for n, _ in value]
                self.assertEqual(len(names), len(set(names)), section)
        names = list(self.reg.fields) + list(self.reg.alarms) + list(self.reg.groups)
        names += registry.TOP_LEVEL_NAMES
        self.assertEqual(len(names), len(set(names)))

    def test_names_end_in_a_unit(self):
        without = {n for n in self.reg.fields if not n.endswith(SUFFIXES)}
        self.assertEqual(without, NO_UNIT)

    def test_no_srne_soc(self):
        soc = [n for n in self.reg.fields if "soc" in n]
        self.assertEqual(soc, ["soc_pct"])
        self.assertEqual(self.reg.fields["soc_pct"].group, "shunt")

    def test_field_values(self):
        f = self.reg.fields
        self.assertEqual(tuple(f["battery_v"]),
                         ("battery_v", "shunt", "V", 3, 0, 20000, "amm", True, AMM))
        self.assertEqual((f["load_a"].lo, f["load_a"].hi, f["load_a"].decimals), (-1000, 40000, 2))
        self.assertEqual((f["ac_on"].decimals, f["ac_on"].lo, f["ac_on"].hi), (None, None, None))
        self.assertEqual(f["time_to_go_min"].lo, -1)

    def test_backfill_set(self):
        got = {f.name: f.backfill for f in self.reg.fields.values() if f.backfill}
        want = {n: AMM for n in ("battery_v", "battery_a", "orion_in_v", "orion_out_a", "pv_w",
                                 "plc_v", "load_a")}
        want.update({n: ("last",) for n in ("soc_pct", "battery_temp_c", "orion_state",
                                            "solar_state", "enclosure_temp_c", "ac_on",
                                            "inverter_cmd")})
        want.update(orion_in_a=("max",), solar_a=("avg",))
        self.assertEqual(got, want)
        for name in got:
            self.assertIsNotNone(self.reg.fields[name].minute, name)

    def test_alarm_defaults_and_sources(self):
        g = self.reg
        without = {a.name for a in g.alarms.values() if a.source is None}
        self.assertEqual(without, {"shunt_lost", "orion_lost", "solar_lost", "pack_offline",
                                   "not_charging"})
        for a in g.alarms.values():
            with self.subTest(a.name):
                if a.source is not None:
                    self.assertIn(a.source, g.fields)
                if a.settable:
                    self.assertTrue(a.lo <= a.raise_ <= a.hi)
        self.assertEqual({a.name for a in g.alarms.values() if not a.settable},
                         {"pack_offline", "shunt_fault", "orion_fault", "solar_fault",
                          "not_charging"})
        self.assertEqual(tuple(g.alarms["low_voltage"]),
                         ("low_voltage", "battery_v", "critical", 12000, 12800, 60, 11000, 12800,
                          True, g.modes))

    def test_alarm_modes(self):
        a = self.reg.alarms
        self.assertEqual(a["runtime_short"].modes, ("event",))
        self.assertEqual(set(a["shore_lost"].modes), {"shore", "storage"})
        self.assertEqual(a["reserve_low"].modes, ("storage",))
        self.assertEqual(set(self.reg.modes) - set(a["no_solar"].modes), {"storage"})

    def test_reserved_names(self):
        g = self.reg
        self.assertLessEqual({"event", "device", "sn", "when", "received", "file", "best_lat",
                              "tower_id", "rssi", "body"}, set(g.reserved_names))
        top = set(registry.TOP_LEVEL_NAMES) | set(g.groups) | set(g.events)
        top |= {n for extra in g.events.values() for n in extra}
        top |= {f.name for f in g.fields.values() if f.live}
        self.assertEqual(top & set(g.reserved_names), set())

    def test_topics(self):
        g = self.reg
        self.assertLessEqual(len({t.notefile for t in g.topics.values()}), 25)
        for name, t in g.topics.items():
            self.assertEqual(t.notefile, name + (".qi" if name.startswith("in_") else ".qo"))
        self.assertEqual(g.topics["in_mode"].suffix, "in/mode")
        self.assertEqual({n for n, t in g.topics.items() if t.retained}, {"status", "config"})
        self.assertEqual({n for n, t in g.topics.items() if t.qos == 0}, {"live"})

    def test_floors_capacity_and_stale_limits(self):
        g = self.reg
        self.assertEqual(set(g.soc_floors), set(g.modes))
        self.assertTrue(all(0 <= s <= 500 for s in g.soc_floors.values()))
        self.assertEqual({m for m, s in g.soc_floors.items() if s != 200}, {"emergency"})
        self.assertEqual(g.soc_floors["emergency"], 100)
        self.assertEqual(g.capacity_ah, 500)
        self.assertEqual((g.stale_s["shunt"], g.stale_s["solar"], g.stale_s["plc"]), (5, 15, 30))

    def test_check_reports_problems(self):
        g = self.reg

        def field(name, **change):
            return g._replace(fields=dict(g.fields, **{name: g.fields[name]._replace(**change)}))

        def alarm(name, **change):
            return g._replace(alarms=dict(g.alarms, **{name: g.alarms[name]._replace(**change)}))

        minute = g.topics["minute"]._replace(notefile="other.qo")
        bad = {
            "unit": field("battery_v", unit="A"),
            "group": field("battery_v", group="pack9"),
            "backfill": field("battery_w", backfill=("avg",)),
            "range": alarm("battery_low", raise_=900),
            "source": alarm("battery_low", source="no_such_field"),
            "missing source": alarm("battery_low", source=None),
            "reserved group": g._replace(groups=g.groups + ("device",)),
            "reserved event": g._replace(events=dict(g.events, session=())),
            "notefile": g._replace(topics=dict(g.topics, minute=minute)),
            "floor": g._replace(soc_floors=dict(g.soc_floors, event=501)),
            "no floor": g._replace(soc_floors={}),
        }
        for what, reg in bad.items():
            with self.subTest(what):
                self.assertTrue(registry.check(reg))

    def test_load_refuses_bad_files(self):
        with open(registry.PATH, encoding="utf-8") as f:
            good = f.read()
        bad = {
            "name twice": good.replace('"battery_w":', '"battery_a":', 1),
            "float": good.replace('"capacity_ah": 500', '"capacity_ah": 500.5'),
            "missing section": good.replace('"stale_s"', '"stale"'),
            "failed check": good.replace('"version": 1', '"version": 2'),
        }
        # Every section with a value of the wrong type.
        for section, value in json.loads(good).items():
            wrongs = [None, [], [[]]]
            if isinstance(value, dict):
                wrongs += [7, "x", {"x": None}]
            for wrong in wrongs:
                bad["%s is %r" % (section, wrong)] = json.dumps(
                    dict(json.loads(good), **{section: wrong}))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "registry.json")
            for what, text in bad.items():
                with self.subTest(what):
                    self.assertNotEqual(text, good)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(text)
                    with self.assertRaises(ValueError):
                        registry.load(path)


if __name__ == "__main__":
    unittest.main()
