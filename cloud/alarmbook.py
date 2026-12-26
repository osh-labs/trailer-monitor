"""Keep the alarm instances, and decide which of them notify.

The rules A1 to A10 are in docs/plans/cloud-m2/PLAN.md, section 6. An instance is one
row of `alarm`; it is open while cleared_s is NULL. This module sets push_state only
when it opens an instance. Everything after that belongs to the sender of the alerts.

Give observe() every Fact of Ingest.handle, in order and with the same now_s.
Make the Book before the first of them.
"""
from cloud import db
from telemetry import registry

OFFLINE = "trailer_offline"
OFFLINE_S = 900
OFFLINE_STORAGE_S = 1200
HOLD_S = 900  # after a restart, time for the trailer to find its alarms again
SAME_RAISE_S = 120  # two raise times this close are one raise
NOTIFY = ("warning", "critical")


class Book:
    def __init__(self, conn, label, started_s, reg=None):
        """`started_s` is when the service started."""
        reg = registry.load() if reg is None else reg
        if OFFLINE in reg.alarms:
            raise ValueError("the trailer has an alarm named " + OFFLINE)
        self._conn = conn
        self._label = label
        self._started_s = started_s
        self._boot = self._stored_boot()

    def observe(self, fact, now_s):
        """Apply one fact of ingest."""
        with db.write(self._conn):
            if not fact.retained:
                # A duplicate also shows that the trailer is online.
                offline = self._open(OFFLINE)
                if offline is not None:
                    self._close(offline, now_s, "cloud")
            if not fact.new:
                return
            if fact.kind == "status":
                self._status(fact, now_s)
            elif fact.kind in ("event", "backfill_event"):
                self._event(fact, now_s)

    def tick(self, now_s):
        """Open the offline alarm if nothing has arrived for too long (A9)."""
        with db.write(self._conn):
            device = db.device(self._conn, self._label)
            limit = OFFLINE_STORAGE_S if device["mode"] == "storage" else OFFLINE_S
            silent_s = now_s - max(device["last_seen_s"] or 0, self._started_s)
            if silent_s >= limit and self._open(OFFLINE) is None:
                self._insert(name=OFFLINE, origin="cloud", level="warning", raised_s=now_s,
                             value=silent_s, threshold=limit, opened_by="cloud",
                             push_state="pending")

    # Facts

    def _event(self, fact, now_s):
        record = fact.record
        name = record["event_name"]
        current = fact.live and not fact.late
        if name == "boot":
            if fact.live:
                self._hold(now_s)
        elif name == "alarm_raised":
            if current:
                self._raised(record, now_s)
            else:
                self._raised_before(record)
        elif name == "alarm_cleared":
            instance = self._open(record["alarm"]) if fact.live else None
            # A queued clear may be older than the open instance, which a status opened.
            # Then it is history. Without a certain time this cannot be known.
            if instance is not None and (record["time"] is None or record["time_uncertain"]
                                         or instance["raised_s"] <= record["time"]):
                self._close(instance, _time(record, now_s), "event")
            else:
                self._cleared_before(record, correct=not current)

    def _raised(self, record, now_s):  # A1
        if self._open(record["alarm"]) is None:
            self._insert(name=record["alarm"], origin="device", level=record["level"],
                         raised_s=_time(record, now_s), value=record["value"],
                         threshold=record.get("threshold"), fault_code=record.get("fault_code"),
                         opened_by="event", push_state=_push_state(record["level"]))

    def _raised_before(self, record):  # A3
        time_s = self._stored_time(record)
        instance = self._open(record["alarm"])
        if (time_s is not None and instance is not None and instance["opened_by"] == "status"
                and instance["raised_s"] > time_s):
            self._conn.execute(
                "UPDATE alarm SET raised_s = ?, value = ?, threshold = ?, fault_code = ? "
                "WHERE id = ?", (time_s, record["value"], record.get("threshold"),
                                 record.get("fault_code"), instance["id"]))

    def _cleared_before(self, record, correct):  # A4, and A2 if nothing was closed
        """Add a clear to the history. `correct` allows a change of a clear by status."""
        name, time_s = record["alarm"], self._stored_time(record)
        if time_s is None:
            return  # the clock was never set in that boot: no place in the history
        raised_s = time_s - record["active_s"]
        where = "FROM alarm WHERE label = ? AND name = ? AND cleared_s IS NOT NULL "
        closed = self._conn.execute(
            "SELECT id " + where + "AND cleared_by = 'status' AND raised_s <= ? "
            "AND cleared_s >= ? ORDER BY raised_s DESC, id DESC LIMIT 1",
            (self._label, name, time_s, time_s)).fetchone()
        if closed is not None:
            if correct:
                self._conn.execute("UPDATE alarm SET cleared_s = ?, cleared_by = 'backfill' "
                                   "WHERE id = ?", (time_s, closed["id"]))
        elif self._conn.execute(
                "SELECT 1 " + where + "AND raised_s BETWEEN ? AND ? LIMIT 1",
                (self._label, name, raised_s - SAME_RAISE_S, raised_s + SAME_RAISE_S)
                ).fetchone() is None:
            self._insert(name=name, origin="device", level=record["level"], raised_s=raised_s,
                         opened_by="backfill", cleared_s=time_s, cleared_by="backfill",
                         history=1, push_state="none")

    def _status(self, fact, now_s):
        # Ingest has already stored this status, so compare with the boot seen before it.
        # A retained or late status counts too: the next one no longer shows the change.
        # The first status ever is not a restart.
        before, self._boot = self._boot, self._stored_boot()
        if before[0] is not None and self._boot != before:
            self._hold(now_s)
        if fact.late or fact.retained:  # A7
            return
        time_s = _time(fact.record, now_s)
        active = fact.record["alarms"]
        for name, alarm in active.items():
            if self._open(name) is None:
                self._insert(name=name, origin="device", level=alarm["level"],
                             raised_s=time_s - alarm["active_s"], opened_by="status",
                             push_state=_push_state(alarm["level"]))
        for instance in self._conn.execute(
                "SELECT * FROM alarm WHERE label = ? AND origin = 'device' "
                "AND cleared_s IS NULL", (self._label,)).fetchall():
            if instance["name"] not in active and now_s >= (instance["hold_until_s"] or 0):
                self._close(instance, time_s, "status")

    # Rows

    def _open(self, name):
        """Return the open instance of an alarm, or None."""
        return self._conn.execute(
            "SELECT * FROM alarm WHERE label = ? AND name = ? AND cleared_s IS NULL",
            (self._label, name)).fetchone()

    def _insert(self, **values):
        # The names are the keyword arguments in this file.
        values["label"] = self._label
        self._conn.execute("INSERT INTO alarm (%s) VALUES (%s)" % (
            ", ".join(values), ", ".join("?" * len(values))), tuple(values.values()))

    def _close(self, instance, time_s, by):
        """Close an instance. It never ends before it began, whatever the clocks say."""
        self._conn.execute("UPDATE alarm SET cleared_s = ?, cleared_by = ? WHERE id = ?",
                           (max(time_s, instance["raised_s"]), by, instance["id"]))

    def _hold(self, now_s):  # A6
        self._conn.execute(
            "UPDATE alarm SET hold_until_s = ? WHERE label = ? AND origin = 'device' "
            "AND cleared_s IS NULL", (now_s + HOLD_S, self._label))

    def _stored_boot(self):
        """Return the counter_id and boot of the stored status; None before the first."""
        device = db.device(self._conn, self._label)
        return device["counter_id"], device["boot"]

    def _stored_time(self, record):
        """Return the time of an event, or the one ingest computed, or None."""
        if record["time"] is not None:
            return record["time"]
        row = self._conn.execute(
            "SELECT time_s FROM event WHERE label = ? AND counter_id = ? AND boot = ? "
            "AND seq = ?", (self._label, db.device(self._conn, self._label)["counter_id"] or 0,
                            record["boot"], record["seq"])).fetchone()
        return None if row is None else row["time_s"]


def _time(record, now_s):
    return now_s if record["time"] is None else record["time"]


def _push_state(level):
    return "pending" if level in NOTIFY else "none"
