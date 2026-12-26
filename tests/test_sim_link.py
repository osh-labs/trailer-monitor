"""Contract tests for the link. Run: python3 -m unittest tests.test_sim_link"""
import copy
import json
import os
import unittest

from sim.link import Frame, Link
from telemetry import messages, registry

REG = registry.load()
VECTORS = os.path.join(os.path.dirname(messages.__file__), "vectors")
UTC = 1800000000
LABEL = "demo1"


def golden(kind):
    with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
        return json.load(f)["record"]


GOLDEN = {k: golden(k) for k in messages.KINDS if k != "backfill_event"}


class Rig:
    """A link whose owner numbers the records and answers post_event."""

    def __init__(self, up=True, **settings):
        self.link = Link(REG, LABEL, **settings)
        self.link.post_event = self.post
        self.posted = []
        self.seq = 0
        self.made = {}  # seq: record
        if up:
            self.connect(0)
            self.link.poll(0)

    def post(self, event_name, **extra):
        self.posted.append(dict(extra, event_name=event_name))

    def offer(self, now_s, kind, **names):
        rec = copy.deepcopy(GOLDEN[kind])
        rec.update(time=UTC + now_s, uptime_s=now_s)
        if kind == "event" and names:
            rec = {n: rec[n] for n in ("v", "message", "boot", "time",
                                       "time_uncertain", "uptime_s")}
        rec.update(names)
        if kind in ("minute", "event"):
            self.seq += 1
            rec["seq"] = self.seq
            self.made[self.seq] = rec
        self.link.offer(now_s, kind, rec)
        return rec

    def connect(self, now_s):
        self.link.set_up(now_s, True)
        self.offer(now_s, "status", reason="connect")
        self.offer(now_s, "config")

    def drain(self, start_s, seconds):
        return [f for s in range(start_s, start_s + seconds)
                for f in self.link.poll(s)]


def names(frames):
    return [f.topic.split("/", 2)[2] for f in frames]


def seqs(frames):
    return [json.loads(f.text)["seq"] for f in frames]


class OutboundTest(unittest.TestCase):
    def test_live_traffic(self):
        rig = Rig()
        made = {k: rig.offer(5, k) for k in ("minute", "event", "status", "live", "config")}
        frames = rig.link.poll(5)
        self.assertEqual(frames, [
            Frame("tm/demo1/" + k, messages.build(k, made[k]), int(k != "live"),
                  k in ("status", "config")) for k in made])
        self.assertEqual(rig.link.poll(6), [])

    def test_no_frame_while_down(self):
        rig = Rig()
        rig.link.set_up(1, False)
        for s in range(1, 100):
            for kind in ("minute", "event", "status", "live", "config"):
                rig.offer(s, kind)
            self.assertEqual(rig.link.poll(s), [])
        self.assertEqual(rig.link.stats(), {"waiting": 198, "lost": 0})

    def test_reconnect_order_and_backfill(self):
        rig = Rig()
        rig.link.set_up(1, False)
        for s in range(1, 21):
            rig.offer(s, "event" if s % 3 == 0 else "minute")
        rig.link.set_up(100, True)
        rig.offer(100, "event")  # before the status, which still goes first
        self.assertEqual(rig.link.poll(100), [])
        rig.offer(101, "status", reason="connect")
        rig.offer(101, "minute")
        frames = rig.drain(101, 40)
        self.assertEqual(names(frames)[:5],
                         ["status", "config", "event", "minute", "backfill_minute"])
        self.assertEqual(seqs(frames[2:4]), [21, 22])
        back = frames[4:]
        self.assertEqual(seqs(back), list(range(1, 21)))
        for f in back:
            kind = f.topic.split("/")[2]
            rec = messages.parse(kind, f.text)
            made = rig.made[rec["seq"]]
            self.assertEqual(messages.check(kind, rec), [])
            if made["message"] == "minute":
                self.assertEqual(rec, messages.reduce(made))
                self.assertEqual(set(rec["shunt"]), set(GOLDEN["backfill_minute"]["shunt"]))
            else:
                self.assertEqual(rec, dict(made, message="backfill_event"))
            self.assertEqual((f.qos, f.retain), (1, False))
        self.assertEqual(rig.link.stats(), {"waiting": 0, "lost": 0})

    def test_backfill_pacing(self):
        rig = Rig(up=False, backfill_gap_s=3)
        for _ in range(4):
            rig.offer(0, "event")
        rig.connect(10)
        sent = [s for s in range(10, 40)
                if "backfill_event" in names(rig.link.poll(s))]
        self.assertEqual(sent, [10, 13, 16, 19])
        self.assertEqual(rig.link.poll(50), [])

    def test_second_outage_during_backfill(self):
        rig = Rig()
        rig.link.set_up(1, False)
        for s in range(1, 7):
            rig.offer(s, "event")
        rig.connect(10)
        frames = rig.drain(10, 2)
        rig.offer(12, "event")  # not sent before the link drops again
        rig.offer(12, "live")
        rig.link.set_up(12, False)
        rig.offer(13, "event")
        rig.connect(20)
        again = rig.drain(20, 20)
        self.assertEqual(names(again)[:2], ["status", "config"])
        back = [f for f in frames + again if "backfill" in f.topic]
        self.assertEqual(seqs(back), list(range(1, 9)))
        self.assertFalse({"event", "live"} & set(names(frames + again)))

    def test_old_record_is_buffered_while_up(self):
        rig = Rig()
        for kind in ("event", "live", "minute"):
            rig.offer(10, kind)
        rig.offer(11, "event")
        frames = rig.link.poll(41)
        self.assertEqual(names(frames), ["event", "backfill_event"])
        self.assertEqual(seqs(frames), [3, 1])
        self.assertEqual(names(rig.link.poll(42)), ["backfill_minute"])

    def test_overflow(self):
        rig = Rig(buffer_records=10)
        rig.link.set_up(1, False)
        for s in range(1, 16):
            rig.offer(s, "minute")
        self.assertEqual(rig.link.stats(), {"waiting": 10, "lost": 5})
        rig.connect(20)
        frames = rig.link.poll(20)
        self.assertEqual(rig.posted, [{"event_name": "buffer_overflow", "lost": 5}])
        rig.offer(21, "event", **rig.posted[0])
        frames += rig.drain(21, 20)
        self.assertEqual(seqs([f for f in frames if "backfill" in f.topic]),
                         list(range(6, 16)))
        event = [f for f in frames if f.topic.endswith("/event")]
        self.assertEqual(len(event), 1)
        self.assertEqual(json.loads(event[0].text)["lost"], 5)
        self.assertEqual(len(rig.posted), 1)
        self.assertEqual(rig.link.stats(), {"waiting": 0, "lost": 5})

    def test_duplicates(self):
        rig = Rig()
        rig.link.inject_duplicate(2)
        for kind in ("status", "event", "minute", "event"):
            rig.offer(1, kind)
        frames = rig.link.poll(1)
        self.assertEqual(names(frames),
                         ["status", "event", "event", "minute", "minute", "event"])
        self.assertEqual(frames[1], frames[2])
        self.assertEqual(frames[3], frames[4])

    def test_refuses_inbound_kind(self):
        with self.assertRaises(ValueError):
            Rig().link.offer(1, "in_mode", GOLDEN["in_mode"])


