"""The read queries behind the dashboard paths of plan section 7.

Each function returns a dict that json.dumps accepts. A stored value is a scaled
integer with a `decimals` count beside it. A stored `status` or `config`, and the
newest `live` message, are given as the device sent them.

BadArgument means that an argument is not acceptable.
"""
import json
import math

from cloud import db
from telemetry import messages, registry

REG = registry.load()
LIMIT_MAX = 500
LIVE_MAX_AGE_S = 15
DAY_S = 86400
OFFLINE = "trailer_offline"
RANGES = {"24h": (60, 1440), "7d": (600, 1008), "30d": (3600, 720)}  # bucket_s, buckets

# "$" stands for a field name, which comes from the registry only.
_BUCKETS = ("FROM minute WHERE label = :label AND time_s >= :start_s AND time_s < :stop_s "
            "%sGROUP BY bucket")
_AMM_SQL = ('SELECT time_s / :bucket_s AS bucket, min("$_min") AS min, max("$_max") AS max, '
            'sum("$_avg" * window_s) AS weighted, '
            'sum(CASE WHEN "$_avg" IS NOT NULL THEN window_s END) AS weight ' + _BUCKETS % "")
# With max(), SQLite takes the other columns from the row that has the maximum.
_LAST_SQL = ('SELECT time_s / :bucket_s AS bucket, "$" AS last, max(time_s) '
             + _BUCKETS % 'AND "$" IS NOT NULL ')

_ALARM_COLUMNS = (
    "id", "name", "origin", "level", "raised_s", "value", "threshold", "fault_code", "opened_by",
    "cleared_s", "cleared_by", "history", "ack_s", "ack_by", "ack_via", "push_state",
    "push_sent_s", "push_count", "push_note")
_EVENT_COLUMNS = ("counter_id", "boot", "seq", "time_s", "placed", "time_uncertain", "uptime_s",
                  "event_name", "source", "late", "received_s")
_REQUEST_COLUMNS = ("request", "kind", "by", "sent_s", "expires_s", "result", "answered_s")


class BadArgument(ValueError):
    """An argument of a query is not acceptable."""


def now(conn, label, now_s, live=None):
    """The state of the trailer. `live` is Ingest.live: a record and its arrival time."""
    device = _device(conn, label)
    status = _message(device.get("status_text"))
    alarms_open = _open_alarms(conn, label)
    last_seen_s = device.get("last_seen_s")
    if live is not None and now_s - live[1] <= LIVE_MAX_AGE_S:
        live = _message(messages.build("live", live[0]))
    else:
        live = None
    return {
        "now_s": now_s,
        "link": {"last_seen_s": last_seen_s, "age_s": _age(now_s, last_seen_s),
                 "offline": any(a["name"] == OFFLINE for a in alarms_open)},
        "mode": device.get("mode"),
        "status": status,
        "status_age_s": _status_age(device, status, now_s),
        "live": live,
        "alarms": alarms_open,
        "requests_open": [_request(row) for row in conn.execute(
            "SELECT * FROM request WHERE label = ? AND result IS NULL "
            "ORDER BY request DESC LIMIT ?", (label, LIMIT_MAX))],
    }


def trend(conn, label, now_s, range_word, fields):
    """Buckets of the minute records. The last bucket holds `now_s`."""
    if range_word not in RANGES:
        raise BadArgument("unknown range")
    if not fields or any(n not in REG.fields or REG.fields[n].minute is None for n in fields):
        raise BadArgument("unknown field")
    bucket_s, count = RANGES[range_word]
    first = now_s // bucket_s - count + 1
    span = {"label": label, "bucket_s": bucket_s, "start_s": first * bucket_s,
            "stop_s": (first + count) * bucket_s}
    out = {}
    for name in dict.fromkeys(fields):
        field = REG.fields[name]
        lists = {part: [None] * count for part in db.PARTS[field.minute]}
        for row in conn.execute((_AMM_SQL if field.minute == "amm" else _LAST_SQL)
                                .replace("$", name), span):
            n = row["bucket"] - first
            if field.minute == "last":
                lists["last"][n] = row["last"]
                continue
            lists["min"][n], lists["max"][n] = row["min"], row["max"]
            if row["weight"]:  # rounded to the nearest unit
                lists["avg"][n] = (2 * row["weighted"] + row["weight"]) // (2 * row["weight"])
        out[name] = dict(lists, unit=field.unit, decimals=field.decimals)
    return {"bucket_s": bucket_s, "t": [(first + n) * bucket_s for n in range(count)],
            "fields": out}


