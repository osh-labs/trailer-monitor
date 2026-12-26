import unittest

from sim import alarms
from telemetry import registry

REG = registry.load()
ONLINE = {"shunt": "online", "orion": "online", "solar": "online"}
DAY_MIN = 1440

# Alarm: mode, value that raises, raise level itself, value between the levels,
# clear level itself, value that clears, delay, threshold in the event.
LEVEL_CASES = {
    "battery_low": ("event", 399, 400, 425, 450, 451, 300, 400),
    "battery_critical": ("event", 249, 250, 275, 300, 301, 60, 250),
    "low_voltage": ("event", 11999, 12000, 12400, 12800, 12801, 60, 12000),
    "runtime_short": ("event", 119, 120, 150, 180, 181, 600, 120),
    "battery_cold": ("event", 4, 5, 6, 7, 8, 60, 5),
    "battery_hot": ("event", 46, 45, 43, 42, 41, 60, 45),
    "enclosure_hot": ("event", 401, 400, 385, 370, 369, 60, 400),
    "reserve_low": ("storage", 699, 700, 725, 750, 751, 300, 700),
}


class Rig:
    """Feeds an engine one update per second and keeps one alarm's events."""

    def __init__(self, name, mode="event", **kwargs):
        self.engine = alarms.Engine(REG, **kwargs)
        self.name, self.mode, self.now = name, mode, 1000
        self.states = dict(ONLINE)

    def run(self, seconds, **snapshot):
        out = []
        for _ in range(seconds):
            events = self.engine.update(self.now, snapshot, self.mode, self.states)
            out += [e for e in events if e["alarm"] == self.name]
            self.now += 1
        return out


class LevelAlarmTest(unittest.TestCase):
    def test_every_settable_alarm_is_covered(self):
        settable = {a.name for a in REG.alarms.values() if a.settable}
        self.assertEqual(settable, set(LEVEL_CASES) | set(alarms.LOST)
                         | {"no_solar", "soc_not_synced", "shore_lost"})

    def test_raise_and_clear(self):
        for name, case in LEVEL_CASES.items():
            mode, low, start, between, stop, clear, delay, threshold = case
            with self.subTest(name):
                src, level = REG.alarms[name].source, REG.alarms[name].level
                rig = Rig(name, mode)
                self.assertEqual(rig.run(delay + 5, **{src: start}), [])
                self.assertEqual(rig.run(delay, **{src: low}), [])
                self.assertEqual(rig.run(delay + 5, **{src: low}), [
                    {"event_name": "alarm_raised", "alarm": name, "level": level,
                     "value": low, "threshold": threshold}])
                self.assertEqual(rig.engine.active()[name], (level, 1005 + 2 * delay))
                self.assertEqual(rig.run(delay + 5, **{src: between}), [])
                self.assertEqual(rig.run(delay + 5, **{src: stop}), [])
                self.assertIn(name, rig.engine.active())
                cleared = rig.run(delay + 5, **{src: clear})
                self.assertEqual(cleared, [
                    {"event_name": "alarm_cleared", "alarm": name, "level": level,
                     "value": clear, "active_s": 3 * delay + 15}])
                self.assertNotIn(name, rig.engine.active())

    def test_a_short_dip_starts_the_delay_again(self):
        rig = Rig("battery_low")
        self.assertEqual(rig.run(300, soc_pct=390) + rig.run(1, soc_pct=410)
                         + rig.run(300, soc_pct=390), [])
        self.assertEqual(len(rig.run(1, soc_pct=390)), 1)


class NoLoadTest(unittest.TestCase):
    def test_no_load_never_raises(self):
        rig = Rig("runtime_short")
        self.assertEqual(rig.run(2000, runtime_15_min=-1), [])
        rig.run(600, runtime_15_min=60)
        self.assertEqual(rig.run(1, runtime_15_min=-1), [])
        self.assertEqual(rig.run(600, runtime_15_min=60), [])  # the delay started again

    def test_no_load_clears(self):
        rig = Rig("runtime_short")
        self.assertEqual(len(rig.run(601, runtime_15_min=0)), 1)
        self.assertEqual(rig.run(5, runtime_15_min=-1), [
            {"event_name": "alarm_cleared", "alarm": "runtime_short", "level": "warning",
             "value": -1, "active_s": 1}])
        self.assertEqual(rig.engine.active(), {})


