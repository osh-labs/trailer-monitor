"""Contract tests for the scenario runner.

Run: python3 -m unittest tests.test_sim_runner
"""
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim import __main__ as cli  # noqa: E402
from sim import runner, scenario, sinks  # noqa: E402
from telemetry import messages  # noqa: E402

BASE = {"name": "t", "seed": 3, "start_utc": "2027-01-15T00:00:00Z",
        "duration_s": 60, "actions": [], "expect": []}
UTC = 1799971200


def scn(duration_s=60, actions=(), **config):
    return scenario.parse(dict(
        BASE, duration_s=duration_s, config=config,
        actions=[dict(rest, at=at, do=do) for at, do, rest in actions]))


def play(scn, **options):
    sink = options.pop("sink", None) or sinks.MemorySink()
    summary = runner.run(scn, sink, **options)
    return sink, summary


def records(sink, *kinds):
    """(t, record) of every message of the given kinds."""
    out = []
    for m in sink.messages:
        kind = m.topic.split("/")[-1]
        if kind in kinds:
            out.append((m.t, messages.parse(kind, m.text)))
    return out


def events(sink, name):
    return [(t, r) for t, r in records(sink, "event", "backfill_event")
            if r["event_name"] == name]


class Scenarios(unittest.TestCase):
    def test_smoke_uses_every_action(self):
        used = {a["do"] for a in scenario.load("smoke").actions}
        self.assertEqual(used, set(scenario.ACTIONS))
        self.assertIn("smoke", scenario.names())

    def test_refused(self):
        good = {"at": 1, "do": "shore", "on": True}
        scenario.parse(dict(BASE, actions=[good]))
        for wrong in (dict(good, do="explode"), dict(good, at=61),
                      dict(good, at=-1), dict(good, on=1),
                      dict(good, extra=1), {"at": 1, "do": "shore"},
                      {"do": "shore", "on": True}, "shore",
                      {"at": 1, "do": "clock", "to": "unset"},
                      {"at": 1, "do": "ac_load", "w": 1.5},
                      {"at": 1, "do": "packs_online", "count": 0},
                      {"at": 1, "do": "packs_online", "count": 6},
                      {"at": 1, "do": "thresholds",
                       "thresholds": {"battery_low": {"raise": "x"}}}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                scenario.parse(dict(BASE, actions=[wrong]))
        for config in ({"nope": 1}, {"plant": {"start_s": 1}},
                       {"devices": {"pump": True}}, {"label": "a/b"},
                       {"inputs": {"shore": 1}}, {"mode": "party"}):
            with self.subTest(config), self.assertRaises(ValueError):
                scenario.parse(dict(BASE, config=config))
        with self.assertRaisesRegex(ValueError, "unknown scenario"):
            scenario.load("nope")
        with self.assertRaises(ValueError):
            scenario.parse(dict(BASE, start_utc="2027-01-15"))

    def test_actions_run_in_order_of_time(self):
        s = scn(9, [(5, "shore", {"on": True}), (2, "shore", {"on": False})])
        self.assertEqual([a["at"] for a in s.actions], [2, 5])


class Messages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sink, cls.summary = play(scenario.load("smoke"))

    def test_every_message_is_valid(self):
        seen = set()
        for m in self.sink.messages:
            kind = m.topic.split("/")[-1]
            seen.add(kind)
            record = messages.parse(kind, m.text)
            self.assertEqual(messages.check(kind, record), [], m)
            self.assertEqual(messages.build(kind, record), m.text)
            self.assertEqual(record["message"], kind)
            self.assertEqual(
                (m.qos, m.retain), (messages.REG.topics[kind].qos,
                                    messages.REG.topics[kind].retained))
        self.assertEqual(
            seen, {k for k in messages.KINDS if not k.startswith("in_")})

    def test_summary(self):
        sizes = [len(m.text.encode()) for m in self.sink.messages]
        self.assertEqual(self.summary.frames, len(sizes))
        self.assertEqual(self.summary.bytes, sum(sizes))
        self.assertEqual(self.summary.max_bytes, max(sizes))
        self.assertEqual(sum(self.summary.topics.values()), len(sizes))

    def test_no_record_is_missing(self):
        got = {}
        for _, r in records(self.sink, "minute", "event", "backfill_minute",
                            "backfill_event"):
            got.setdefault(r["boot"], set()).add(r["seq"])
        self.assertEqual(set(got), {1, 2})
        for seqs in got.values():
            self.assertEqual(seqs, set(range(1, len(seqs) + 1)))

    def test_connect_order(self):
        for t in (0, 960, 1200):
            first = [m.topic.split("/")[-1] for m in self.sink.messages
                     if m.t == t][:2]
            self.assertEqual(first, ["status", "config"], t)
        (t, r), = events(self.sink, "link_restored")
        self.assertEqual((t, r["outage_s"]), (960, 360))

    def test_restart(self):
        boots = events(self.sink, "boot")
        self.assertEqual([(t, r["boot"], r["seq"]) for t, r in boots],
                         [(0, 1, 1), (1200, 2, 1)])
        # The new boot's config, with the thresholds that were stored.
        t, config = [c for c in records(self.sink, "config")
                     if c[0] >= 1200][0]
        self.assertEqual((t, config["boot"], config["revision"]), (1200, 2, 1))
        self.assertEqual(config["thresholds"]["battery_low"]["raise"], 700)
        totals = [r["totals"] for _, r in records(self.sink, "status")]
        for before, after in zip(totals, totals[1:]):
            for name in before:
                self.assertGreaterEqual(after[name], before[name])
        # The solar frame from before the restart does not count as heard.
        status = [r for t, r in records(self.sink, "status") if t == 1200][0]
        self.assertEqual(status["mode"], "event")
        self.assertFalse([r for t, r in events(self.sink, "alarm_raised")
                          if t >= 1200 and r["alarm"].endswith("_lost")
                          and r["alarm"] != "shore_lost"])

    def test_clock(self):
        t, first = records(self.sink, "event")[0]
        self.assertIsNone(first["time"])
        for t, r in records(self.sink, "minute"):
            self.assertEqual(r["time"], scenario.parse_utc(
                "2027-01-15T11:00:00Z") + t)

    def test_requests(self):
        changed = [r for _, r in events(self.sink, "mode_changed")
                   if r["source"] == "remote"]
        self.assertEqual([r["mode"] for r in changed], ["storage"])
        self.assertEqual(
            [r["result"] for _, r in events(self.sink, "request_rejected")],
            ["out_of_range", "not_allowed"])
        answers = [(r["revision"], r["result"])
                   for t, r in records(self.sink, "config") if 400 < t < 600]
        self.assertEqual(answers, [(1, "applied"), (1, "out_of_range")])


class Behaviour(unittest.TestCase):
    def test_day(self):
        began = time.monotonic()
        sink, summary = play(scn(86400, [
            (0, "shore", {"on": True})], mode="shore"))
        self.assertLess(time.monotonic() - began, 60)
        self.assertEqual(summary.topics["tm/demo1/minute"], 1440)
        reasons = [r["reason"] for _, r in records(sink, "status")]
        self.assertEqual(reasons.count("interval"), 288)

    def test_samples(self):
        sink, summary = play(scn(20), emit="samples")
        self.assertEqual([t for t, _ in sink.samples], list(range(21)))
        self.assertEqual((sink.messages, summary.frames), ([], 0))
        self.assertIn("battery_v", sink.samples[0][1])
        self.assertEqual(sink.samples[0][1]["ac_on"].value, False)
        both, _ = play(scn(20), emit="both")
        self.assertEqual(both.samples, sink.samples)
        self.assertEqual(both.messages, play(scn(20))[0].messages)

    def test_controller(self):
        seen = {}
        relay = {0: True, 30: False, 60: None, 90: True}

        def controller(now_s, snapshot, mode):
            seen[now_s] = snapshot["orion_out_a"]
            self.assertEqual(mode, "storage")
            return relay.get(now_s)

        # The scripted relay action is ignored.
        play(scn(120, [(0, "shore", {"on": True}),
                       (10, "charger_relay", {"on": False})],
                 mode="storage", plant={"start_soc_ppm": 500000}),
             controller=controller)
        self.assertEqual(list(seen), list(range(121)))
        self.assertGreater(seen[30], 0)
        self.assertEqual({seen[t] for t in range(32, 91)}, {0})
        self.assertGreater(seen[92], 0)

    def test_controller_input_is_not_shared(self):
        s = scn(20, [(0, "shore", {"on": True})])
        before = copy.deepcopy(s)
        play(s, controller=lambda *_: False)
        self.assertEqual(s, before)
        self.assertEqual(play(s)[0].messages, play(s)[0].messages)

    def test_inbound_from_the_sink(self):
        class Asks(sinks.MemorySink):
            def publish(self, sim_t, topic, text, qos, retain):
                super().publish(sim_t, topic, text, qos, retain)
                if topic.endswith("/config") and sim_t == 0:
                    _, wish = scenario.inbound(
                        {"do": "mode_request", "mode": "storage"}, 9, UTC)
                    self.inbox += [("tm/demo1/in/mode", wish),
                                   ("tm/demo1/in/mode", "junk")]

        sink, _ = play(scn(5), sink=Asks())
        (t, r), = events(sink, "mode_changed")
        self.assertEqual((t, r["mode"], r["request"]), (1, "storage", 9))

    def test_expired_request(self):
        sink, _ = play(scn(9, [(3, "live_request", {"expires_in_s": 0})]))
        (_, r), = events(sink, "request_rejected")
        self.assertEqual(r["result"], "expired")
        self.assertEqual(records(sink, "live"), [])

    def test_not_installed(self):
        sink, _ = play(scn(60, devices={"solar": False}))
        for _, r in records(sink, "status", "minute"):
            self.assertEqual(r["solar"], {"state": "not_installed"})

    def test_start_and_speed(self):
        sink, _ = play(scn(1), start=UTC + 500)
        self.assertEqual(records(sink, "event")[0][1]["time"], UTC + 500)
        with mock.patch.object(runner.time, "time_ns",
                               return_value=(UTC + 7) * runner.NS + 5):
            sink, _ = play(scn(1), start="now")
        self.assertEqual(records(sink, "event")[0][1]["time"], UTC + 7)
        began = time.monotonic()
        play(scn(10), speed=50)
        self.assertGreaterEqual(time.monotonic() - began, 0.19)
        for wrong in ({"speed": 0}, {"speed": "fast"}, {"emit": "all"}):
            with self.assertRaises(ValueError):
                play(scn(1), **wrong)


class CommandLine(unittest.TestCase):
    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_list(self):
        code, out, _ = self.call("list")
        self.assertEqual((code, out.split()), (0, scenario.names()))

    def test_files_repeat(self):
        with tempfile.TemporaryDirectory() as folder:
            texts = []
            for name, seed in (("a", "1"), ("b", "1"), ("c", "2")):
                path = os.path.join(folder, "new", name)
                self.assertEqual(self.call(
                    "run", "smoke", "--seed", seed, "--emit", "both",
                    "--sink", "file:" + path)[0], 0)
                with open(path, "rb") as f:
                    texts.append(f.read())
        self.assertEqual(texts[0], texts[1])
        self.assertNotEqual(texts[0], texts[2])
        lines = [json.loads(line) for line in texts[0].splitlines()]
        self.assertEqual(sum("samples" in line for line in lines), 2401)
        self.assertEqual(
            {tuple(line) for line in lines if "samples" not in line},
            {("t", "topic", "qos", "retain", "message")})

    def test_errors_are_text(self):
        code, out, err = self.call("run", "nope")
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("error: unknown scenario"))

    def test_mqtt_sink_is_made_only_when_chosen(self):
        class Broken(ValueError):
            pass

        made = []

        class Fake(sinks.MemorySink):
            def __init__(self, settings):
                super().__init__()
                made.append(self)

            def close(self):
                raise Broken("not acknowledged")

        module = mock.Mock(MqttSink=Fake)
        with mock.patch.dict(sys.modules, {"sim.mqtt_sink": module}), \
                mock.patch.dict(os.environ, {"TM_DEVICE_LABEL": "demo2"}):
            self.call("run", "smoke")
            self.assertEqual(made, [])
            code, _, err = self.call("run", "smoke", "--sink", "mqtt")
        self.assertEqual((code, err), (1, "error: not acknowledged\n"))
        self.assertTrue(made[0].messages[0].topic.startswith("tm/demo2/"))

    def test_mqtt_summary_omits_the_label(self):
        module = mock.Mock(MqttSink=lambda settings: sinks.MemorySink())
        with mock.patch.dict(sys.modules, {"sim.mqtt_sink": module}), \
                mock.patch.dict(os.environ, {"TM_DEVICE_LABEL": "demo2"}):
            code, _, err = self.call("run", "smoke", "--sink", "mqtt")
        self.assertEqual(code, 0)
        self.assertNotIn("demo2", err)
        self.assertRegex(err, r"(?m)^ *\d+ status$")


if __name__ == "__main__":
    unittest.main()
