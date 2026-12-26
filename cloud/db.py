"""The SQLite store of the cloud service: schema, write lock, and shared helpers.

Numbers are the scaled integers of the message records. Times are UTC seconds.

Write only inside `with write(conn):`. Connections are in autocommit mode, so a
statement outside it is its own transaction and does not take the process lock.

The registry has fields named orion_state and solar_state (device codes). The
state of the device itself (online, lost, not_installed) is therefore in
<group>_device_state, not in <group>_state.
"""
import contextlib
import sqlite3
import threading

from telemetry import registry

SCHEMA = 1
REJECT_ROWS = 1000
PARTS = {"amm": ("avg", "min", "max"), "last": ("last",), None: ()}

_LOCK = threading.RLock()

_RECORD_KEY = ("label", "counter_id", "boot", "seq")

# table: ((column, SQL type), ...), primary key columns, index columns.
# An empty primary key means that a column declares it.
_TABLES = {
    "meta": ((("name", "TEXT PRIMARY KEY NOT NULL"), ("value", "TEXT")), (), ()),
    "device": ((
        ("label", "TEXT PRIMARY KEY NOT NULL"), ("counter_id", "INTEGER"), ("boot", "INTEGER"),
        ("uptime_s", "INTEGER"), ("mode", "TEXT"), ("last_seen_s", "INTEGER"),
        ("status_text", "TEXT"), ("status_time_s", "INTEGER"), ("status_received_s", "INTEGER"),
        ("config_text", "TEXT"), ("config_received_s", "INTEGER"), ("boot_seen_s", "INTEGER"),
    ), (), ()),
    "boot_ref": ((
        ("label", "TEXT NOT NULL"), ("counter_id", "INTEGER NOT NULL"),
        ("boot", "INTEGER NOT NULL"), ("time_s", "INTEGER"), ("uptime_s", "INTEGER"),
    ), ("label", "counter_id", "boot"), ()),
    "minute": ((
        ("label", "TEXT NOT NULL"), ("counter_id", "INTEGER NOT NULL"),
        ("boot", "INTEGER NOT NULL"), ("seq", "INTEGER NOT NULL"), ("time_s", "INTEGER"),
        ("placed", "INTEGER DEFAULT 0"), ("time_uncertain", "INTEGER DEFAULT 0"),
        ("uptime_s", "INTEGER"), ("window_s", "INTEGER"), ("mode", "TEXT"), ("source", "TEXT"),
        ("received_s", "INTEGER"), ("alarms", "TEXT"), ("not_valid", "TEXT"),
    ), _RECORD_KEY, ("label", "time_s")),
    "event": ((
        ("label", "TEXT NOT NULL"), ("counter_id", "INTEGER NOT NULL"),
        ("boot", "INTEGER NOT NULL"), ("seq", "INTEGER NOT NULL"), ("time_s", "INTEGER"),
        ("placed", "INTEGER DEFAULT 0"), ("time_uncertain", "INTEGER DEFAULT 0"),
        ("uptime_s", "INTEGER"), ("event_name", "TEXT"), ("source", "TEXT"),
        ("late", "INTEGER DEFAULT 0"), ("received_s", "INTEGER"), ("body", "TEXT"),
    ), _RECORD_KEY, ("label", "time_s")),
    "totals": ((
        ("label", "TEXT NOT NULL"), ("time_s", "INTEGER NOT NULL"), ("counter_id", "INTEGER"),
        ("boot", "INTEGER"), ("reset_count", "INTEGER"), ("solar_wh", "INTEGER"),
        ("orion_wh", "INTEGER"), ("load_wh", "INTEGER"), ("shunt_discharged_wh", "INTEGER"),
        ("shunt_charged_wh", "INTEGER"),
    ), ("label", "time_s"), ()),
    "alarm": ((
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"), ("label", "TEXT"), ("name", "TEXT"),
        ("origin", "TEXT"), ("level", "TEXT"), ("raised_s", "INTEGER"), ("value", "INTEGER"),
        ("threshold", "INTEGER"), ("fault_code", "INTEGER"), ("opened_by", "TEXT"),
        ("cleared_s", "INTEGER"), ("cleared_by", "TEXT"), ("hold_until_s", "INTEGER"),
        ("history", "INTEGER DEFAULT 0"), ("ack_s", "INTEGER"), ("ack_by", "TEXT"),
        ("ack_via", "TEXT"), ("push_state", "TEXT DEFAULT 'none'"), ("push_sent_s", "INTEGER"),
        ("push_count", "INTEGER DEFAULT 0"), ("receipt", "TEXT"),
        ("receipt_checked_s", "INTEGER"), ("push_note", "TEXT"),
    ), (), ("label", "cleared_s")),
    "request": ((
        ("request", "INTEGER PRIMARY KEY"), ("label", "TEXT"), ("kind", "TEXT"), ("body", "TEXT"),
        ("by", "TEXT"), ("sent_s", "INTEGER"), ("expires_s", "INTEGER"), ("result", "TEXT"),
        ("answered_s", "INTEGER"),
    ), (), ()),
    "report": ((
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"), ("label", "TEXT"), ("name", "TEXT"),
        ("start_s", "INTEGER"), ("stop_s", "INTEGER"), ("started_by", "TEXT"),
        ("stopped_by", "TEXT"),
    ), (), ()),
    "reject": ((
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"), ("received_s", "INTEGER"), ("topic", "TEXT"),
        ("reason", "TEXT"), ("size", "INTEGER"),
    ), (), ()),
}


