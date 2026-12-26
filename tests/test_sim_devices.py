"""Run: python3 -m unittest tests.test_sim_devices"""
import os
import sys
import unittest
from dataclasses import replace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim.devices import Bank, Sample  # noqa: E402
from sim.model import Inputs, Params, Plant  # noqa: E402
from telemetry import registry  # noqa: E402

ALL = {"shunt": True, "orion": True, "solar": True}
NEEDS_SYNC = ("soc_pct", "consumed_ah", "time_to_go_min")
NOT_SENT = {"orion_temp_c", "solar_battery_temp_c"}
FIELDS = registry.load().fields
BASE = Plant(Params(), 1).state


def names(*groups):
    return {f.name for f in FIELDS.values() if f.group in groups}


def values(bank, now_ms):
    return {n: s.value for n, s in bank.sample(now_ms).items()}


class Timing(unittest.TestCase):
    def test_never_before_first_refresh(self):
        bank = Bank(ALL)
        got = bank.sample(0)
        self.assertEqual(set(got), names("shunt", "orion", "solar", "plc"))
        self.assertEqual(set(got.values()), {Sample("never", None, None)})
        for group in ("shunt", "orion", "solar", "plc"):
            self.assertIsNone(bank.link_age_ms(group, 0))

    def test_refresh_periods(self):
        bank = Bank(ALL)
        oldest = {"battery_v": 0, "orion_out_a": 0, "pv_w": 0}
        for now in range(0, 20000, 100):
            if now % 1000 == 0:
                bank.update(BASE, now)
            got = bank.sample(now)
            for name in oldest:
                oldest[name] = max(oldest[name], got[name].age_ms)
        self.assertEqual(
            oldest, {"battery_v": 900, "orion_out_a": 900, "pv_w": 4900})

    def test_solar_holds_its_value_between_polls(self):
        bank = Bank(ALL)
        bank.update(replace(BASE, pv_w=100), 0)
        bank.update(replace(BASE, pv_w=200), 4000)
        self.assertEqual(bank.sample(4000)["pv_w"], Sample("valid", 100, 4000))
        bank.update(replace(BASE, pv_w=200), 5000)
        self.assertEqual(bank.sample(5000)["pv_w"], Sample("valid", 200, 0))


class Faults(unittest.TestCase):
    def test_unsynced(self):
        bank = Bank(ALL)
        bank.set_fault("shunt_unsynced", True)
        bank.update(BASE, 0)
        got = bank.sample(300)
        for name in NEEDS_SYNC:
            self.assertEqual(got[name], Sample("unavailable", None, 300))
        self.assertEqual(got["battery_v"].state, "valid")
        bank.set_fault("shunt_unsynced", False)
        bank.update(BASE, 1000)
        got = bank.sample(1000)
        self.assertEqual(got["soc_pct"], Sample("valid", 700, 0))
        self.assertEqual({got[n].state for n in NEEDS_SYNC}, {"valid"})

    def test_lost_device_ages_and_returns(self):
        for group, name in (("shunt", "battery_v"), ("orion", "orion_out_v"),
                            ("solar", "pv_v")):
            with self.subTest(group):
                bank = Bank(ALL)
                bank.update(BASE, 0)
                before = bank.sample(0)[name].value
                bank.set_fault(group + "_lost", True)
                for now in range(1000, 91000, 1000):
                    bank.update(replace(BASE, batt_mv=12000, pv_mv=5000), now)
                self.assertEqual(
                    bank.sample(90000)[name], Sample("valid", before, 90000))
                self.assertEqual(bank.link_age_ms(group, 90000), 90000)
                self.assertEqual(bank.link_age_ms("plc", 90000), 0)
                bank.set_fault(group + "_lost", False)
                bank.update(BASE, 91000)
                self.assertEqual(bank.link_age_ms(group, 91000), 0)

    def test_lost_from_the_start_is_never(self):
        bank = Bank(ALL)
        bank.set_fault("orion_lost", True)
        bank.update(BASE, 0)
        self.assertEqual(
            bank.sample(9000)["orion_out_a"], Sample("never", None, None))
        self.assertIsNone(bank.link_age_ms("orion", 9000))

    def test_unknown_names(self):
        with self.assertRaises(ValueError):
            Bank(ALL).set_fault("plc_lost", True)
        with self.assertRaises(ValueError):
            Bank(dict(ALL, heater=True))
        with self.assertRaises(ValueError):
            Bank(ALL).link_age_ms("heater", 0)

    def test_not_installed_is_absent(self):
        bank = Bank(dict(ALL, orion=False))
        bank.update(BASE, 0)
        self.assertEqual(set(bank.sample(0)), names("shunt", "solar", "plc"))
        self.assertIsNone(bank.link_age_ms("orion", 0))


