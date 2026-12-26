"""Check each message from the trailer, remove duplicates, and store it.

The rules I1 to I12 are in docs/plans/cloud-m2/PLAN.md, section 6. Every message is
one transaction. An error of the database is not caught here: the caller logs it.

`minute`, `event`, and `config` do not carry a counter_id, so they belong to the
counter_id of the newest status. Until the first status it is 0.

device.boot and device.uptime_s are those of the stored status, and are already
updated when handle() returns. device.boot_seen_s is the arrival time of the first
status of that boot.
"""
import json
from typing import Any, Dict, NamedTuple

from cloud import db
from telemetry import messages, registry

VERSIONS = (1,)
LATE_S = 300
NO_COUNTER = 0  # counter_id of a record that arrives before any status

_BACKFILL = "backfill_"
_INBOUND = "in/"
# Far more than any field needs. Sums of a few such numbers still fit in SQLite.
_MAX_INT = 2 ** 53
_HEADER = ("v", "message", "boot", "seq", "time", "time_uncertain", "uptime_s", "event_name",
           messages.UNKNOWN)
_TOTALS = {"totals": ("reset_count", "solar_wh", "orion_wh", "load_wh"),
           "shunt": ("shunt_discharged_wh", "shunt_charged_wh")}


class Fact(NamedTuple):
    kind: str
    record: Dict[str, Any]
    live: bool  # came on a live topic, not a backfill topic
    new: bool  # False for a duplicate, or an old status or config, that changed nothing
    late: bool
    retained: bool


class _Refused(Exception):
    """The message is not accepted. The argument is the reason for `reject`."""


