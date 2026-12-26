"""Contract tests for the alarm book: rules A1 to A10 of the cloud plan.

Run: python3 -m unittest tests.test_cloud_alarmbook
"""
import copy
import json
import os
import unittest

from cloud import alarmbook, db, ingest
from telemetry import messages, registry

VECTORS = os.path.join(os.path.dirname(messages.__file__), "vectors")
T = 1800033660  # time of the golden records
UP = 1092660  # their uptime
BOOT = 42
OPEN = {"cleared_s": None}


def golden(kind):
    with open(os.path.join(VECTORS, kind + ".json"), encoding="utf-8") as f:
        return json.load(f)["record"]


STATUS, EVENT, MINUTE = golden("status"), golden("event"), golden("minute")


class Case(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.ingest = ingest.Ingest(self.conn, "demo1")
        self.book = alarmbook.Book(self.conn, "demo1", T)
        self.seq = 0

    def send(self, record, now_s, retain=False):
        kind = record["message"]
        facts = self.ingest.handle(messages.topic("demo1", kind), messages.build(kind, record),
                                   retain, now_s)
        self.assertEqual(len(facts), 1)
        for fact in facts:
            self.book.observe(fact, now_s)

    def status(self, at, alarms=(), now_s=None, retain=False, **changes):
        """Send a status of time `at`. `alarms` maps a name to (level, active_s)."""
        record = copy.deepcopy(STATUS)
        record.update(time=at, uptime_s=UP + at - T, alarms={
            n: {"level": level, "active_s": s} for n, (level, s) in dict(alarms).items()})
        record.update(changes)
        self.send(record, at if now_s is None else now_s, retain)

    def event(self, name, at, now_s=None, backfill=False, head=None, **body):
        self.seq += 1
        record = {n: EVENT[n] for n in ("v", "time_uncertain")}
        record.update(message="backfill_event" if backfill else "event", boot=BOOT,
                      seq=self.seq, time=at, uptime_s=UP + at - T, event_name=name)
        record.update(body)
        record.update(head or {})
        self.send(record, at if now_s is None else now_s)
        return record

    def raised(self, at, alarm="battery_low", level="warning", **kw):
        kw = dict({"value": 399, "threshold": 400}, **kw)
        return self.event("alarm_raised", at, alarm=alarm, level=level, **kw)

    def cleared(self, at, active_s, alarm="battery_low", level="warning", **kw):
        return self.event("alarm_cleared", at, alarm=alarm, level=level, value=451,
                          active_s=active_s, **kw)

    def booted(self, at, **kw):
        self.event("boot", at, reset_reason="power_on", firmware="0.3.0", **kw)

    def rows(self):
        return [dict(r) for r in self.conn.execute("SELECT * FROM alarm ORDER BY id")]

    def check(self, *expected):
        """Compare the given columns of every instance, in order."""
        rows = self.rows()
        self.assertEqual(len(rows), len(expected), rows)
        self.assertEqual([{n: r[n] for n in e} for r, e in zip(rows, expected)], list(expected))


class LiveEventTest(Case):  # A1, A2, A8
    def test_raise_then_clear(self):
        self.raised(T, now_s=T + 1)
        self.check({"label": "demo1", "name": "battery_low", "origin": "device",
                    "level": "warning", "raised_s": T, "value": 399, "threshold": 400,
                    "fault_code": None, "opened_by": "event", "cleared_s": None, "history": 0,
                    "push_state": "pending", "push_count": 0, "ack_s": None})
        self.cleared(T + 60, 60, now_s=T + 61)
        self.check({"cleared_s": T + 60, "cleared_by": "event", "push_state": "pending",
                    "history": 0})

    def test_level_decides_push_state(self):
        self.raised(T, "battery_critical", "critical")
        self.raised(T, "no_solar", "information", value=20, threshold=100)
        self.event("alarm_raised", T, alarm="orion_fault", level="warning", value=2,
                   fault_code=2)
        self.check({"push_state": "pending"}, {"push_state": "none"},
                   {"push_state": "pending", "fault_code": 2, "threshold": None})

    def test_second_raise_opens_nothing(self):
        self.raised(T)
        self.raised(T + 5)
        self.check({"raised_s": T, "cleared_s": None})

    def test_raise_again_after_clear_is_a_new_instance(self):
        self.raised(T)
        self.cleared(T + 10, 10)
        self.raised(T + 20)
        self.check({"cleared_s": T + 10}, {"raised_s": T + 20, "cleared_s": None})

    def test_event_without_time_uses_arrival(self):
        self.raised(T, now_s=T + 3, head={"time": None})
        self.cleared(T, 5, now_s=T + 8, head={"time": None})
        self.check({"raised_s": T + 3, "cleared_s": T + 8})

    def test_clear_is_never_before_raise(self):
        self.raised(T, now_s=T + 100, head={"time": None})
        self.cleared(T + 50, 50, now_s=T + 101, head={"time_uncertain": True})
        self.check({"raised_s": T + 100, "cleared_s": T + 100})

    def test_clear_of_nothing(self):
        self.raised(T, "low_voltage", "critical", value=11900, threshold=12000)
        clear = self.cleared(T, 60)
        expected = ({"name": "low_voltage", "cleared_s": None},
                    {"name": "battery_low", "raised_s": T - 60, "cleared_s": T, "history": 1,
                     "opened_by": "backfill", "cleared_by": "backfill", "push_state": "none"})
        self.check(*expected)
        self.send(clear, T + 1)  # a duplicate
        self.cleared(T, 60)  # the same alarm in another event
        self.check(*expected)

    def test_clear_of_nothing_without_a_place_in_time(self):
        self.cleared(T, 60, head={"time": None})
        self.check()

    def test_clear_after_a_clear_by_status_changes_nothing(self):
        for active_s in (50, 500):
            with self.subTest(active_s=active_s):
                self.setUp()
                self.raised(T)
                self.status(T + 600)
                self.cleared(T + 550, active_s, now_s=T + 601)
                self.check({"cleared_s": T + 600, "cleared_by": "status", "history": 0})

    def test_queued_events_after_the_status_that_opened(self):
        self.status(T + 45, {"battery_low": ("warning", 5)})
        self.raised(T, now_s=T + 46)
        self.cleared(T + 20, 20, now_s=T + 46)
        self.raised(T + 40, now_s=T + 46)
        self.check({"raised_s": T + 40, "opened_by": "status", "cleared_s": None,
                    "push_state": "pending", "history": 0},
                   {"raised_s": T, "cleared_s": T + 20, "push_state": "none", "history": 1})
        self.cleared(T + 40, 0, now_s=T + 47)  # raised and cleared in the same second
        self.assertEqual(self.rows()[0]["cleared_s"], T + 40)

    def test_duplicate_does_nothing(self):  # A8
        first = self.raised(T)
        self.cleared(T + 10, 10)
        self.send(first, T + 20)
        self.check({"cleared_s": T + 10})


class EpisodeTest(Case):  # A2, A3: which clear belongs to the open instance
    LOW = {"battery_low": ("warning", 10)}

    def pending(self, start):
        """Check for one instance that notifies, open since `start`."""
        rows = [r for r in self.rows() if r["push_state"] == "pending"]
        self.assertEqual([(r["raised_s"], r["cleared_s"]) for r in rows], [(start, None)])

    def test_late_events_of_an_earlier_episode(self):
        for start in (T + 890, T + 500):  # the last raise is current, or late too
            for backfill in (False, True):
                for restart in (False, True):
                    with self.subTest(start=start, backfill=backfill, restart=restart):
                        self.setUp()
                        now_s = T + 901
                        self.status(T + 900, {"battery_low": ("warning", T + 900 - start)})
                        self.raised(T, now_s=now_s, backfill=backfill)
                        if restart:  # of the service
                            self.book = alarmbook.Book(self.conn, "demo1", now_s)
                        self.cleared(T + 20, 20, now_s=now_s, backfill=backfill)
                        self.pending(start)
                        self.raised(start, now_s=now_s, backfill=backfill)
                        self.status(T + 960, {"battery_low": ("warning", T + 960 - start)})
                        self.pending(start)
                        self.check({"value": None}, {"raised_s": T, "cleared_s": T + 20,
                                                     "history": 1, "push_state": "none"})
                        self.cleared(T + 970, T + 970 - start)
                        self.check({"raised_s": start, "cleared_s": T + 970,
                                    "cleared_by": "event"}, {"history": 1})

    def test_several_earlier_episodes(self):
        self.status(T + 900, self.LOW)
        for at in (T, T + 200, T + 400):
            self.raised(at, now_s=T + 901)
            self.cleared(at + 20, 20, now_s=T + 901)
        self.pending(T + 890)
        self.assertEqual([r["raised_s"] for r in self.rows()[1:]], [T, T + 200, T + 400])

    def test_one_earlier_raise_of_the_same_episode(self):
        self.status(T + 900, self.LOW, boot=BOOT + 1, uptime_s=20)
        self.raised(T, now_s=T + 901)
        self.pending(T)
        self.cleared(T + 910, 910, head={"boot": BOOT + 1, "uptime_s": 30})
        self.check({"raised_s": T, "value": 399, "cleared_s": T + 910, "cleared_by": "event"})

    def test_raise_without_time_then_certain_clear(self):
        for now_s in (T + 202, T + 500):  # current, late
            with self.subTest(now_s=now_s):
                self.setUp()
                self.raised(T, now_s=T + 201, head={"time": None})
                self.cleared(T + 150, 150, now_s=now_s)
                self.check({"raised_s": T, "cleared_s": T + 150, "cleared_by": "event",
                            "history": 0})

    def test_clock_that_ran_ahead_then_certain_clear(self):
        for by_status in (False, True):
            for now_s in (T + 60, T + 500):
                with self.subTest(by_status=by_status, now_s=now_s):
                    self.setUp()
                    if by_status:
                        self.status(T + 9000, self.LOW, now_s=T + 10, uptime_s=UP + 10,
                                    time_uncertain=True)
                    else:
                        self.raised(T, now_s=T, head={"time": T + 9000, "time_uncertain": True})
                    self.cleared(T + 50, 50, now_s=now_s)
                    self.check({"raised_s": T, "cleared_s": T + 50, "cleared_by": "event"})

    def test_earlier_clear_with_an_uncertain_clock(self):
        self.status(T + 45, {"battery_low": ("warning", 5)})
        self.cleared(T + 20, 20, now_s=T + 46, head={"time": None})
        self.cleared(T + 20, 20, now_s=T + 46, head={"time": T + 80, "time_uncertain": True})
        self.pending(T + 40)

    def test_clear_after_the_counter_changed(self):
        self.status(T)
        self.raised(T)
        self.status(T + 10, self.LOW, boot=1, uptime_s=5,
                    system=dict(STATUS["system"], counter_id=7))
        self.cleared(T + 20, 20, head={"boot": 1, "uptime_s": 15})
        self.check({"cleared_s": T + 20})

    def test_starts_are_kept_only_while_open(self):
        self.raised(T)
        self.status(T + 5, dict(self.LOW, battery_hot=("critical", 1)))
        self.cleared(T + 10, 10)
        self.status(T + 20)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT name FROM meta")], ["schema"])


class BackfillTest(Case):  # A3, A4
    def test_raise_from_backfill_opens_nothing(self):
        self.raised(T - 60, now_s=T, backfill=True)
        self.check()

    def test_late_raise(self):
        self.raised(T, now_s=T + 301)
        self.check()
        self.raised(T, now_s=T + 300)
        self.check({"push_state": "pending"})

    def test_raise_corrects_instance_opened_by_status(self):
        for backfill in (True, False):
            with self.subTest(backfill=backfill):
                self.setUp()
                self.status(T, {"battery_low": ("warning", 100)})
                self.raised(T - 50, now_s=T + 400, backfill=backfill)
                self.check({"raised_s": T - 100, "value": None})
                self.raised(T - 700, now_s=T + 400, backfill=backfill)
                self.check({"raised_s": T - 700, "value": 399, "threshold": 400,
                            "opened_by": "status", "cleared_s": None, "push_state": "pending"})

    def test_raise_does_not_change_instance_opened_by_event(self):
        self.raised(T)
        self.raised(T - 700, now_s=T, backfill=True, value=390)
        self.check({"raised_s": T, "value": 399})

    def test_clear_corrects_clear_by_status(self):  # A4 a
        self.raised(T)
        self.status(T + 1000)
        self.check({"cleared_s": T + 1000, "cleared_by": "status"})
        self.cleared(T + 500, 500, now_s=T + 1010, backfill=True)
        self.check({"cleared_s": T + 500, "cleared_by": "backfill", "history": 0})

    def test_known_raise_is_not_repeated(self):  # A4 b
        self.raised(T)
        self.cleared(T + 60, 60)
        self.cleared(T + 60, 180, now_s=T + 100, backfill=True)
        self.check({"cleared_s": T + 60, "cleared_by": "event"})
        self.cleared(T + 60, 181, now_s=T + 100, backfill=True)
        self.check({"cleared_by": "event"}, {"raised_s": T - 121, "history": 1})

    def test_unknown_alarm_becomes_history(self):  # A4 c
        self.cleared(T - 500, 100, now_s=T, backfill=True)
        self.check({"raised_s": T - 600, "cleared_s": T - 500, "level": "warning", "history": 1,
                    "origin": "device", "opened_by": "backfill", "cleared_by": "backfill",
                    "push_state": "none"})

    def test_late_live_clear_of_unknown_alarm_becomes_history(self):
        self.cleared(T, 100, now_s=T + 301)
        self.check({"raised_s": T - 100, "cleared_s": T, "history": 1, "push_state": "none"})

    def test_backfill_never_closes(self):
        self.raised(T)
        self.cleared(T + 60, 60, now_s=T + 70, backfill=True)
        self.assertIsNone(self.rows()[0]["cleared_s"])

    def test_late_live_clear_closes_only_an_older_instance(self):  # A2
        self.raised(T)
        self.cleared(T - 10, 100, now_s=T + 400)
        self.check(OPEN, {"raised_s": T - 110, "history": 1})
        self.cleared(T + 60, 60, now_s=T + 400)
        self.check({"cleared_s": T + 60, "cleared_by": "event"}, {"history": 1})

    def test_event_without_time_uses_the_computed_time(self):
        self.status(T)
        self.cleared(T - 500, 100, now_s=T, backfill=True, head={"time": None})
        self.check({"raised_s": T - 600, "cleared_s": T - 500})

    def test_event_that_cannot_be_placed_is_left_out(self):
        self.status(T)
        self.cleared(T, 100, backfill=True, head={"time": None, "boot": BOOT - 1})
        self.raised(T, backfill=True, head={"time": None, "boot": BOOT - 1})
        self.check()

    def test_cleared_in_an_outage(self):
        self.raised(T)
        self.conn.execute("UPDATE alarm SET push_state = 'sent'")  # as the sender does
        self.book.tick(T + 900)
        self.status(T + 2000)
        self.raised(T, now_s=T + 2001, backfill=True)
        self.cleared(T + 600, 600, now_s=T + 2002, backfill=True)
        self.check({"raised_s": T, "cleared_s": T + 600, "push_state": "sent"},
                   {"name": alarmbook.OFFLINE, "cleared_s": T + 2000})


class StatusTest(Case):  # A5, A7
    LOW = {"battery_low": ("warning", 100)}

    def test_unknown_active_alarm_opens_once(self):
        self.status(T, self.LOW, now_s=T + 2)
        expected = {"name": "battery_low", "origin": "device", "level": "warning",
                    "raised_s": T - 100, "opened_by": "status", "cleared_s": None,
                    "push_state": "pending", "history": 0}
        self.check(expected)
        self.status(T, self.LOW, now_s=T + 3)
        self.status(T + 60, {"battery_low": ("warning", 160)})
        self.check(expected)

    def test_information_does_not_notify(self):
        self.status(T, {"no_solar": ("information", 5)})
        self.check({"push_state": "none"})

    def test_absent_alarm_is_closed(self):
        self.status(T, dict(self.LOW, battery_hot=("critical", 5)))
        self.status(T + 60, self.LOW, now_s=T + 62)
        self.assertEqual({r["name"]: (r["cleared_s"], r["cleared_by"]) for r in self.rows()}, {
            "battery_low": (None, None), "battery_hot": (T + 60, "status")})

    def test_status_without_time(self):
        self.status(T, self.LOW, now_s=T + 10, time=None)
        self.check({"raised_s": T - 90})

    def test_older_status_does_nothing(self):
        self.status(T)
        self.status(T - 60, self.LOW, now_s=T + 1)
        self.check()

    def test_late_or_retained_status_does_nothing(self):  # A7
        self.status(T - 1000, now_s=T - 1000)
        self.raised(T, "battery_hot", "critical", value=46, threshold=45)
        self.status(T + 1, self.LOW, now_s=T + 302)
        self.status(T + 400, self.LOW, retain=True)
        self.check({"name": "battery_hot", "cleared_s": None})
        self.assertEqual(db.device(self.conn, "demo1")["status_time_s"], T + 400)


class HoldTest(Case):  # A6
    def setUp(self):
        super().setUp()
        self.status(T - 2000, now_s=T - 2000)
        self.raised(T)

    def test_boot_event(self):
        self.booted(T + 10)
        self.status(T + 11)
        self.status(T + 909)
        self.check(OPEN)
        self.status(T + 910)
        self.check({"cleared_s": T + 910, "cleared_by": "status"})

    def test_status_of_a_new_boot(self):
        for retain in (False, True):
            with self.subTest(retain=retain):
                self.setUp()
                self.status(T + 10, boot=BOOT + 1, uptime_s=5, retain=retain)
                self.status(T + 909, boot=BOOT + 1, uptime_s=904)
                self.check(OPEN)
                self.status(T + 910, boot=BOOT + 1, uptime_s=905)
                self.check({"cleared_s": T + 910})

    def test_first_status_ever_is_not_a_restart(self):
        Case.setUp(self)
        self.raised(T)
        self.status(T + 10)
        self.check({"cleared_s": T + 10, "cleared_by": "status"})

    def test_restart_is_found_after_the_service_restarts(self):
        self.book = alarmbook.Book(self.conn, "demo1", T + 5)
        self.status(T + 10, boot=BOOT + 1, uptime_s=5)
        self.check({"cleared_s": None, "hold_until_s": T + 910})

    def test_status_with_another_counter(self):
        system = dict(STATUS["system"], counter_id=7)
        self.status(T + 10, boot=1, uptime_s=5, system=system)
        self.check({"cleared_s": None, "hold_until_s": T + 910})

    def test_clear_event_closes_a_held_instance(self):
        self.booted(T + 10)
        self.cleared(T + 20, 20)
        self.check({"cleared_s": T + 20, "cleared_by": "event"})

    def test_boot_from_backfill_does_not_hold(self):
        self.booted(T + 10, backfill=True)
        self.status(T + 11)
        self.check({"cleared_s": T + 11})

    def test_hold_is_for_instances_open_at_the_boot(self):
        self.cleared(T + 5, 5)
        self.booted(T + 10)
        self.raised(T + 20)
        self.status(T + 30)
        self.check({"cleared_s": T + 5}, {"cleared_s": T + 30})


class OfflineTest(Case):  # A9
    def test_not_before_the_service_has_run_for_the_limit(self):
        self.status(T - 5000, now_s=T - 5000)
        self.book.tick(T + 899)
        self.check()
        self.book.tick(T + 900)
        self.book.tick(T + 901)
        self.check({"name": "trailer_offline", "origin": "cloud", "level": "warning",
                    "raised_s": T + 900, "opened_by": "cloud", "cleared_s": None,
                    "push_state": "pending", "history": 0})

    def test_device_never_seen(self):
        self.book.tick(T + 899)
        self.check()
        self.book.tick(T + 900)
        self.check(OPEN)

    def test_storage_mode(self):
        self.status(T + 100, mode="storage")
        self.book.tick(T + 1299)
        self.check()
        self.book.tick(T + 1300)
        self.check({"raised_s": T + 1300})

    def test_next_message_closes(self):
        self.status(T)
        self.book.tick(T + 900)
        self.status(T + 899, now_s=T + 901, retain=True)
        self.check(OPEN)
        self.send(dict(MINUTE, time=T + 950), T + 950)
        self.check({"cleared_s": T + 950, "cleared_by": "cloud"})
        self.book.tick(T + 1849)
        self.assertEqual(len(self.rows()), 1)
        self.book.tick(T + 1850)
        self.check({"cleared_s": T + 950}, {"raised_s": T + 1850, "cleared_s": None})

    def test_duplicate_shows_that_the_trailer_is_online(self):
        first = self.raised(T)
        self.book.tick(T + 900)
        self.send(first, T + 910)
        self.check(OPEN, {"cleared_s": T + 910})

    def test_status_and_boot_leave_it_to_the_cloud(self):
        self.status(T)
        self.book.tick(T + 900)
        self.status(T + 800, now_s=T + 901, retain=True, boot=BOOT + 1, uptime_s=1)
        self.check({"cleared_s": None, "hold_until_s": None})

    def test_name_is_free(self):
        reg = registry.load()
        alarms = dict(reg.alarms, trailer_offline=reg.alarms["battery_low"])
        with self.assertRaises(ValueError):
            alarmbook.Book(self.conn, "demo1", T, reg._replace(alarms=alarms))


class AcknowledgeTest(Case):  # A10
    def test_once_and_stays_open(self):
        self.raised(T)
        number = self.rows()[0]["id"]
        self.assertTrue(db.ack_alarm(self.conn, number, "user1", "dashboard", T + 5))
        self.assertFalse(db.ack_alarm(self.conn, number, "user2", "pushover", T + 6))
        acked = {"ack_s": T + 5, "ack_by": "user1", "ack_via": "dashboard"}
        self.check(dict(acked, cleared_s=None))
        self.raised(T + 10)
        self.check(dict(acked, cleared_s=None))
        self.cleared(T + 20, 20)
        self.check(dict(acked, cleared_s=T + 20))


if __name__ == "__main__":
    unittest.main()