class Values(unittest.TestCase):
    def test_resolution(self):
        bank = Bank(ALL)
        bank.update(replace(
            BASE, batt_mv=13020, batt_ma=-41204, soc_ppm=873000, batt_mc=17600,
            orion_in_mv=13486, orion_in_ma=31449, orion_out_ma=31996,
            orion_cs=3, pv_mv=38149, pv_ma=11004, pv_w=412, sol_ma=31096,
            sol_cs=2, encl_mc=29040, plc_mv=12994), 0)
        got = values(bank, 0)
        want = {
            "battery_v": 13020, "battery_a": -4120, "battery_w": -536,
            "soc_pct": 873, "consumed_ah": -635, "time_to_go_min": 635,
            "battery_temp_c": 18, "orion_in_v": 1349, "orion_in_a": 314,
            "orion_in_w": 424, "orion_out_v": 13020, "orion_out_a": 3200,
            "orion_state": 3, "orion_off_bits": 0, "pv_v": 381, "pv_a": 1100,
            "pv_w": 412, "solar_a": 3110, "solar_state": 2, "plc_v": 1299,
            "enclosure_temp_c": 290,
        }
        self.assertEqual({n: got[n] for n in want}, want)

    def test_counters(self):
        bank = Bank(ALL)
        flow = replace(BASE, batt_mv=12000, sol_ma=10000, t_s=0)
        bank.update(replace(flow, batt_ma=10000), 0)
        bank.set_fault("shunt_lost", True)  # the shunt itself keeps counting
        bank.update(replace(flow, batt_ma=10000, t_s=3600), 3600000)
        self.assertEqual(values(bank, 0)["solar_today_wh"], 120)
        bank.set_fault("shunt_lost", False)
        bank.update(replace(flow, batt_ma=-20000, t_s=7200), 7200000)
        got = values(bank, 7200000)
        self.assertEqual(got["shunt_charged_wh"], 120)
        self.assertEqual(got["shunt_discharged_wh"], 240)
        self.assertEqual(got["since_full_charge_min"], 120)
        self.assertEqual(got["solar_today_wh"], 240)
        bank.update(replace(flow, soc_ppm=1000000, sol_ma=0, t_s=86400),
                    86400000)
        got = values(bank, 86400000)
        self.assertEqual(got["since_full_charge_min"], 0)
        self.assertEqual(got["solar_today_wh"], 0)
        self.assertEqual(got["time_to_go_min"], -1)

    def check_ranges(self, bank, now):
        for name, s in bank.sample(now).items():
            if name in NOT_SENT:
                self.assertEqual(s.state, "never", name)
                continue
            f = FIELDS[name]
            self.assertEqual(s.state, "valid", name)
            self.assertIs(type(s.value), int, name)
            self.assertTrue(f.lo <= s.value <= f.hi, (name, s.value))

    def test_every_value_in_range_over_a_plant_run(self):
        plant, bank = Plant(Params(start_s=10 * 3600), 1), Bank(ALL)
        phases = (
            (Inputs(shore=True), 4 * 3600),
            (Inputs(inverter_cmd=True, ac_load_w=1500, ambient_mc=45000), 7200),
            (Inputs(vehicle=True, ambient_mc=-25000, cloud_pct=80), 7200),
        )
        now = 0
        for inputs, steps in phases:
            for _ in range(steps):
                bank.update(plant.step(inputs), now)
                if now % 60000 == 0:
                    self.check_ranges(bank, now)
                now += 1000

    def test_extremes_stay_in_range(self):
        for ma in (-900000, -1, 0, 900000):
            bank = Bank(ALL)
            bank.update(replace(
                BASE, batt_ma=ma, batt_mv=30000, batt_mc=ma, encl_mc=ma,
                pv_w=5000, sol_ma=90000, orion_out_ma=90000,
                orion_in_mv=30000, orion_in_ma=90000, plc_mv=50000), 0)
            self.check_ranges(bank, 0)


if __name__ == "__main__":
    unittest.main()