def alarms(conn, label, state, limit, before=None):
    """Alarm instances, newest first. `before` is the id of the last one already read."""
    if state not in ("open", "all"):
        raise BadArgument("unknown state")
    sql, values = "SELECT * FROM alarm WHERE label = ?", [label]
    if state == "open":
        sql += " AND cleared_s IS NULL"
    if before is not None:
        # An instance from backfill has a new id and an old time, so the id alone is no order.
        sql += (" AND (coalesce(raised_s, 0), id) < "
                "(SELECT coalesce(raised_s, 0), id FROM alarm WHERE id = ? AND label = ?)")
        values += [before, label]
    sql += " ORDER BY coalesce(raised_s, 0) DESC, id DESC LIMIT ?"
    return {"alarms": [_alarm(row) for row in conn.execute(sql, values + [_limit(limit)])]}


def events(conn, label, limit, before_s=None):
    """Events, newest first. One without a time is placed by its arrival."""
    place = "coalesce(time_s, received_s)"
    sql, values = "SELECT * FROM event WHERE label = ?", [label]
    if before_s is not None:
        sql += " AND %s < ?" % place
        values.append(before_s)
    sql += " ORDER BY %s DESC, boot DESC, seq DESC LIMIT ?" % place
    return {"events": [_event(row) for row in conn.execute(sql, values + [_limit(limit)])]}


def health(conn, label, now_s):
    """Device states, the controller, and what arrived in the last 24 hours."""
    device = _device(conn, label)
    status = _message(device.get("status_text")) or {}
    minute = _newest_minute(conn, label)
    devices = {}
    for group in registry.DEVICE_GROUPS:
        devices[group] = {
            "state": minute[group + "_device_state"] if minute else None,
            "coverage_pct": minute[group + "_coverage"] if minute else None,
            # The minute table does not hold ages: this one is from the status.
            "age_s": status.get(group, {}).get("age_s"),
        }
    since_s = now_s - DAY_S
    rows = {table: conn.execute(
        "SELECT count(*) AS n FROM %s WHERE label = ? AND time_s > ?" % table,
        (label, since_s)).fetchone()["n"] for table in ("minute", "event")}
    rejects = {row["reason"]: row["n"] for row in conn.execute(
        "SELECT reason, count(*) AS n FROM reject WHERE received_s > ? "
        "GROUP BY reason ORDER BY reason", (since_s,))}
    return {
        "now_s": now_s,
        "minute_time_s": minute["time_s"] if minute else None,
        "minute_age_s": _minute_age(minute, now_s),
        "status_age_s": _status_age(device, status, now_s),
        "devices": devices,
        "plc": status.get("plc"),
        "system": status.get("system"),
        "boot": device.get("boot"),
        "boot_seen_s": device.get("boot_seen_s"),
        "uptime_s": device.get("uptime_s"),
        "last_24h": {"rows": rows, "rejects": rejects,
                     "missing_seq": _missing(conn, label, since_s)},
    }


def config(conn, label):
    """The stored `config`, and what the registry accepts for each alarm."""
    device = _device(conn, label)
    out = {}
    for alarm in REG.alarms.values():
        unit, decimals = _scale(alarm.name)
        if alarm.name == "soc_not_synced":  # days in a config, minutes in an event
            unit = "days"
        elif alarm.raise_ is None:
            unit = None
        out[alarm.name] = {"unit": unit, "decimals": decimals, "lo": alarm.lo, "hi": alarm.hi,
                           "settable": alarm.settable, "level": alarm.level}
    return {"config": _message(device.get("config_text")),
            "config_received_s": device.get("config_received_s"),
            "alarms": out, "modes": list(REG.modes)}


def requests(conn, label, limit):
    """Requests to the trailer, newest first."""
    return {"requests": [_request(row) for row in conn.execute(
        "SELECT * FROM request WHERE label = ? ORDER BY request DESC LIMIT ?",
        (label, _limit(limit)))]}


# Rows

def _device(conn, label):
    """The device row, or an empty dict before the first message."""
    row = conn.execute("SELECT * FROM device WHERE label = ?", (label,)).fetchone()
    return dict(row) if row is not None else {}


def _open_alarms(conn, label):
    return [_alarm(row) for row in conn.execute(
        "SELECT * FROM alarm WHERE label = ? AND cleared_s IS NULL "
        "ORDER BY coalesce(raised_s, 0) DESC, id DESC", (label,))]


