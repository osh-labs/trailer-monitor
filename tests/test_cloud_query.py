"""Tests for the read queries, on a database filled through ingest.

Run: python3 -m unittest tests.test_cloud_query
"""
import json
import os
import unittest

from cloud import db, ingest, query
from telemetry import messages

VECTORS = os.path.join(os.path.dirname(messages.__file__), "vectors")
LABEL = "demo1"
T = 1800033660  # time of the golden records
UP = 1092660
COUNTER = 1511506898
HOUR = T // 3600 * 3600


def golden(kind, **changes):
    with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
        record = json.load(f)["record"]
    record.update(changes)
    return record


def minute(seq, time, load=None, window_s=60, soc=None, **changes):
    record = golden("minute", seq=seq, time=time, window_s=window_s, **changes)
    if time is not None:
        record["uptime_s"] = UP + time - T
    if load is not None:
        record["derived"]["load_a"] = dict(zip(("avg", "min", "max"), load))
    if soc is not None:
        record["shunt"]["soc_pct"] = soc
    return record


class Case(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.ingest = ingest.Ingest(self.conn, LABEL)

    def send(self, record, now_s=T, retain=False):
        kind = record["message"]
        facts = self.ingest.handle(messages.topic(LABEL, kind), messages.build(kind, record),
                                   retain, now_s)
        self.assertEqual(len(facts), 1)

    def insert(self, table, **row):
        row.setdefault("label", LABEL)
        with db.write(self.conn):
            return self.conn.execute("INSERT INTO %s (%s) VALUES (%s)" % (
                table, ", ".join('"%s"' % c for c in row), ", ".join("?" * len(row))),
                tuple(row.values())).lastrowid

    def ok(self, answer):
        json.dumps(answer, allow_nan=False)
        return answer


class NowTest(Case):
    def now(self, now_s=T):
        return self.ok(query.now(self.conn, LABEL, now_s, self.ingest.live))

    def test_empty_database(self):
        self.assertEqual(self.now(), {
            "now_s": T, "link": {"last_seen_s": None, "age_s": None, "offline": False},
            "mode": None, "status": None, "status_age_s": None, "live": None, "alarms": [],
            "requests_open": []})

    def test_status_as_sent(self):
        self.send(golden("status"), now_s=T + 5)
        out = self.now(T + 20)
        self.assertEqual(out["status"]["shunt"]["battery_v"], 13.02)
        self.assertEqual(out["status"]["not_valid"]["orion_temp_c"], {"state": "never"})
        self.assertEqual((out["mode"], out["status_age_s"]), ("event", 20))
        self.assertEqual(out["link"], {"last_seen_s": T + 5, "age_s": 15, "offline": False})

    def test_status_age_with_an_uncertain_clock(self):
        # The device clock is 1 h ahead: by it, the status would be 0 s old.
        self.send(golden("status", time=T + 3600, time_uncertain=True), now_s=T)
        self.assertEqual(self.now(T + 1800)["status_age_s"], 1800)

    def test_number_that_json_cannot_hold(self):
        text = messages.build("status", golden("status"))
        self.ingest.handle("tm/demo1/status", '{"extra":1e999,' + text[1:], False, T)
        self.assertIsNone(self.now()["status"]["extra"])

    def test_live_is_null_after_15_s(self):
        self.send(golden("live"))
        self.assertEqual(self.now(T + 15)["live"]["load_a"], 72.3)
        self.assertIsNone(self.now(T + 16)["live"])

    def test_offline_is_an_open_instance(self):
        self.send(golden("status"))
        self.assertFalse(self.now(T + 99999)["link"]["offline"])
        self.insert("alarm", name="trailer_offline", origin="cloud", level="warning",
                    raised_s=T + 900)
        out = self.now(T + 900)
        self.assertTrue(out["link"]["offline"])
        self.assertEqual([a["name"] for a in out["alarms"]], ["trailer_offline"])
        self.conn.execute("UPDATE alarm SET cleared_s = ?", (T + 950,))
        out = self.now(T + 950)
        self.assertEqual((out["link"]["offline"], out["alarms"]), (False, []))

    def test_open_requests(self):
        for number, result in ((5, None), (6, "applied"), (7, None)):
            self.insert("request", request=number, kind="in_mode", body='{"mode":"shore"}',
                        result=result)
        out = self.now()["requests_open"]
        self.assertEqual([r["request"] for r in out], [7, 5])
        self.assertEqual(out[0]["body"], {"mode": "shore"})


class TrendTest(Case):
    def trend(self, *fields, range_word="7d", now_s=T):
        return self.ok(query.trend(self.conn, LABEL, now_s, range_word, fields))

    def test_ranges(self):
        for word, bucket_s, count in (("24h", 60, 1440), ("7d", 600, 1008), ("30d", 3600, 720)):
            out = self.trend("load_a", "soc_pct", range_word=word)
            self.assertEqual((out["bucket_s"], len(out["t"])), (bucket_s, count))
            self.assertEqual({b - a for a, b in zip(out["t"], out["t"][1:])}, {bucket_s})
            self.assertTrue(out["t"][-1] <= T < out["t"][-1] + bucket_s)
            self.assertEqual(out["fields"]["load_a"], {
                "unit": "A", "decimals": 2, "avg": [None] * count, "min": [None] * count,
                "max": [None] * count})
            self.assertEqual(out["fields"]["soc_pct"],
                             {"unit": "%", "decimals": 1, "last": [None] * count})

    def test_bucket(self):
        self.send(minute(2, HOUR + 60, load=(100, 50, 200), window_s=60, soc=800))
        self.send(minute(3, HOUR + 120, load=(400, 90, 900), window_s=20, soc=790))
        self.send(minute(1, HOUR, load=(100, 70, 150), window_s=60, soc=810))
        self.send(minute(4, HOUR + 600, load=(-7, -9, -5)))
        out = self.trend("load_a", "soc_pct", now_s=HOUR + 1200)
        self.assertEqual(out["t"][-3:], [HOUR, HOUR + 600, HOUR + 1200])
        load = out["fields"]["load_a"]
        self.assertEqual(load["avg"][-4:], [None, 143, -7, None])  # 20000 / 140
        self.assertEqual(load["min"][-4:], [None, 50, -9, None])
        self.assertEqual(load["max"][-4:], [None, 900, -5, None])
        self.assertEqual(out["fields"]["soc_pct"]["last"][-4:], [None, 790, 873, None])

    def test_value_that_is_missing_has_no_weight(self):
        self.send(minute(1, HOUR, load=(100, 50, 200)))
        self.send(minute(2, HOUR + 60))
        self.conn.execute("UPDATE minute SET load_a_avg = NULL, load_a_min = NULL, "
                          "load_a_max = NULL WHERE seq = 2")
        self.assertEqual(self.trend("load_a", now_s=HOUR + 60)["fields"]["load_a"]["avg"][-1], 100)

    def test_backfill_with_only_a_maximum(self):
        self.send(golden("backfill_minute"))
        orion = self.trend("orion_in_a")["fields"]["orion_in_a"]
        self.assertEqual([orion[p][-1] for p in ("avg", "min", "max")], [None, None, 0])

    def test_edges_and_rows_without_a_time(self):
        start = self.trend("load_a", range_word="24h")["t"][0]
        self.send(minute(1, start - 1, load=(1, 1, 1)))
        self.send(minute(2, start, load=(2, 2, 2)))
        self.send(minute(3, None, boot=43, uptime_s=60, load=(3, 3, 3)))
        found = self.trend("load_a", range_word="24h")["fields"]["load_a"]["max"]
        self.assertEqual([v for v in found if v is not None], [2])
        self.assertEqual(found[0], 2)

    def test_bad_arguments(self):
        for word, fields in (("1h", ["load_a"]), (None, ["load_a"]), ("24h", ["other"]),
                             ("24h", []), ("24h", [""]), ("24h", ["battery_w"]),
                             ("24h", ["load_a", 'x" FROM minute --'])):
            with self.assertRaises(query.BadArgument):
                query.trend(self.conn, LABEL, T, word, fields)


class AlarmsTest(Case):
    def ids(self, state="all", limit=100, before=None):
        out = self.ok(query.alarms(self.conn, LABEL, state, limit, before))
        return [a["id"] for a in out["alarms"]]

    def test_order_pages_and_state(self):
        for raised_s, cleared_s in ((T, T + 9), (T + 50, None), (T - 50, T), (T, None)):
            self.insert("alarm", name="battery_low", raised_s=raised_s, cleared_s=cleared_s)
        self.insert("alarm", label="demo2", name="battery_low", raised_s=T)
        self.assertEqual(self.ids(), [2, 4, 1, 3])
        self.assertEqual(self.ids("open"), [2, 4])
        self.assertEqual(self.ids(limit=2), [2, 4])
        self.assertEqual(self.ids(limit=2, before=4), [1, 3])
        self.assertEqual(self.ids(before=99), [])

    def test_scale(self):
        for name, unit, decimals in (("battery_low", "%", 1), ("low_voltage", "V", 3),
                                     ("shunt_lost", "s", 0), ("shore_lost", "s", 0),
                                     ("soc_not_synced", "min", 0), ("trailer_offline", "s", 0),
                                     ("other", None, 0)):
            self.insert("alarm", name=name, raised_s=T)
            alarm = query.alarms(self.conn, LABEL, "open", 1)["alarms"][0]
            self.assertEqual((alarm["name"], alarm["unit"], alarm["decimals"]),
                             (name, unit, decimals))
        self.assertNotIn("receipt", alarm)

    def test_limits(self):
        with db.write(self.conn):
            for n in range(501):
                self.insert("alarm", name="battery_low", raised_s=T + n)
        self.assertEqual(len(self.ids(limit=10 ** 9)), 500)
        with self.assertRaises(query.BadArgument):
            self.ids(limit=0)
        with self.assertRaises(query.BadArgument):
            self.ids(state="closed")


class EventsTest(Case):
    def events(self, limit=100, before_s=None):
        return self.ok(query.events(self.conn, LABEL, limit, before_s))["events"]

    def test_events(self):
        self.send(golden("event", seq=1, time=T))
        final = golden("event", seq=2, time=T + 60, uptime_s=UP + 60, event_name="final_status",
                       soc_pct=500)
        for name in ("alarm", "level", "value", "threshold"):
            del final[name]
        self.send(final)
        self.send(golden("event", seq=1, boot=43, time=None, uptime_s=5), now_s=T + 30)
        out = self.events()
        self.assertEqual([(e["boot"], e["seq"]) for e in out], [(42, 2), (43, 1), (42, 1)])
        self.assertEqual((out[0]["body"], out[0]["unit"], out[0]["decimals"]),
                         ({"soc_pct": 500}, "%", 1))
        self.assertIsNone(out[1]["time_s"])
        self.assertEqual(out[2]["body"], {"alarm": "battery_low", "level": "warning",
                                          "value": 399, "threshold": 400})
        self.assertEqual((out[2]["unit"], out[2]["decimals"]), ("%", 1))
        self.assertEqual([e["seq"] for e in self.events(before_s=T + 30)], [1])
        self.assertEqual(len(self.events(limit=1)), 1)

    def test_limit_is_capped(self):
        with db.write(self.conn):
            for n in range(501):
                self.send(golden("event", seq=n + 1))
        self.assertEqual(len(self.events(limit=501)), 500)


class HealthTest(Case):
    def health(self, now_s=T):
        return self.ok(query.health(self.conn, LABEL, now_s))

    def missing(self, now_s=T):
        return self.health(now_s)["last_24h"]["missing_seq"]

    def test_empty_database(self):
        out = self.health()
        self.assertEqual(out["devices"]["orion"],
                         {"state": None, "coverage_pct": None, "age_s": None})
        self.assertEqual((out["plc"], out["system"], out["boot"], out["minute_age_s"]),
                         (None, None, None, None))
        self.assertEqual(out["last_24h"], {"rows": {"minute": 0, "event": 0}, "rejects": {},
                                           "missing_seq": 0})

    def test_devices_and_controller(self):
        self.send(golden("status"))
        older = minute(1, T - 60)
        newest = minute(2, T)
        newest["orion"]["coverage_pct"] = 40
        self.send(newest)
        self.send(older)
        out = self.health(T + 10)
        self.assertEqual(out["devices"]["orion"],
                         {"state": "online", "coverage_pct": 40, "age_s": 0})
        self.assertEqual(out["devices"]["solar"]["age_s"], 2)
        self.assertEqual((out["minute_time_s"], out["minute_age_s"]), (T, 10))
        self.assertEqual(out["plc"]["plc_v"], 12.99)
        self.assertEqual(out["system"]["counter_id"], COUNTER)
        self.assertEqual((out["boot"], out["boot_seen_s"]), (42, T))

    def test_ages_with_an_uncertain_clock(self):
        self.send(golden("status", time=T + 3600, time_uncertain=True), now_s=T)
        self.send(minute(1, T + 3600, time_uncertain=True), now_s=T + 60)
        out = self.health(T + 1800)
        self.assertEqual((out["status_age_s"], out["minute_age_s"]), (1800, 1740))

    def test_newest_minute_may_have_no_time(self):
        self.send(minute(1, T))
        record = minute(1, None, boot=43, uptime_s=60)
        record["shunt"]["coverage_pct"] = 7
        self.send(record, now_s=T + 90)
        out = self.health(T + 100)
        self.assertEqual((out["minute_time_s"], out["minute_age_s"]), (None, 10))
        self.assertEqual(out["devices"]["shunt"]["coverage_pct"], 7)

    def test_missing_seq(self):
        self.send(minute(10, T - 300))
        self.send(minute(11, T - 240))
        self.send(golden("event", seq=13, time=T - 100, uptime_s=UP - 100))
        self.send(minute(16, T))
        self.assertEqual(self.missing(), 3)  # 12, 14, 15; not 1 to 9
        self.send(golden("backfill_minute", seq=14, time=T - 60, uptime_s=UP - 60))
        self.assertEqual(self.missing(), 2)

    def test_missing_seq_at_the_start_of_a_boot(self):
        self.send(minute(4, T))
        self.assertEqual(self.missing(), 0)
        self.send(golden("minute", boot=43, seq=3, time=T + 200, uptime_s=180), now_s=T + 200)
        self.assertEqual(self.missing(T + 200), 2)

    def test_only_the_last_24_hours(self):
        self.send(minute(1, T - 86400))
        self.send(minute(5, T))
        self.ingest.handle("tm/demo1/other", "x", False, T - 86400)
        self.ingest.handle("tm/demo1/other", "x", False, T)
        self.ingest.handle("tm/demo1/minute", "x", False, T)
        self.assertEqual(self.health()["last_24h"], {
            "rows": {"minute": 1, "event": 0}, "rejects": {"not_json": 1, "unknown_topic": 1},
            "missing_seq": 0})


class ConfigTest(Case):
    def test_config(self):
        self.assertIsNone(self.ok(query.config(self.conn, LABEL))["config"])
        self.send(golden("config"))
        out = self.ok(query.config(self.conn, LABEL))
        self.assertEqual(out["config"]["thresholds"]["battery_low"],
                         {"raise": 40.0, "clear": 45.0, "delay_s": 300})
        self.assertEqual(out["config_received_s"], T)
        self.assertIn("storage", out["modes"])
        self.assertEqual(len(out["alarms"]), 19)
        self.assertEqual(out["alarms"]["low_voltage"], {
            "unit": "V", "decimals": 3, "lo": 11000, "hi": 12800, "settable": True,
            "level": "critical"})
        self.assertEqual(out["alarms"]["soc_not_synced"]["unit"], "days")
        self.assertEqual((out["alarms"]["shore_lost"]["unit"], out["alarms"]["shore_lost"]["hi"]),
                         ("s", 600))
        self.assertEqual((out["alarms"]["pack_offline"]["unit"],
                          out["alarms"]["pack_offline"]["settable"]), (None, False))


class RequestsTest(Case):
    def test_requests(self):
        for number in range(1, 503):
            self.insert("request", request=number, kind="in_live", body="{}", sent_s=T)
        self.insert("request", request=900, label="demo2")
        out = self.ok(query.requests(self.conn, LABEL, 1000))["requests"]
        self.assertEqual((len(out), out[0]["request"]), (500, 502))
        self.assertEqual(set(out[0]), {"request", "kind", "body", "by", "sent_s", "expires_s",
                                       "result", "answered_s"})


if __name__ == "__main__":
    unittest.main()