class InboundTest(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.rig.offer(100, "live")

    def send(self, kind, **changes):
        raw = json.loads(messages.build(kind, dict(
            GOLDEN[kind], time=UTC + 90, expires=UTC + 200)))
        raw.update(changes)
        return self.rig.link.deliver(messages.topic(LABEL, kind), json.dumps(raw))

    def test_three_messages(self):
        for kind in ("in_live", "in_thresholds", "in_mode"):
            self.assertEqual(self.send(kind), (kind, dict(
                GOLDEN[kind], time=UTC + 90, expires=UTC + 200)))

    def test_expired(self):
        self.rig.link.poll(199)
        self.assertNotIn("result", self.send("in_mode")[1])
        self.rig.link.poll(200)
        for kind in ("in_live", "in_thresholds", "in_mode"):
            got, rec = self.send(kind)
            self.assertEqual((got, rec["result"]), (kind, "expired"))
            self.assertEqual(rec["request"], GOLDEN[kind]["request"])

    def test_clock_not_set(self):
        self.rig.offer(101, "live", time=None, time_uncertain=True)
        self.assertEqual(self.send("in_mode")[1]["result"], "expired")

    def test_bad_header(self):
        for changes, result in (({"v": 2}, "unsupported_version"),
                                ({"expires": "soon"}, "malformed"),
                                ({"expires": None}, "malformed"),
                                ({"message": "in_live"}, "malformed")):
            self.assertEqual(self.send("in_mode", **changes)[1]["result"], result)

    def test_body_is_left_to_the_receiver(self):
        self.assertNotIn("result", self.send("in_mode", mode="party")[1])
        self.assertNotIn("result", self.send("in_thresholds", thresholds=5)[1])

    def test_ignored(self):
        link = self.rig.link
        text = messages.build("in_mode", GOLDEN["in_mode"])
        for topic in ("tm/demo1/in/command", "tm/demo2/in/mode", "tm/demo1/minute", ""):
            self.assertIsNone(link.deliver(topic, text))
        for bad in ("", "[]", "7", "{", "null"):
            self.assertIsNone(link.deliver("tm/demo1/in/mode", bad))
        self.assertIsNone(self.send("in_mode", request=None))
        link.set_up(101, False)
        self.assertIsNone(self.send("in_mode"))


if __name__ == "__main__":
    unittest.main()
