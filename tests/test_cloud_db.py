"""Contract tests for the cloud database. Every later slice must pass them.

Run: python3 -m unittest tests.test_cloud_db
"""
import os
import sqlite3
import tempfile
import threading
import unittest

from cloud import db
from telemetry import registry

REG = registry.load()

COLUMNS = {
    "meta": "name value",
    "device": "label counter_id boot uptime_s mode last_seen_s status_text status_time_s "
              "status_received_s config_text config_received_s boot_seen_s",
    "boot_ref": "label counter_id boot time_s uptime_s",
    "minute": "label counter_id boot seq time_s placed time_uncertain uptime_s window_s mode "
              "source received_s "
              "battery_v_avg battery_v_min battery_v_max battery_a_avg battery_a_min "
              "battery_a_max soc_pct battery_temp_c orion_in_v_avg orion_in_v_min "
              "orion_in_v_max orion_in_a_avg orion_in_a_min orion_in_a_max orion_out_a_avg "
              "orion_out_a_min orion_out_a_max orion_state orion_error pv_v_avg pv_v_min "
              "pv_v_max pv_w_avg pv_w_min pv_w_max solar_a_avg solar_a_min solar_a_max "
              "solar_state solar_temp_c plc_v_avg plc_v_min plc_v_max enclosure_temp_c ac_on "
              "inverter_cmd load_a_avg load_a_min load_a_max "
              "shunt_device_state shunt_coverage orion_device_state orion_coverage "
              "solar_device_state solar_coverage alarms not_valid",
    "event": "label counter_id boot seq time_s placed time_uncertain uptime_s event_name "
             "source late received_s body",
    "totals": "label time_s counter_id boot reset_count solar_wh orion_wh load_wh "
              "shunt_discharged_wh shunt_charged_wh",
    "alarm": "id label name origin level raised_s value threshold fault_code opened_by "
             "cleared_s cleared_by hold_until_s history ack_s ack_by ack_via push_state "
             "push_sent_s push_count receipt receipt_checked_s push_note",
    "request": "request label kind body by sent_s expires_s result answered_s",
    "report": "id label name start_s stop_s started_by stopped_by",
    "reject": "id received_s topic reason size",
}
PRIMARY = {
    "meta": ["name"], "device": ["label"], "boot_ref": ["label", "counter_id", "boot"],
    "minute": ["label", "counter_id", "boot", "seq"],
    "event": ["label", "counter_id", "boot", "seq"], "totals": ["label", "time_s"],
    "alarm": ["id"], "request": ["request"], "report": ["id"], "reject": ["id"],
}
INDEXED = {"minute": ["label", "time_s"], "event": ["label", "time_s"],
           "alarm": ["label", "cleared_s"]}


def info(conn, table):
    return conn.execute("PRAGMA table_info(%s)" % table).fetchall()