class NotValidTest(unittest.TestCase):
    def test_none_raises_nothing_and_clears_nothing(self):
        for name, case in LEVEL_CASES.items():
            with self.subTest(name):
                src = REG.alarms[name].source
                rig = Rig(name, case[0])
                self.assertEqual(rig.run(1000, **{src: None}), [])
                self.assertEqual(len(rig.run(case[6] + 1, **{src: case[1]})), 1)
                self.assertEqual(rig.run(1000, **{src: None}), [])
                self.assertIn(name, rig.engine.active())

    def test_none_pauses_the_delay(self):
        rig = Rig("battery_low")
        rig.run(200, soc_pct=390)
        rig.run(1000, soc_pct=None)
        self.assertEqual(rig.run(100, soc_pct=390), [])
        self.assertEqual(len(rig.run(1, soc_pct=390)), 1)

    def test_other_sources(self):
        rig = Rig("shore_lost", "shore")
        rig.run(61, ac_on=False, inverter_cmd=False)
        self.assertEqual(rig.run(100, ac_on=None, inverter_cmd=None), [])
        self.assertIn("shore_lost", rig.engine.active())
        rig = Rig("orion_fault")
        rig.run(1, orion_error=2)
        self.assertEqual(rig.run(100, orion_error=None), [])
        self.assertIn("orion_fault", rig.engine.active())


class DeviceTest(unittest.TestCase):
    def test_lost(self):
        for name, group in alarms.LOST.items():
            with self.subTest(name):
                rig = Rig(name)
                self.assertEqual(rig.run(100), [])
                rig.states[group] = "lost"
                self.assertEqual(rig.run(60), [])
                self.assertEqual(rig.run(100), [
                    {"event_name": "alarm_raised", "alarm": name, "level": "warning",
                     "value": 60, "threshold": 60}])
                rig.states[group] = "online"
                self.assertEqual(rig.run(60), [])
                cleared = rig.run(100)
                self.assertEqual(len(cleared), 1)
                self.assertEqual((cleared[0]["event_name"], cleared[0]["value"]),
                                 ("alarm_cleared", 0))

    def test_lost_counts_from_the_last_fresh_value(self):
        rig = Rig("orion_lost")
        rig.run(10, orion_in_v=1380, orion_state=3)
        self.assertEqual(rig.run(60, orion_in_v=None, orion_state=None), [])
        self.assertEqual(len(rig.run(1, orion_in_v=None, orion_state=None)), 1)

    def test_one_fresh_value_is_enough(self):
        rig = Rig("shunt_lost")
        self.assertEqual(rig.run(500, soc_pct=None, battery_v=13000), [])

    def test_a_break_in_the_return_starts_the_clear_delay_again(self):
        rig = Rig("orion_lost")
        rig.states["orion"] = "lost"
        rig.run(61)
        rig.states["orion"] = "online"
        rig.run(50)
        rig.states["orion"] = "lost"
        rig.run(1)
        rig.states["orion"] = "online"
        self.assertEqual(rig.run(60), [])
        self.assertEqual(len(rig.run(1)), 1)

    def test_not_installed(self):
        rig = Rig("solar_lost")
        rig.states["solar"] = "not_installed"
        self.assertEqual(rig.run(500), [])

    def test_every_fault_is_a_warning(self):
        for name in alarms.FAULTS:
            src = REG.alarms[name].source
            for code in (1, 2, 17, 64, 255):
                with self.subTest(name=name, code=code):
                    rig = Rig(name)
                    self.assertEqual(rig.run(5, **{src: 0}), [])
                    self.assertEqual(rig.run(5, **{src: code}), [
                        {"event_name": "alarm_raised", "alarm": name, "level": "warning",
                         "value": code, "fault_code": code}])
                    self.assertEqual(rig.engine.active(), {name: ("warning", 1005)})
                    self.assertEqual(rig.run(5, **{src: 0}), [
                        {"event_name": "alarm_cleared", "alarm": name, "level": "warning",
                         "value": 0, "active_s": 5}])


