"""Event reports, and energy from the lifetime totals of the device.

Energy is the difference of two totals, never a sum of minute records, so an
outage loses nothing. It is marked `estimated` when a total at either end had
to be taken from far away or from one side only.
"""
import datetime

from cloud import db

TOTALS = ("solar_wh", "orion_wh", "load_wh")
TOTALS_GAP_S = 900
SOC_NEAR_S = 600
NAME_MAX = 80
DAYS_MAX = 366
DAY_S = 86400

_REPORT_COLUMNS = "id, name, start_s, stop_s, started_by, stopped_by"
_EPOCH = datetime.date(1970, 1, 1)


class Conflict(ValueError):
    """The report is not in the state that the action needs."""


def _is_reset(count, value, next_count, next_value):
    return next_count != count or next_value < value


def _point(conn, label, name, t):
    """Return (value, reset_count, estimated) of one total at time t."""
    if name not in TOTALS:
        raise ValueError("unknown total")
    query = ('SELECT time_s, reset_count, "{0}" AS value FROM totals '
             'WHERE label = ? AND "{0}" IS NOT NULL AND time_s ').format(name)
    before = conn.execute(query + "<= ? ORDER BY time_s DESC LIMIT 1", (label, t)).fetchone()
    if before is not None and before["time_s"] == t:
        return before["value"], before["reset_count"], False
    after = conn.execute(query + "> ? ORDER BY time_s LIMIT 1", (label, t)).fetchone()
    if before is None or after is None:
        row = before or after
        return (None, None, True) if row is None else (row["value"], row["reset_count"], True)
    first, last = before["value"], after["value"]
    if _is_reset(before["reset_count"], first, after["reset_count"], last):
        first = 0  # all of the later value was counted in this gap
    gap = after["time_s"] - before["time_s"]
    value = first + (last - first) * (t - before["time_s"]) // gap
    return value, after["reset_count"], gap > TOTALS_GAP_S


def total_at(conn, label, name, t):
    """Return (value or None, estimated) of one lifetime total at time t."""
    value, _, estimated = _point(conn, label, name, t)
    return value, estimated


def energy(conn, label, t0, t1):
    """Return the Wh of each total from t0 to t1 (None without data), and `estimated`."""
    rows = conn.execute(
        "SELECT reset_count, solar_wh, orion_wh, load_wh FROM totals "
        "WHERE label = ? AND time_s > ? AND time_s < ? ORDER BY time_s",
        (label, t0, t1)).fetchall()
    out = {"estimated": False}
    for name in TOTALS:
        value, count, estimated_0 = _point(conn, label, name, t0)
        end, end_count, estimated_1 = _point(conn, label, name, t1)
        out["estimated"] = out["estimated"] or estimated_0 or estimated_1
        if value is None or end is None:
            out[name] = None
            continue
        total = 0
        points = [(row["reset_count"], row[name]) for row in rows if row[name] is not None]
        for next_count, next_value in points + [(end_count, end)]:
            total += (next_value if _is_reset(count, value, next_count, next_value)
                      else next_value - value)
            count, value = next_count, next_value
        out[name] = total
    return out


def start(conn, label, name, by, now_s):
    """Open a report and return its id. Raise Conflict if one is open."""
    name = name.strip() if isinstance(name, str) else ""
    if not name or len(name) > NAME_MAX or not name.isprintable():
        raise ValueError("a report name is 1 to %d printable characters" % NAME_MAX)
    with db.write(conn):
        if conn.execute("SELECT 1 FROM report WHERE label = ? AND stop_s IS NULL",
                        (label,)).fetchone():
            raise Conflict("a report is open")
        return conn.execute(
            "INSERT INTO report (label, name, start_s, started_by) VALUES (?, ?, ?, ?)",
            (label, name, now_s, by)).lastrowid


def _get(conn, report_id):
    row = conn.execute("SELECT label, " + _REPORT_COLUMNS + " FROM report WHERE id = ?",
                       (report_id,)).fetchone()
    if row is None:
        raise LookupError("no such report")
    return row


def stop(conn, report_id, by, now_s):
    """Close a report. Raise LookupError if unknown, Conflict if already closed."""
    with db.write(conn):
        row = _get(conn, report_id)
        if row["stop_s"] is not None:
            raise Conflict("the report is closed")
        conn.execute("UPDATE report SET stop_s = ?, stopped_by = ? WHERE id = ?",
                     (max(now_s, row["start_s"]), by, report_id))


def listing(conn, label):
    """Return all reports of the label, newest first."""
    return [dict(row) for row in conn.execute(
        "SELECT " + _REPORT_COLUMNS + " FROM report WHERE label = ? ORDER BY id DESC", (label,))]


def _soc_near(conn, label, t):
    row = conn.execute(
        "SELECT soc_pct FROM minute WHERE label = ? AND time_s BETWEEN ? AND ? "
        "AND soc_pct IS NOT NULL ORDER BY abs(time_s - ?), time_s LIMIT 1",
        (label, t - SOC_NEAR_S, t + SOC_NEAR_S, t)).fetchone()
    return None if row is None else row["soc_pct"]


def summary(conn, report_id, now_s):
    """Return the report row and its summary. Raise LookupError if unknown."""
    row = _get(conn, report_id)
    label, begin = row["label"], row["start_s"]
    is_open = row["stop_s"] is None
    end = max(now_s, begin) if is_open else row["stop_s"]
    duration = end - begin
    out = {name: row[name] for name in row.keys() if name != "label"}
    out.update(energy(conn, label, begin, end), open=is_open, duration_s=duration)
    # The time of a minute record is the end of its window.
    load = conn.execute(
        "SELECT sum(window_s) AS present_s, max(load_a_max) AS peak, "
        "sum(CASE WHEN load_a_avg IS NOT NULL THEN window_s END) AS weight, "
        "sum(load_a_avg * window_s) AS weighted "
        "FROM minute WHERE label = ? AND time_s > ? AND time_s <= ?",
        (label, begin, end)).fetchone()
    out.update(
        load_a_avg=load["weighted"] // load["weight"] if load["weight"] else None,
        load_a_peak=load["peak"],
        load_w_avg=(out["load_wh"] * 3600 // duration
                    if duration and out["load_wh"] is not None else None),
        soc_start=_soc_near(conn, label, begin),
        soc_end=_soc_near(conn, label, end),
        minutes_present=(load["present_s"] or 0) // 60,
        minutes_expected=duration // 60)
    return out


def daily(conn, label, now_s, days, tz_min):
    """Return the energy of each local day, oldest first. The last is today, so far.

    Local time is UTC plus tz_min minutes, for example -300 for UTC-5.
    """
    offset = tz_min * 60
    today = (now_s + offset) // DAY_S
    out = []
    for day in range(today - min(days, DAYS_MAX) + 1, today + 1):
        begin = day * DAY_S - offset
        out.append(dict(energy(conn, label, begin, min(begin + DAY_S, now_s)),
                        day=(_EPOCH + datetime.timedelta(days=day)).isoformat(),
                        start_s=begin))
    return out
