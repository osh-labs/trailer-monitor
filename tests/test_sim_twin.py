"""Run: python3 -m unittest tests.test_sim_twin"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim.alarms import Engine  # noqa: E402
from sim.devices import Bank, Sample  # noqa: E402
from sim.model import Inputs, Params, Plant  # noqa: E402
from sim.twin import Twin  # noqa: E402
from telemetry import messages, registry  # noqa: E402

REG = registry.load()
DEVICES = ("shunt", "orion", "solar")
UTC = 1800000000
STEADY = {
    "battery_v": 13000, "battery_a": -3000, "soc_pct": 500,
    "orion_out_v": 13000, "orion_out_a": 0, "solar_a": 0,
}


def problems(kind, record):
    """What stops a record from being sent and read back unchanged."""
    found = messages.check(kind, record)
    if not found and messages.parse(
            kind, messages.build(kind, record)) != record:
        found = ["changed by build and parse"]
    return found


class Rig:
    """A twin fed with scripted values, one second per tick."""

    def __init__(self, nvs=None, devices=DEVICES, mode=None, rtc_valid=False):
        self.nvs = {} if nvs is None else nvs
        if mode:
            self.nvs["mode"] = mode
        self.twin = Twin(REG, self.nvs, rtc_valid)
        self.devices = devices
        self.values = dict(STEADY)
        self.ages = dict.fromkeys(DEVICES + ("plc",), 0)
        self.unavailable = set()
        self.inputs = {"ac_on": False, "inverter_cmd": False}
        self.now_s = 0
        self.out = []  # (second, kind, record)

    def tick(self, count=1):
        for _ in range(count):
            samples = {}
            for f in REG.fields.values():
                if f.group not in self.devices + ("plc",):
                    continue
                age = self.ages[f.group]
                if age is None:
                    s = Sample("never", None, None)
                elif f.name in self.unavailable:
                    s = Sample("unavailable", None, age)
                else:
                    s = Sample("valid", self.values.get(f.name, 0), age)
                samples[f.name] = s
            link_age = {g: self.ages[g] for g in self.devices}
            for o in self.twin.tick(
                    self.now_s * 1000, samples, self.inputs, link_age):
                found = problems(o.kind, o.record)
                if found:
                    raise AssertionError((self.now_s, o.kind, found))
                self.out.append((self.now_s, o.kind, o.record))
            self.now_s += 1
        return self

    def records(self, kind):
        return [r for _, k, r in self.out if k == kind]

    def times(self, kind):
        return [t for t, k, _ in self.out if k == kind]

    def events(self, name):
        return [r for r in self.records("event") if r["event_name"] == name]

    def status(self):
        """Ask for a status at the next tick and return it."""
        self.twin.request_status("connect")
        self.tick()
        return self.records("status")[-1]


class Minute(unittest.TestCase):
    def test_aggregates_and_coverage(self):
        rig = Rig()
        for i in range(60):
            rig.values["battery_v"] = 13000 + i  # sum of i is 1770
            rig.values["battery_a"] = -1000 if i < 45 else -2000
            rig.values["soc_pct"] = 900 - i
            # Solar is silent from second 39; ages up to 15 s are fresh.
            rig.ages["solar"] = max(0, i - 39) * 1000
            rig.values["solar_a"] = 500
            rig.tick()
        rig.tick()
        (t, rec), = [(t, r) for t, k, r in rig.out if k == "minute"]
        self.assertEqual(t, 60)
        self.assertEqual((rec["window_s"], rec["uptime_s"]), (60, 60))
        shunt = rec["shunt"]
        # 1770 / 60 = 29.5, rounded away from zero.
        self.assertEqual(shunt["battery_v"],
                         {"avg": 13030, "min": 13000, "max": 13059})
        # (45 * 1000 + 15 * 2000) / 60 = 1250
        self.assertEqual(shunt["battery_a"],
                         {"avg": -1250, "min": -2000, "max": -1000})
        self.assertEqual(shunt["soc_pct"], 841)
        self.assertEqual((shunt["state"], shunt["age_s"],
                          shunt["coverage_pct"]), ("online", 0, 100))
        # Fresh for 40 + 15 = 55 of 60 s.
        self.assertEqual(rec["solar"]["coverage_pct"], 91)
        self.assertEqual(rec["solar"]["age_s"], 20)
        self.assertEqual(rec["solar"]["solar_a"],
                         {"avg": 500, "min": 500, "max": 500})
        self.assertEqual(rec["not_valid"]["solar_a"],
                         {"state": "stale", "age_s": 20})
        # Load: 45 s at 1500, then 10 s at 2500; 92500 / 55 = 1681.8.
        self.assertEqual(rec["derived"]["load_a"],
                         {"avg": 1682, "min": 1500, "max": 2500})
        self.assertNotIn("totals", rec)
        self.assertNotIn("battery_w", shunt)

    def test_no_valid_sample_is_null_and_listed(self):
        rig = Rig()
        rig.unavailable = {"soc_pct", "battery_v"}
        rig.tick(61)
        rec = rig.records("minute")[0]
        for name in rig.unavailable:
            self.assertIsNone(rec["shunt"][name])
            self.assertEqual(rec["not_valid"][name],
                             {"state": "unavailable", "age_s": 0})

    def test_window_lengths_and_early_close(self):
        rig = Rig(mode="storage").tick(301)
        self.assertEqual(rig.times("minute"), [300])
        self.assertEqual(rig.records("minute")[0]["window_s"], 300)
        rig.tick(19)
        self.assertEqual(rig.twin.set_mode("event"), "applied")
        rig.tick(61)
        got = [(r["mode"], r["window_s"]) for r in rig.records("minute")]
        self.assertEqual(
            got, [("storage", 300), ("storage", 20), ("event", 60)])
        self.assertEqual(rig.times("minute"), [300, 320, 380])
        seqs = [r["seq"] for _, k, r in rig.out if k in ("minute", "event")]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))


class Validity(unittest.TestCase):
    def test_stale(self):
        rig = Rig()
        rig.ages["shunt"] = 5000
        rec = rig.status()
        self.assertEqual(rec["shunt"]["battery_v"], 13000)
        rig.ages["shunt"] = 6000
        rec = rig.status()
        self.assertIsNone(rec["shunt"]["battery_v"])
        self.assertEqual(rec["not_valid"]["battery_v"],
                         {"state": "stale", "age_s": 6})
        self.assertEqual((rec["shunt"]["state"], rec["shunt"]["age_s"]),
                         ("online", 6))
        self.assertIsNone(rig.twin.snapshot()["battery_v"])

    def test_orion_lost_or_not_installed(self):
        rig = Rig()
        rig.values["solar_a"] = 200
        self.assertEqual(rig.status()["derived"]["load_a"], 3200)
        rig.ages["orion"] = 60000
        rec = rig.status()
        self.assertEqual(rec["orion"]["state"], "lost")
        self.assertIsNone(rec["derived"]["load_a"])
        self.assertEqual(rec["not_valid"]["load_a"],
                         {"state": "stale", "age_s": 60})
        event, = rig.events("device_changed")
        self.assertEqual(
            (event["group"], event["state"], event["previous"]),
            ("orion", "lost", "online"))

        rig = Rig(devices=("shunt", "solar"))
        rig.values["solar_a"] = 200
        rec = rig.status()
        self.assertEqual(rec["derived"]["load_a"], 3200)
        self.assertEqual(rec["orion"], {"state": "not_installed"})
        self.assertNotIn("orion_out_a", rec["not_valid"])
        self.assertIsNone(rig.twin.snapshot()["orion_out_a"])

    def test_never_wins_over_other_states(self):
        rig = Rig()
        rig.ages["orion"] = None
        rig.ages["solar"] = 20000
        rec = rig.status()
        self.assertEqual(rec["not_valid"]["load_a"], {"state": "never"})
        self.assertEqual((rec["orion"]["state"], rec["orion"]["age_s"]),
                         ("lost", None))
        self.assertEqual(rig.events("device_changed"), [])

    def test_inputs(self):
        rig = Rig().tick()
        for ac_on, inverter, source in (
                (True, False, "shore"), (True, True, "inverter"),
                (False, True, "none"), (None, False, "unknown")):
            rig.inputs = {"ac_on": ac_on, "inverter_cmd": inverter}
            self.assertEqual(rig.status()["derived"]["ac_source"], source)
        self.assertEqual(rig.records("status")[-1]["not_valid"]["ac_on"],
                         {"state": "unavailable", "age_s": 1})
        self.assertEqual(
            [(e["input"], e["value"]) for e in rig.events("input_changed")],
            [("ac_on", True), ("inverter_cmd", True), ("ac_on", False),
             ("inverter_cmd", False)])


    def test_input_unread_at_the_end_of_a_window(self):
        rig = Rig().tick(50)
        rig.inputs = {}
        rig.tick(11)
        rec = rig.records("minute")[0]
        self.assertIs(rec["inputs"]["ac_on"], False)
        self.assertEqual(rec["not_valid"]["ac_on"],
                         {"state": "unavailable", "age_s": 10})
        rig = Rig()
        rig.inputs = {}
        rig.tick(61)
        rec = rig.records("minute")[0]
        self.assertIsNone(rec["inputs"]["ac_on"])
        self.assertEqual(rec["not_valid"]["ac_on"], {"state": "never"})


class Restart(unittest.TestCase):
    def test_boot_seq_and_totals(self):
        rig = Rig(mode="event").tick(601)
        # 13 V at 30 A for 601 s, stored at the tick of second 600.
        self.assertEqual(rig.nvs["load_wh"], 65)
        rig.tick(600)
        first = dict(rig.nvs)
        self.assertEqual(first["load_wh"], 130)
        rig.tick(300)
        self.assertEqual(rig.nvs["load_wh"], 130)
        rig.twin.stop()
        self.assertEqual(rig.nvs["load_wh"], 162)

        again = Rig(nvs=rig.nvs).tick()
        boot = again.records("event")[0]
        self.assertEqual((boot["event_name"], boot["boot"], boot["seq"]),
                         ("boot", first["boot"] + 1, 1))
        self.assertEqual(boot["uptime_s"], 0)
        rec = again.status()
        self.assertGreaterEqual(rec["totals"]["load_wh"], 162)
        self.assertEqual(rec["totals"]["reset_count"], 0)
        self.assertEqual(rec["system"]["counter_id"], first["counter_id"])
        self.assertEqual(rec["mode"], "event")

    def test_totals_never_decrease(self):
        rig = Rig()
        rig.values["battery_a"] = 3000  # no charger: a negative load
        rig.tick(1200)
        self.assertEqual(rig.status()["totals"]["load_wh"], 0)


class Clock(unittest.TestCase):
    def test_network(self):
        rig = Rig().tick(10)
        rec = rig.status()
        self.assertIsNone(rec["time"])
        self.assertIs(rec["time_uncertain"], True)
        rig.twin.set_clock(UTC, "network")
        rec = rig.status()
        self.assertEqual((rec["time"], rec["time_uncertain"]), (UTC, False))
        event, = rig.events("clock_set")
        self.assertEqual((event["source"], event["step_s"]), ("network", 0))
        rig.tick(9)
        self.assertEqual(rig.status()["time"], UTC + 10)
        rig.twin.set_clock(UTC + 14, "network")  # 3 s ahead
        self.assertEqual(rig.status()["time"], UTC + 14)
        self.assertEqual(rig.events("clock_set")[-1]["step_s"], 3)

    def test_rtc(self):
        rig = Rig(rtc_valid=True)
        rig.twin.set_clock(UTC, "rtc")
        rec = rig.status()
        self.assertEqual((rec["time"], rec["time_uncertain"]), (UTC, True))
        rig = Rig(rtc_valid=False)
        rig.twin.set_clock(UTC, "rtc")
        self.assertIsNone(rig.status()["time"])


class Mode(unittest.TestCase):
    def test_status_follows_within_5_s(self):
        rig = Rig(mode="shore")
        rig.status()
        rig.twin.set_mode("event")
        rig.tick(5)
        self.assertEqual(rig.times("status"), [0, 5])
        rec = rig.records("status")[-1]
        self.assertEqual((rec["mode"], rec["reason"]), ("event", "change"))
        self.assertEqual(rig.nvs["mode"], "event")

    def test_remote(self):
        rig = Rig(mode="event").tick()
        self.assertEqual(rig.twin.set_mode("storage", "remote", 7003),
                         "applied")
        rig.tick()
        event, = rig.events("mode_changed")
        self.assertEqual(
            [event[n] for n in ("mode", "previous", "source", "request")],
            ["storage", "event", "remote", 7003])
        for name, result in (("bypass", "not_allowed"),
                             ("party", "unknown_mode")):
            self.assertEqual(rig.twin.set_mode(name, "remote", 7004), result)
            rig.tick()
            event = rig.events("request_rejected")[-1]
            self.assertEqual((event["request"], event["result"]),
                             (7004, result))
        self.assertEqual(rig.twin.mode, "storage")
        self.assertEqual(len(rig.events("mode_changed")), 1)
        self.assertEqual(rig.twin.set_mode("bypass"), "applied")
        rig.tick()
        self.assertNotIn("request", rig.events("mode_changed")[-1])
        with self.assertRaises(ValueError):
            rig.twin.set_mode("event", "remote")


class Runtime(unittest.TestCase):
    def runtimes(self, rig):
        got = rig.status()["derived"]
        return got["runtime_15_min"], got["runtime_60_min"]

    def test_floors(self):
        rig = Rig(mode="event").tick(3600)
        self.assertEqual(self.runtimes(rig), (300, 300))
        rig.twin.set_mode("emergency")
        self.assertEqual(self.runtimes(rig), (400, 400))
        rig.twin.set_mode("event")
        rig.values["soc_pct"] = 200
        self.assertEqual(self.runtimes(rig), (0, 0))
        rig.unavailable = {"soc_pct"}
        self.assertEqual(self.runtimes(rig), (None, None))
        self.assertEqual(
            rig.records("status")[-1]["not_valid"]["runtime_15_min"],
            {"state": "unavailable", "age_s": 0})

    def test_windows_and_no_load(self):
        rig = Rig(mode="event").tick(2700)
        rig.values["battery_a"] = -6000
        rig.tick(899)
        # 15 min at 60 A; 60 min at (45 * 30 + 15 * 60) / 60 = 37.5 A.
        self.assertEqual(self.runtimes(rig), (150, 240))
        rig = Rig(mode="event")
        rig.values["battery_a"] = 0
        self.assertEqual(self.runtimes(rig), (-1, -1))

    def test_time_to_full(self):
        rig = Rig()
        self.assertEqual(rig.status()["derived"]["time_to_full_min"], -1)
        rig.values["battery_a"] = 2500  # 250 Ah at 25 A
        self.assertEqual(rig.status()["derived"]["time_to_full_min"], 600)


class Schedule(unittest.TestCase):
    def test_status_interval(self):
        rig = Rig().tick(901)
        self.assertEqual(rig.times("status"), [300, 600, 900])
        self.assertEqual({r["reason"] for r in rig.records("status")},
                         {"interval"})

    def test_live(self):
        rig = Rig().tick(10)
        rig.twin.request_live(10000)
        rig.tick(700)
        self.assertEqual(rig.times("live"), list(range(10, 610, 5)))
        rec = rig.records("live")[0]
        for f in REG.fields.values():
            self.assertEqual(f.name in rec, f.live, f.name)
        self.assertNotIn("seq", rec)
        rig.twin.request_live(710000)
        self.assertEqual(rig.status()["system"]["live_s_left"], 600)

    def test_final_status_once(self):
        rig = Rig().tick()
        rig.values["soc_pct"] = 100
        rig.tick(20)
        event, = rig.events("final_status")
        self.assertEqual(event["soc_pct"], 100)
        self.assertEqual([r["reason"] for r in rig.records("status")],
                         ["final"])

    def test_alarm_hook(self):
        rig = Rig(mode="event")
        calls = []

        def hook(now_s, snapshot, mode, states):
            calls.append((now_s, snapshot["soc_pct"], mode, states["orion"]))
            if now_s != 3:
                return []
            return [{"event_name": "alarm_raised", "alarm": "battery_low",
                     "level": "warning", "value": 399, "threshold": 400}]

        rig.twin.alarm_hook = hook
        rig.twin.active_alarms = lambda: (
            {"battery_low": ("warning", 3)} if len(calls) > 3 else {})
        rig.tick(61)
        self.assertEqual(calls[0], (0, 500, "event", "online"))
        event, = rig.events("alarm_raised")
        self.assertEqual((event["value"], event["uptime_s"]), (399, 3))
        self.assertEqual(rig.times("status"), [3])
        self.assertEqual(rig.records("status")[0]["reason"], "alarm")
        self.assertEqual(rig.records("minute")[0]["alarms"],
                         {"battery_low": True})
        self.assertEqual(rig.status()["alarms"],
                         {"battery_low": {"level": "warning",
                                          "active_s": 58}})


class WithBank(unittest.TestCase):
    def test_plant_run(self):
        plant = Plant(Params(start_s=43200), 1)
        bank = Bank(dict.fromkeys(DEVICES, True))
        twin = Twin(REG, {"mode": "event"}, False)
        inputs = Inputs(inverter_cmd=True, ac_load_w=500)
        out = []
        for now in range(0, 601000, 1000):
            s = plant.step(inputs)
            bank.update(s, now)
            out += twin.tick(
                now, bank.sample(now),
                {"ac_on": s.ac_on, "inverter_cmd": inputs.inverter_cmd},
                {g: bank.link_age_ms(g, now) for g in DEVICES})
        kinds = [o.kind for o in out]
        self.assertEqual((kinds.count("minute"), kinds.count("status"),
                          kinds.count("event")), (10, 2, 1))
        for kind, rec in out:
            self.assertEqual(rec["message"], kind)
            self.assertFalse(set(rec) & set(REG.reserved_names))
            if kind == "minute":
                self.assertEqual(rec["not_valid"], {})
                self.assertEqual(rec["solar"]["coverage_pct"], 100)
            if kind == "status":
                self.assertEqual(rec["not_valid"], {
                    "orion_temp_c": {"state": "never"},
                    "solar_battery_temp_c": {"state": "never"}})
                for f in REG.fields.values():
                    value = rec[f.group][f.name]
                    if f.lo is not None and value is not None:
                        self.assertTrue(f.lo <= value <= f.hi, f.name)

    def run_all_states(self, devices):
        """Drive a low battery through faults, modes, and a clock setting."""
        plant = Plant(Params(start_s=43200, start_soc_ppm=108000), 1)
        bank = Bank({g: g in devices for g in DEVICES})
        twin = Twin(REG, {}, False)
        engine = Engine(REG)
        twin.alarm_hook = engine.update
        twin.active_alarms = engine.active
        inputs = Inputs(inverter_cmd=True, ac_load_w=2000)
        actions = {
            20: lambda: twin.set_mode("event"),
            100: lambda: bank.set_fault("shunt_unsynced", True),
            200: lambda: bank.set_fault("shunt_unsynced", False),
            250: lambda: twin.request_live(250000),
            900: lambda: twin.set_clock(UTC, "network"),
            950: lambda: twin.set_mode("storage", "remote", 1),
            960: lambda: twin.set_mode("bypass", "remote", 2),
            1000: lambda: setattr(inputs, "inverter_cmd", False),
            1100: lambda: setattr(inputs, "shore", True),
            1300: lambda: twin.set_mode("shore"),
            1400: lambda: twin.request_live(1400000),
        }
        for n, group in enumerate(DEVICES):
            for at, on in ((300 + 200 * n, True), (450 + 200 * n, False)):
                actions[at] = (lambda name=group + "_lost", on=on:
                               bank.set_fault(name, on))
        out = []
        for now_s in range(1500):
            now = now_s * 1000
            if now_s in actions:
                actions[now_s]()
            s = plant.step(inputs)
            if now_s:  # nothing has been received at the first tick
                bank.update(s, now)
            if now_s in (0, 5):
                twin.request_status("connect")
            out += twin.tick(
                now, bank.sample(now),
                {"ac_on": s.ac_on, "inverter_cmd": inputs.inverter_cmd},
                {g: bank.link_age_ms(g, now) for g in devices})
        return out

    def test_every_record_is_a_valid_message(self):
        for devices in (DEVICES, ("orion", "solar"), ("shunt", "solar"),
                        ("shunt", "orion"), ()):
            with self.subTest(devices=devices):
                out = self.run_all_states(devices)
                for kind, rec in out:
                    self.assertEqual(problems(kind, rec), [], rec)

                # The run reached the cases it is meant to cover.
                self.assertEqual({o.kind for o in out},
                                 {"minute", "status", "live", "event"})
                self.assertEqual({r["time"] is None for _, r in out},
                                 {True, False})
                raised = {r["alarm"] for _, r in out
                          if r.get("event_name") == "alarm_raised"}
                cleared = {r["alarm"] for _, r in out
                           if r.get("event_name") == "alarm_cleared"}
                lost = {g + "_lost" for g in devices}
                self.assertLessEqual(lost | {"shore_lost"}, raised)
                self.assertLessEqual(lost | {"shore_lost"}, cleared)
                self.assertIn(True, [bool(r["alarms"]) for k, r in out
                                     if k == "status"])
                states = {e["state"] for _, r in out
                          for e in r.get("not_valid", {}).values()}
                self.assertIn("never", states)
                if devices:
                    self.assertIn("stale", states)
                if "shunt" in devices:
                    self.assertIn("unavailable", states)
                    self.assertIn("final_status", {
                        r.get("event_name") for _, r in out})


if __name__ == "__main__":
    unittest.main()