class SpecialAlarmTest(unittest.TestCase):
    def test_shore_lost(self):
        for mode in ("shore", "storage"):
            with self.subTest(mode):
                rig = Rig("shore_lost", mode)
                self.assertEqual(rig.run(100, ac_on=False, inverter_cmd=True), [])
                self.assertEqual(rig.run(60, ac_on=False, inverter_cmd=False), [])
                raised = rig.run(100, ac_on=False, inverter_cmd=False)
                self.assertEqual([(e["value"], e["threshold"]) for e in raised], [(60, 60)])
                self.assertEqual(rig.run(100, ac_on=False, inverter_cmd=True), [])
                cleared = rig.run(5, ac_on=True, inverter_cmd=False)
                self.assertEqual([(e["event_name"], e["value"]) for e in cleared],
                                 [("alarm_cleared", 0)])

    def test_soc_not_synced(self):
        for mode, days in (("event", 14), ("storage", 75)):
            with self.subTest(mode):
                limit = days * DAY_MIN
                rig = Rig("soc_not_synced", mode)
                self.assertEqual(rig.run(5, since_full_charge_min=limit), [])
                raised = rig.run(5, since_full_charge_min=limit + 1)
                self.assertEqual([(e["value"], e["threshold"]) for e in raised],
                                 [(limit + 1, limit)])
                self.assertEqual(rig.run(5, since_full_charge_min=limit + 60), [])
                self.assertEqual(len(rig.run(5, since_full_charge_min=0)), 1)

    def test_no_solar_at_dusk(self):
        rig = Rig("no_solar")
        self.assertEqual(rig.run(3600, pv_v=350, solar_today_wh=99), [])
        self.assertEqual(rig.run(600, pv_v=0, solar_today_wh=99), [])
        raised = rig.run(3600, pv_v=0, solar_today_wh=99)
        self.assertEqual([(e["event_name"], e["value"], e["threshold"]) for e in raised],
                         [("alarm_raised", 99, 100)])
        self.assertEqual(rig.run(600, pv_v=350, solar_today_wh=0), [])
        self.assertEqual(len(rig.run(3600, pv_v=350, solar_today_wh=0)), 1)

    def test_no_solar_not_raised(self):
        rig = Rig("no_solar")
        self.assertEqual(rig.run(3600, pv_v=350, solar_today_wh=100), [])
        self.assertEqual(rig.run(3600, pv_v=0, solar_today_wh=100), [])
        self.assertEqual(rig.run(3600, pv_v=0, solar_today_wh=0), [])  # counter reset at night
        rig = Rig("no_solar")
        self.assertEqual(rig.run(3600, pv_v=0, solar_today_wh=0), [])  # started at night

    def test_no_solar_without_any_light(self):
        rig = Rig("no_solar")
        self.assertEqual(rig.run(86400, pv_v=0, solar_today_wh=0), [])
        self.assertEqual(len(rig.run(1, pv_v=0, solar_today_wh=0)), 1)


