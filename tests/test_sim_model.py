"""Run: python3 -m unittest tests.test_sim_model"""
import os
import sys
import unittest
from dataclasses import astuple, replace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim import fixedpoint as fp  # noqa: E402
from sim.model import Inputs, Params, Plant  # noqa: E402

NOON = 12 * 3600


def run(plant, inputs, steps):
    return [plant.step(inputs) for _ in range(steps)]


def one(inputs, seed=1, **params):
    return Plant(Params(**params), seed).step(inputs)


class FixedPoint(unittest.TestCase):
    def test_div_round(self):
        cases = [(5, 2, 3), (-5, 2, -3), (4, 3, 1), (-4, 3, -1), (5, -2, -3)]
        for num, den, want in cases:
            self.assertEqual(fp.div_round(num, den), want)

    def test_interp(self):
        table = ((0, 0), (10, 100), (20, 50))
        for x, want in [(-1, 0), (5, 50), (10, 100), (15, 75), (99, 50)]:
            self.assertEqual(fp.interp(table, x), want)


class Charge(unittest.TestCase):
    def check_run(self, plant, phases):
        start, total = plant.stored_mas, 0
        for inputs, steps in phases:
            for s in run(plant, inputs, steps):
                total += s.batt_ma
                self.assertTrue(0 <= s.soc_ppm <= 1000000)
                self.assertTrue(0 <= s.true_soc_ppm <= 1000000)
                self.assertTrue(0 <= s.orion_out_ma <= 32000)
        self.assertEqual(plant.stored_mas - start, total)

    def test_sum_of_current_is_change_in_charge(self):
        self.check_run(Plant(Params(start_s=NOON), 1), [
            (Inputs(inverter_cmd=True, ac_load_w=1000), 2000),
            (Inputs(packs_online=4, dc_load_w=50), 1000),
            (Inputs(packs_online=2, shore=True), 1000),
            (Inputs(packs_online=3), 1000),
            (Inputs(shore=True, vehicle=True), 1000),
        ])

    def test_fills_and_stops_at_full(self):
        plant = Plant(Params(start_soc_ppm=940000, start_s=NOON), 1)
        self.check_run(plant, [(Inputs(shore=True), 20000)])
        self.assertEqual(plant.state.true_soc_ppm, 1000000)
        self.assertEqual(plant.state.batt_ma, 0)
        self.assertEqual(plant.state.orion_cs, 5)

    def test_empties_stops_and_recovers(self):
        plant = Plant(Params(start_soc_ppm=10000), 1)
        load = Inputs(inverter_cmd=True, ac_load_w=1000)
        self.check_run(plant, [(load, 1000)])
        self.assertEqual(plant.state.true_soc_ppm, 0)
        self.assertFalse(plant.state.inverter_on)
        self.check_run(plant, [(Inputs(vehicle=True), 1500)])
        self.assertTrue(plant.step(load).inverter_on)

    def test_taper(self):
        shore = Inputs(shore=True)
        bulk = one(shore, start_soc_ppm=900000)
        late = one(shore, start_soc_ppm=990000)
        self.assertEqual(bulk.orion_cs, 3)
        self.assertEqual(late.orion_cs, 4)
        self.assertLess(0, late.batt_ma)
        self.assertLess(late.batt_ma, bulk.batt_ma)


class Repeatable(unittest.TestCase):
    def test_seed(self):
        a, b, c = (Plant(Params(), s) for s in (7, 7, 8))
        inputs = Inputs(inverter_cmd=True, ac_load_w=300)
        differs = False
        for _ in range(10000):
            sa = a.step(inputs)
            self.assertEqual(sa, b.step(inputs))
            differs = differs or sa != c.step(inputs)
        self.assertTrue(differs)

    def test_all_integers(self):
        s = one(Inputs(shore=True, vehicle=True), start_s=NOON)
        for value in astuple(s):
            self.assertIsInstance(value, int)