class Ingest:
    def __init__(self, conn, label, reg=None):
        self._conn = conn
        self._label = label
        self._reg = registry.load() if reg is None else reg
        self._columns = db.minute_columns(self._reg)
        self._kinds = {t.suffix: name for name, t in self._reg.topics.items()
                       if not t.suffix.startswith(_INBOUND)}
        self._live = None

    @property
    def live(self):
        """The newest `live` record and its arrival time, or None."""
        return self._live

    def handle(self, topic, text, retain, now_s):
        """Store one message. Return its Fact in a list; empty if ignored or rejected.

        `text` is None if the payload was not UTF-8.
        """
        prefix = "tm/%s/" % self._label
        if not topic.startswith(prefix):
            return []
        suffix = topic[len(prefix):]
        if suffix.startswith(_INBOUND):
            return []
        try:
            size = None if text is None else len(text.encode("utf-8"))
        except UnicodeEncodeError:
            text = size = None
        try:
            kind = self._kinds.get(suffix)
            if kind is None:
                raise _Refused("unknown_topic")
            record = _read(kind, text, size)
        except _Refused as e:
            db.reject(self._conn, now_s, topic, str(e), size)
            return []

        live = not kind.startswith(_BACKFILL)
        late = live and _certain(record) and now_s - record["time"] > LATE_S
        with db.write(self._conn):
            device = db.device(self._conn, self._label)
            if not retain:
                self._set_device(last_seen_s=now_s)
            if kind == "status":
                new = self._status(device, record, text, now_s)
            elif kind == "config":
                new = self._config(device, record, text, now_s)
            elif kind == "live":
                new = True
            elif kind in ("minute", "backfill_minute"):
                new = self._minute(device, record, live, now_s)
            else:
                new = self._event(device, record, live, late, now_s)
            if new and kind in ("minute", "status", "live"):
                self._set_device(mode=record["mode"])
        if kind == "live":
            self._live = (record, now_s)
        return [Fact(kind, record, live, new, late, bool(retain))]

    # Snapshots

    def _status(self, device, record, text, now_s):
        """Store a status. Return whether it is now the stored one."""
        counter_id = record["system"]["counter_id"]
        changed = device["counter_id"] != counter_id
        if device["counter_id"] is None:
            self._adopt(counter_id)
        elif changed:
            # Another counter: the boot numbers of the stored config do not compare.
            self._set_device(config_text=None, config_received_s=None)
        kept = changed or (_order(record) >= (device["boot"], device["uptime_s"])
                           and text != device["status_text"])
        if kept:
            if changed or record["boot"] != device["boot"]:
                self._set_device(boot_seen_s=now_s)
            self._set_device(counter_id=counter_id, boot=record["boot"],
                             uptime_s=record["uptime_s"], status_text=text,
                             status_time_s=record["time"], status_received_s=now_s)
        if _certain(record):
            self._refer(counter_id, record)
            row = {"label": self._label, "time_s": record["time"], "counter_id": counter_id,
                   "boot": record["boot"]}
            for group, names in _TOTALS.items():
                row.update((name, record[group].get(name)) for name in names)
            self._insert("totals", row, "REPLACE" if kept else "IGNORE")
        return kept

    def _config(self, device, record, text, now_s):
        """Store a config. Return whether it is now the stored one."""
        stored = device["config_text"]
        if stored is not None and (
                stored == text or _order(record) < _order(messages.parse("config", stored))):
            return False
        self._set_device(config_text=text, config_received_s=now_s)
        return True

    # Records

    def _minute(self, device, record, live, now_s):
        row = self._row(device, record, "live" if live else "backfill", now_s)
        stored = self._conn.execute(
            "SELECT source FROM minute WHERE label = ? AND counter_id = ? AND boot = ? "
            "AND seq = ?", (self._label, row["counter_id"], row["boot"], row["seq"])).fetchone()
        if stored is not None and not (live and stored["source"] == "backfill"):
            return False
        row.update(window_s=record["window_s"], mode=record["mode"],
                   alarms=",".join(sorted(record["alarms"])),
                   not_valid=_json(record["not_valid"]))
        for column, name, part in self._columns:
            row[column] = self._value(record, name, part)
        for group in registry.DEVICE_GROUPS:
            row[group + "_device_state"] = record[group]["state"]
            row[group + "_coverage"] = record[group].get("coverage_pct")
        self._insert("minute", row, "REPLACE")
        self._place(row, record)
        return True

    def _value(self, record, name, part):
        """Return one registry value of a minute, in the scale of the registry."""
        field = self._reg.fields[name]
        value = record[field.group].get(name)
        if isinstance(value, dict):
            value = value.get(part)
        if value is None:
            return None
        if field.unit == "bool":
            return int(value)
        if record["message"] == "backfill_minute" and name in messages.WHOLE_DEGREES:
            return value * 10 ** field.decimals
        return value

    def _event(self, device, record, live, late, now_s):
        row = self._row(device, record, "live" if live else "backfill", now_s)
        row.update(event_name=record["event_name"], late=int(late),
                   body=_json({n: v for n, v in record.items() if n not in _HEADER}))
        if not self._insert("event", row, "IGNORE"):
            return False
        self._place(row, record)
        return True

    def _row(self, device, record, source, now_s):
        """Return the columns that `minute` and `event` have in common."""
        counter_id = device["counter_id"]
        return {"label": self._label,
                "counter_id": NO_COUNTER if counter_id is None else counter_id,
                "boot": record["boot"], "seq": record["seq"], "time_s": record["time"],
                "time_uncertain": int(record["time_uncertain"]), "uptime_s": record["uptime_s"],
                "source": source, "received_s": now_s}

    # Times

    def _place(self, row, record):
        """Use the time of a new record for its boot, or compute the time it lacks."""
        if _certain(record):
            self._refer(row["counter_id"], record)
        elif record["time"] is None:
            self._place_boot(row["counter_id"], row["boot"])

    def _refer(self, counter_id, record):
        """Keep the first certain time of a boot, and place the records before it."""
        if self._insert("boot_ref", {
                "label": self._label, "counter_id": counter_id, "boot": record["boot"],
                "time_s": record["time"], "uptime_s": record["uptime_s"]}, "IGNORE"):
            self._place_boot(counter_id, record["boot"])

    def _place_boot(self, counter_id, boot):
        where = (self._label, counter_id, boot)
        ref = self._conn.execute("SELECT time_s, uptime_s FROM boot_ref WHERE label = ? "
                                 "AND counter_id = ? AND boot = ?", where).fetchone()
        if ref is None:
            return
        for table in ("minute", "event"):
            self._conn.execute(
                "UPDATE %s SET time_s = ? - (? - uptime_s), placed = 1 WHERE label = ? "
                "AND counter_id = ? AND boot = ? AND time_s IS NULL" % table,
                (ref["time_s"], ref["uptime_s"]) + where)

    def _adopt(self, counter_id):
        """Give the records that came before the first status its counter_id."""
        if counter_id == NO_COUNTER:
            return
        for table in ("boot_ref", "minute", "event"):
            self._conn.execute(
                "UPDATE OR IGNORE %s SET counter_id = ? WHERE label = ? AND counter_id = ?"
                % table, (counter_id, self._label, NO_COUNTER))
            self._conn.execute("DELETE FROM %s WHERE label = ? AND counter_id = ?" % table,
                               (self._label, NO_COUNTER))

    # SQL. Table and column names come from this file and the registry only.

    def _insert(self, table, row, conflict):
        """Insert a row. Return False if it was ignored."""
        return self._conn.execute(
            "INSERT OR %s INTO %s (%s) VALUES (%s)" % (
                conflict, table, ", ".join('"%s"' % c for c in row),
                ", ".join("?" * len(row))), tuple(row.values())).rowcount == 1

    def _set_device(self, **values):
        self._conn.execute(
            "UPDATE device SET %s WHERE label = ?" % ", ".join(c + " = ?" for c in values),
            tuple(values.values()) + (self._label,))


def _read(kind, text, size):
    """Return the record in a message. Raise _Refused if it is not acceptable."""
    if text is None:
        raise _Refused("not_text")
    if size > messages.LIMIT:
        raise _Refused("too_long")
    try:
        record = messages.parse(kind, text)
    except (ValueError, RecursionError):
        raise _Refused("not_json") from None
    if record["message"] != kind:
        raise _Refused("wrong_message")
    if isinstance(record["v"], bool) or record["v"] not in VERSIONS:
        raise _Refused("unsupported_version")
    try:
        messages.build(kind, record)  # refuses a wrong form, but not a wrong range
    except ValueError:
        raise _Refused("bad_form") from None
    if not all(_storable(v) for n, v in record.items() if n != messages.UNKNOWN):
        raise _Refused("bad_form")
    return record


def _storable(value):
    """Return whether SQLite can hold every number and string in a value."""
    if isinstance(value, dict):
        return all(_storable(v) for v in value.values())
    if isinstance(value, int):
        return abs(value) <= _MAX_INT
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:  # half of a surrogate pair, from a \u escape
            return False
    return True


def _certain(record):
    return record["time"] is not None and not record["time_uncertain"]


def _order(record):
    return record["boot"], record["uptime_s"]


def _json(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True)