class ModeTest(unittest.TestCase):
    CASES = (
        ("runtime_short", 601, {"runtime_15_min": 60}, {"event"}),
        ("shore_lost", 61, {"ac_on": False, "inverter_cmd": False}, {"shore", "storage"}),
        ("reserve_low", 301, {"soc_pct": 600}, {"storage"}),
    )

    def test_only_in_their_modes(self):
        for name, seconds, snapshot, modes in self.CASES:
            for mode in REG.modes:
                with self.subTest(name=name, mode=mode):
                    raised = Rig(name, mode).run(seconds, **snapshot)
                    self.assertEqual(len(raised), 1 if mode in modes else 0)

    def test_no_solar_is_off_in_storage(self):
        rig = Rig("no_solar", "storage")
        rig.run(3600, pv_v=350, solar_today_wh=0)
        self.assertEqual(rig.run(3600, pv_v=0, solar_today_wh=0), [])

    def test_leaving_the_mode_clears(self):
        rig = Rig("runtime_short")
        rig.run(601, runtime_15_min=60)
        rig.mode = "shore"
        self.assertEqual(rig.run(5, runtime_15_min=None), [
            {"event_name": "alarm_cleared", "alarm": "runtime_short", "level": "warning",
             "value": 60, "active_s": 1}])

    def test_reserve_target(self):
        rig = Rig("reserve_low", "storage", reserve_target=600)
        self.assertEqual(rig.run(400, soc_pct=500), [])
        self.assertEqual(rig.run(400, soc_pct=499)[0]["threshold"], 500)

    def test_undefined_alarms_are_never_raised(self):
        engine = alarms.Engine(REG)
        worst = {f.name: f.lo for f in REG.fields.values()}
        worst.update(ac_on=False, inverter_cmd=False)
        lost = dict.fromkeys(ONLINE, "lost")
        for mode in REG.modes:
            for now in range(1000):
                for e in engine.update(now, worst, mode, lost):
                    self.assertNotIn(e["alarm"], ("pack_offline", "not_charging"))


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.engine = alarms.Engine(REG)
        self.before = self.engine.thresholds()

    def refuse(self, wanted, result, rejected):
        self.assertEqual(self.engine.apply({"thresholds": wanted}), (result, rejected))
        self.assertEqual(self.engine.thresholds(), self.before)

    def test_defaults(self):
        self.assertEqual(len(self.before), 14)
        self.assertEqual(self.before["battery_low"], {"raise": 400, "clear": 450, "delay_s": 300})
        self.assertEqual(self.before["orion_lost"], {"raise": 60, "clear": 60})
        self.assertEqual(self.before["no_solar"], {"raise": 100})

    def test_applied(self):
        new = {"raise": 350, "clear": 400, "delay_s": 10}
        request = {"message": "in_thresholds", "request": 7001, "thresholds": {"battery_low": new}}
        self.assertEqual(self.engine.apply(request), ("applied", {}))
        self.assertEqual(self.engine.thresholds(), dict(self.before, battery_low=new))
        rig = Rig("battery_low", thresholds=self.engine.thresholds())
        self.assertEqual(rig.run(400, soc_pct=350), [])
        self.assertEqual(rig.run(11, soc_pct=349)[0]["threshold"], 350)

    def test_missing_parts_keep_their_setting(self):
        wanted = {"battery_low": {"raise": 350, "clear": None}, "no_solar": {"raise": 0}}
        self.assertEqual(self.engine.apply({"thresholds": wanted}), ("applied", {}))
        self.assertEqual(self.engine.thresholds()["battery_low"],
                         {"raise": 350, "clear": 450, "delay_s": 300})

    def test_accepted_range_of_every_alarm(self):
        for name in self.before:
            a = REG.alarms[name]
            for level in (a.lo - 1, a.hi + 1):
                with self.subTest(name=name, level=level):
                    self.refuse({name: {"raise": level}}, "out_of_range", {name: "out_of_range"})

    def test_one_bad_alarm_refuses_the_whole_request(self):
        self.refuse({"battery_critical": {"raise": 200}, "battery_low": {"raise": 900}},
                    "out_of_range", {"battery_low": "out_of_range"})

    def test_wrong_order(self):
        for name, parts in (("battery_low", {"raise": 400, "clear": 390}),
                            ("battery_low", {"clear": 400}),
                            ("low_voltage", {"raise": 12800}),
                            ("battery_hot", {"clear": 46}),
                            ("reserve_low", {"clear": 110})):
            with self.subTest(name=name, parts=parts):
                self.refuse({name: parts}, "wrong_order", {name: "wrong_order"})

    def test_levels_that_could_never_clear(self):
        for name, parts in (("battery_low", {"clear": 1000}), ("reserve_low", {"clear": -200}),
                            ("orion_lost", {"clear": 0}), ("battery_low", {"delay_s": -1})):
            with self.subTest(name=name, parts=parts):
                self.refuse({name: parts}, "out_of_range", {name: "out_of_range"})

    def test_other_refusals(self):
        self.refuse({"no_such": {"raise": 1}}, "unknown_alarm", {"no_such": "unknown_alarm"})
        self.refuse({"orion_fault": {"raise": 1}}, "not_allowed", {"orion_fault": "not_allowed"})
        for parts in (None, {}, 5, {"raise": "350"}, {"raise": True}, {"other": 1}):
            with self.subTest(parts=parts):
                self.refuse({"battery_low": parts}, "malformed", {"battery_low": "malformed"})
        self.refuse({"no_solar": {"delay_s": 5}}, "malformed", {"no_solar": "malformed"})
        self.refuse(None, "malformed", {})
        self.refuse({}, "malformed", {})

    def test_returned_thresholds_are_a_copy(self):
        self.engine.thresholds()["battery_low"]["raise"] = 1
        self.assertEqual(self.engine.thresholds(), self.before)

    def test_bad_stored_thresholds(self):
        with self.assertRaises(ValueError):
            alarms.Engine(REG, thresholds={"battery_low": {"raise": 1}})


if __name__ == "__main__":
    unittest.main()