def dump(conn):
    return list(conn.iterdump())


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)

    def count(self, table):
        return self.conn.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def test_tables_and_columns(self):
        tables = {r["name"] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
        self.assertEqual(tables, set(COLUMNS))
        for table, names in COLUMNS.items():
            with self.subTest(table=table):
                rows = info(self.conn, table)
                self.assertEqual([r["name"] for r in rows], names.split())
                primary = sorted((r["pk"], r["name"]) for r in rows if r["pk"])
                self.assertEqual([name for _, name in primary], PRIMARY[table])

    def test_indexes(self):
        for table, names in INDEXED.items():
            with self.subTest(table=table):
                found = [[c["name"] for c in self.conn.execute(
                    "PRAGMA index_info(%s)" % i["name"])]
                    for i in self.conn.execute("PRAGMA index_list(%s)" % table).fetchall()]
                self.assertIn(names, found)

    def test_minute_columns(self):
        columns = db.minute_columns(REG)
        self.assertEqual(len(columns), 39)
        self.assertEqual(columns[:3], [("battery_v_avg", "battery_v", "avg"),
                                       ("battery_v_min", "battery_v", "min"),
                                       ("battery_v_max", "battery_v", "max")])
        self.assertIn(("soc_pct", "soc_pct", "last"), columns)
        self.assertIn(("orion_state", "orion_state", "last"), columns)

    def test_write_commits_and_rolls_back(self):
        with db.write(self.conn):
            self.conn.execute("INSERT INTO report (name) VALUES ('kept')")
        with self.assertRaises(KeyError):
            with db.write(self.conn):
                self.conn.execute("INSERT INTO report (name) VALUES ('dropped')")
                raise KeyError
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual([r["name"] for r in self.conn.execute("SELECT name FROM report")],
                         ["kept"])

    def test_write_nested(self):
        with db.write(self.conn):
            with db.write(self.conn):
                self.conn.execute("INSERT INTO report (name) VALUES ('inner')")
            self.assertTrue(self.conn.in_transaction)
        self.assertEqual(self.count("report"), 1)
        with self.assertRaises(KeyError):
            with db.write(self.conn):
                with db.write(self.conn):
                    self.conn.execute("INSERT INTO report (name) VALUES ('inner')")
                raise KeyError
        self.assertEqual(self.count("report"), 1)

    def test_device(self):
        row = db.device(self.conn, "demo1")
        self.assertEqual((row["label"], row["last_seen_s"]), ("demo1", None))
        with db.write(self.conn):
            self.conn.execute("UPDATE device SET last_seen_s = 5")
        self.assertEqual(db.device(self.conn, "demo1")["last_seen_s"], 5)
        self.assertEqual(self.count("device"), 1)

    def test_ack_alarm_once(self):
        with db.write(self.conn):
            alarm_id = self.conn.execute(
                "INSERT INTO alarm (label, name) VALUES ('demo1', 'soc_low')").lastrowid
        self.assertFalse(db.ack_alarm(self.conn, alarm_id + 1, "a@example.com", "dashboard", 9))
        self.assertTrue(db.ack_alarm(self.conn, alarm_id, "a@example.com", "dashboard", 10))
        self.assertFalse(db.ack_alarm(self.conn, alarm_id, "b@example.com", "pushover", 20))
        row = self.conn.execute("SELECT * FROM alarm").fetchone()
        self.assertEqual((row["ack_s"], row["ack_by"], row["ack_via"], row["cleared_s"]),
                         (10, "a@example.com", "dashboard", None))

    def test_reject_keeps_newest(self):
        with db.write(self.conn):
            for n in range(1005):
                db.reject(self.conn, n, "tm/demo1/minute", "bad_form", 3)
        row = self.conn.execute(
            "SELECT count(*), min(received_s), max(received_s) FROM reject").fetchone()
        self.assertEqual(tuple(row), (1000, 5, 1004))


class FileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "test.db")

    def open(self, reg=None):
        conn = db.open(self.path, reg)
        self.addCleanup(conn.close)
        return conn

    def test_settings(self):
        conn = self.open()
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        self.assertIs(conn.row_factory, sqlite3.Row)

    def test_open_twice_changes_nothing(self):
        conn = self.open()
        db.device(conn, "demo1")
        before = dump(conn)
        conn.close()
        self.assertEqual(dump(self.open()), before)

    def test_new_registry_field(self):
        conn = self.open()
        with db.write(conn):
            conn.execute("INSERT INTO minute (label, counter_id, boot, seq, battery_v_avg) "
                         "VALUES ('demo1', 1, 2, 3, 13012)")
        conn.close()
        extra = REG.fields["battery_v"]._replace(name="extra_v")
        reg = REG._replace(fields=dict(REG.fields, extra_v=extra))
        conn = self.open(reg)
        row = conn.execute("SELECT * FROM minute").fetchone()
        self.assertEqual((row["seq"], row["battery_v_avg"]), (3, 13012))
        self.assertEqual((row["extra_v_avg"], row["extra_v_min"], row["extra_v_max"]),
                         (None, None, None))

    def test_column_collision_is_refused(self):
        field = REG.fields["soc_pct"]._replace(name="orion_device_state")
        with self.assertRaises(ValueError):
            db.open(":memory:", REG._replace(fields=dict(REG.fields, orion_device_state=field)))

    def test_newer_schema_is_refused(self):
        conn = self.open()
        with db.write(conn):
            conn.execute("UPDATE meta SET value = ? WHERE name = 'schema'", (str(db.SCHEMA + 1),))
        before = dump(conn)
        with self.assertRaises(ValueError):
            db.open(self.path)
        self.assertEqual(dump(conn), before)

    def test_two_threads_write(self):
        errors = []

        def work(conn):
            try:
                for n in range(100):
                    with db.write(conn):
                        conn.execute("INSERT INTO report (start_s) VALUES (?)", (n,))
            except Exception as e:  # reported by the assertion below
                errors.append(e)

        for shared in (False, True):
            with self.subTest(shared_connection=shared):
                first = self.open()
                with db.write(first):
                    first.execute("DELETE FROM report")
                second = first if shared else self.open()
                threads = [threading.Thread(target=work, args=(c,)) for c in (first, second)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                self.assertEqual(errors, [])
                self.assertEqual(first.execute("SELECT count(*) FROM report").fetchone()[0], 200)


if __name__ == "__main__":
    unittest.main()