def minute_columns(reg):
    """Return (column, field name, part) for each registry value of a minute, in order."""
    return [(f.name if part == "last" else f.name + "_" + part, f.name, part)
            for f in reg.fields.values() for part in PARTS[f.minute]]


def _registry_columns(reg):
    """Return (column, SQL type) for the part of `minute` that the registry defines."""
    out = [(column, "TEXT" if reg.fields[name].unit == "word" else "INTEGER")
           for column, name, _ in minute_columns(reg)]
    for group in registry.DEVICE_GROUPS:
        out += [(group + "_device_state", "TEXT"), (group + "_coverage", "INTEGER")]
    names = [c for c, _ in out] + [c for c, _ in _TABLES["minute"][0]]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        raise ValueError("minute column used twice: " + ", ".join(twice))
    return out


def _define(column, kind):
    return '"%s" %s' % (column, kind)


def _create(conn, reg):
    extra = _registry_columns(reg)
    for table, (columns, primary, index) in _TABLES.items():
        if table == "minute":
            columns = columns[:-2] + tuple(extra) + columns[-2:]
        parts = [_define(*c) for c in columns]
        if primary:
            parts.append("PRIMARY KEY (%s)" % ", ".join(primary))
        conn.execute('CREATE TABLE IF NOT EXISTS "%s" (%s)' % (table, ", ".join(parts)))
        if index:
            conn.execute('CREATE INDEX IF NOT EXISTS "%s_%s" ON "%s" (%s)' % (
                table, index[-1], table, ", ".join(index)))
    present = {row["name"] for row in conn.execute("PRAGMA table_info(minute)")}
    for column, kind in extra:
        if column not in present:
            conn.execute("ALTER TABLE minute ADD COLUMN " + _define(column, kind))
    conn.execute("INSERT OR IGNORE INTO meta (name, value) VALUES ('schema', ?)", (str(SCHEMA),))


def _check_schema(conn):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
                    ).fetchone() is None:
        return
    row = conn.execute("SELECT value FROM meta WHERE name = 'schema'").fetchone()
    if row is not None and int(row["value"]) > SCHEMA:
        raise ValueError("database schema %s is newer than this program (%d)"
                         % (row["value"], SCHEMA))


def open(path, reg=None):
    """Open the database and bring its tables up to date.

    Raise ValueError, and change nothing, if a newer program made the database.
    """
    reg = registry.load() if reg is None else reg
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        with _LOCK:
            _check_schema(conn)
            if str(path) != ":memory:":
                conn.execute("PRAGMA journal_mode = WAL")
            with write(conn):
                _create(conn, reg)
    except BaseException:
        conn.close()
        raise
    return conn


@contextlib.contextmanager
def write(conn):
    """Run the block as one write transaction, under one lock for the whole process.

    A nested use on the same connection joins the outer transaction: only the
    outermost block commits, or rolls back when an exception leaves it.
    """
    with _LOCK:
        if conn.in_transaction:
            yield conn
            return
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def device(conn, label):
    """Return the device row of the label. Create it if needed."""
    query = "SELECT * FROM device WHERE label = ?"
    row = conn.execute(query, (label,)).fetchone()
    if row is None:
        with write(conn):
            conn.execute("INSERT OR IGNORE INTO device (label) VALUES (?)", (label,))
            row = conn.execute(query, (label,)).fetchone()
    return row


def ack_alarm(conn, alarm_id, by, via, now_s):
    """Acknowledge an alarm once. Return False if it is not found or already acknowledged."""
    with write(conn):
        return conn.execute(
            "UPDATE alarm SET ack_s = ?, ack_by = ?, ack_via = ? WHERE id = ? AND ack_s IS NULL",
            (now_s, by, via, alarm_id)).rowcount == 1


def reject(conn, now_s, topic, reason, size):
    """Record a rejected message. Keep only the newest REJECT_ROWS rows."""
    with write(conn):
        conn.execute("INSERT INTO reject (received_s, topic, reason, size) VALUES (?, ?, ?, ?)",
                     (now_s, topic, reason, size))
        conn.execute("DELETE FROM reject WHERE id <= "
                     "(SELECT id FROM reject ORDER BY id DESC LIMIT 1 OFFSET ?)", (REJECT_ROWS,))