def _alarm(row):
    unit, decimals = _scale(row["name"])
    return dict({name: row[name] for name in _ALARM_COLUMNS}, unit=unit, decimals=decimals)


def _event(row):
    """An event. `unit` and `decimals` are those of its measured numbers, if it has any."""
    body = json.loads(row["body"])
    unit = decimals = None
    if row["event_name"] in ("alarm_raised", "alarm_cleared"):
        unit, decimals = _scale(body.get("alarm"))
    elif row["event_name"] == "final_status":
        unit, decimals = REG.fields["soc_pct"].unit, REG.fields["soc_pct"].decimals
    return dict({name: row[name] for name in _EVENT_COLUMNS}, body=body, unit=unit,
                decimals=decimals)


def _request(row):
    try:
        body = json.loads(row["body"])
    except (TypeError, ValueError):
        body = None
    return dict({name: row[name] for name in _REQUEST_COLUMNS}, body=body)


def _newest_minute(conn, label):
    """The newest minute record. Two queries, so that both can use the index."""
    found = [row for row in (
        conn.execute("SELECT * FROM minute WHERE label = ? AND time_s IS NOT NULL "
                     "ORDER BY time_s DESC LIMIT 1", (label,)).fetchone(),
        conn.execute("SELECT * FROM minute WHERE label = ? AND time_s IS NULL "
                     "ORDER BY received_s DESC, boot DESC, seq DESC LIMIT 1",
                     (label,)).fetchone()) if row is not None]
    return max(found, key=_place_s, default=None)


def _missing(conn, label, since_s):
    """Count the `seq` numbers that did not arrive. Minutes and events share them.

    A boot is counted from its first record after `since_s`, or from 1 if it began
    after `since_s`, to its newest record. What is missing after that is not known.
    """
    total = 0
    for span in conn.execute(
            "SELECT counter_id, boot, min(seq) AS first, max(seq) AS last, "
            "min(time_s - uptime_s) AS began_s FROM ("
            "SELECT counter_id, boot, seq, time_s, uptime_s FROM minute "
            "WHERE label = :label AND time_s > :since_s UNION ALL "
            "SELECT counter_id, boot, seq, time_s, uptime_s FROM event "
            "WHERE label = :label AND time_s > :since_s) GROUP BY counter_id, boot",
            {"label": label, "since_s": since_s}).fetchall():
        values = dict(span, label=label)
        if span["began_s"] > since_s:
            values["first"] = 1
        # Without a time limit: a record that has no time yet did arrive.
        where = ("WHERE label = :label AND counter_id = :counter_id AND boot = :boot "
                 "AND seq BETWEEN :first AND :last")
        present = conn.execute(
            "SELECT count(*) AS n FROM (SELECT seq FROM minute %s UNION "
            "SELECT seq FROM event %s)" % (where, where), values).fetchone()["n"]
        total += values["last"] - values["first"] + 1 - present
    return total


# Values

def _scale(name):
    """(unit, decimals) of `value` and `threshold` of an alarm, as in its events."""
    if name == OFFLINE:
        return "s", 0
    alarm = REG.alarms.get(name)
    if alarm is None:
        return None, 0
    field = REG.fields.get(alarm.source)
    if field is None or field.decimals is None:  # no source, or a bool: seconds
        return "s", 0
    return field.unit, field.decimals


def _limit(limit):
    if limit < 1:
        raise BadArgument("bad limit")
    return min(limit, LIMIT_MAX)


def _age(now_s, time_s):
    return None if time_s is None else max(0, now_s - time_s)


def _place_s(row):
    return row["received_s"] if row["time_s"] is None else row["time_s"]


def _status_age(device, status, now_s):
    """The age by the time in the status: a retained one can arrive long after it.

    By its arrival if the status has no time, or the device is not sure of its clock.
    """
    time_s = device.get("status_time_s")
    if time_s is None or status["time_uncertain"]:
        time_s = device.get("status_received_s")
    return _age(now_s, time_s)


def _minute_age(minute, now_s):
    """As _status_age. A placed time was computed from a certain one."""
    if minute is None:
        return None
    if minute["time_uncertain"] and not minute["placed"]:
        return _age(now_s, minute["received_s"])
    return _age(now_s, _place_s(minute))


def _message(text):
    """A message as the device sent it, or None. Its numbers are passed on, not used."""
    return None if text is None else json.loads(text, parse_float=_finite)


def _finite(text):
    """An unknown name can hold a number such as 1e999, which JSON cannot give back."""
    value = float(text)
    return value if math.isfinite(value) else None