class Battery(unittest.TestCase):
    def test_cold_blocks_charge_until_release(self):
        cold = Inputs(shore=True, ambient_mc=-5000)
        plant = Plant(Params(start_batt_mc=-5000, start_s=NOON), 1)
        for s in run(plant, cold, 100):
            self.assertEqual(s.batt_mc, -5000)
            self.assertEqual(s.batt_ma, 0)
        warm = replace(cold, ambient_mc=20000)
        blocked_above_zero = False
        for s in run(plant, warm, 15000):
            if s.batt_mc < 5000:
                self.assertEqual(s.batt_ma, 0)
                blocked_above_zero = blocked_above_zero or s.batt_mc > 0
            else:
                self.assertGreater(s.batt_ma, 0)
        self.assertTrue(blocked_above_zero)
        self.assertGreater(plant.state.batt_mc, 5000)

    def test_pack_offline_drops_more_voltage(self):
        def drop(packs):
            idle = Inputs(packs_online=packs)
            load = replace(idle, dc_load_w=1050)
            a, b = one(idle), one(load)
            self.assertAlmostEqual(b.batt_ma, -80000, delta=1500)
            return a.batt_mv - b.batt_mv
        self.assertGreater(drop(4), drop(5))

    def test_pack_offline_shunt_reads_high(self):
        plant = Plant(Params(), 1)
        inputs = Inputs(packs_online=4, dc_load_w=1000)
        s = run(plant, inputs, 3600)[-1]
        self.assertLess(s.true_soc_ppm, s.soc_ppm)


class Sources(unittest.TestCase):
    def test_shore_charges_and_blocks_inverter(self):
        s = one(Inputs(shore=True, inverter_cmd=True, ac_load_w=1000))
        self.assertTrue(s.ac_on and s.supply_on)
        self.assertFalse(s.inverter_on)
        self.assertEqual(s.orion_out_ma, 32000)
        self.assertGreater(s.batt_ma, 30000)

    def test_supply_needs_switch_and_relay(self):
        for name in ("charger_relay", "supply_switch"):
            s = one(replace(Inputs(shore=True), **{name: False}))
            self.assertTrue(s.ac_on)
            self.assertFalse(s.supply_on)
            self.assertEqual((s.orion_out_ma, s.orion_in_mv), (0, 0))

    def test_inverter_feeding_charger_drains_bank(self):
        closed = Inputs(inverter_cmd=True)
        a = one(closed)
        b = one(replace(closed, charger_relay=False))
        self.assertTrue(a.supply_on)
        self.assertFalse(b.supply_on)
        self.assertLess(a.batt_ma, b.batt_ma)

    def test_vehicle_only(self):
        s = one(Inputs(vehicle=True, supply_switch=False))
        self.assertFalse(s.supply_on)
        self.assertGreater(s.orion_in_mv, 12000)
        self.assertEqual(s.orion_out_ma, 32000)

    def test_inverter_current_at_1000_w(self):
        s = one(Inputs(inverter_cmd=True, ac_load_w=1000,
                       supply_switch=False))
        self.assertAlmostEqual(s.batt_ma, -88000, delta=2000)

    def test_solar(self):
        day = Plant(Params(start_soc_ppm=200000), 1)
        states = run(day, Inputs(), 86400)
        wh = sum(s.pv_w for s in states) // 3600
        self.assertAlmostEqual(wh, 1800, delta=50)
        self.assertEqual((states[0].pv_mv, states[0].sol_ma), (0, 0))
        clear = one(Inputs(), start_s=NOON)
        cloudy = one(Inputs(cloud_pct=80), start_s=NOON)
        off = one(Inputs(solar_connected=False), start_s=NOON)
        self.assertGreater(clear.sol_ma, cloudy.sol_ma)
        self.assertGreater(cloudy.sol_ma, 0)
        self.assertEqual((off.pv_mv, off.sol_ma, off.sol_cs), (0, 0, 0))

    def test_packs_online_range(self):
        for packs in (0, 6):
            with self.assertRaises(ValueError):
                one(Inputs(packs_online=packs))


if __name__ == "__main__":
    unittest.main()
