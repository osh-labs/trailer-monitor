"""Send the alerts of the alarm table through Pushover (https://pushover.net/api).

The rules P1 to P12 are in docs/plans/cloud-m2/PLAN.md, section 6. All state that must
survive a restart is in the database: the `push_` columns and `receipt` of `alarm`, and
the times of the last sends in `meta`. Only the wait after a failed call is in memory,
so a restart tries again at once.

`failed` and `not_configured` last until the next start with settings: the first tick
queues such alarms again while they are open and not acknowledged. An answer 429 (the
monthly quota) is not a failure for them; the message is tried again every hour.

Call tick() from one thread. It makes network calls, and never inside db.write().
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from cloud import db
from telemetry import registry

API = "https://api.pushover.net/1/"
TIMEOUT_S = 10
RETRY_S = 60  # how often the phone repeats an emergency message
EXPIRE_S = 3000
ESCALATE_S = 1800
POLL_S = 30
WAITS_S = (10, 30, 60, 300)  # after a failed call; the last one repeats
QUOTA_WAIT_S = 3600  # after an answer 429
WINDOW_S = 3600
WINDOW_SENDS = 30
NOTE_LIMIT = 200
CLEAR_SENT = "cleared message sent"  # in push_note: the instance is finished
SENDS = "push_sends"  # in meta: the times of the last sends, as JSON
SECONDS_ALARMS = tuple(g + "_lost" for g in registry.DEVICE_GROUPS) + (
    "shore_lost", "trailer_offline")

_WORK = """SELECT id FROM alarm WHERE label = ? AND history = 0
    AND level IN ('warning', 'critical')
    AND push_state IN ('pending', 'sent', 'repeat', 'acked', 'cancelled')
    AND (cleared_s IS NULL OR push_note IS NOT ?)
    ORDER BY cleared_s IS NOT NULL, level != 'critical', id"""

# Go back to the step that failed, so that an accepted message is not repeated: a receipt
# shows an accepted emergency message, and push_count without one an accepted warning.
_REQUEUE = """UPDATE alarm SET push_note = NULL, push_state = CASE
        WHEN receipt IS NOT NULL THEN 'repeat'
        WHEN push_count > 0 THEN 'sent'
        ELSE 'pending' END
    WHERE label = ? AND history = 0 AND level IN ('warning', 'critical')
    AND push_state IN ('failed', 'not_configured')
    AND cleared_s IS NULL AND ack_s IS NULL"""


class Notifier:
    def __init__(self, conn, label, app, user, transport=None, reg=None):
        """`app` and `user` are the Pushover identifiers; None or empty if not set."""
        self._conn = conn
        self._label = label
        self._app = app
        self._user = user
        self._transport = _http if transport is None else transport
        self._reg = registry.load() if reg is None else reg
        self._failed = {}  # alarm id: (action, failures, time of the next try)
        self._started = False

    @property
    def configured(self):
        return bool(self._app and self._user)

    def tick(self, now_s):
        """Do what is due for every alarm. Open and critical alarms go first."""
        if not self.configured:  # P9
            with db.write(self._conn):
                self._conn.execute(
                    "UPDATE alarm SET push_state = 'not_configured' WHERE label = ? "
                    "AND history = 0 AND level IN ('warning', 'critical') "
                    "AND push_state = 'pending'", (self._label,))
            return
        if not self._started:
            with db.write(self._conn):
                self._conn.execute(_REQUEUE, (self._label,))
            self._started = True
        ids = [row["id"] for row in self._conn.execute(_WORK, (self._label, CLEAR_SENT))]
        self._failed = {i: f for i, f in self._failed.items() if i in ids}
        for alarm_id in ids:
            # Read each row again: it may have changed during the calls before it.
            self._step(self._row(alarm_id), now_s)

    def _row(self, alarm_id):
        return self._conn.execute("SELECT * FROM alarm WHERE id = ?", (alarm_id,)).fetchone()

    def _step(self, row, now_s):
        state, closed = row["push_state"], row["cleared_s"] is not None
        if state == "repeat" and (closed or row["ack_s"] is not None):  # P5, P6
            if not self._cancel(row, now_s):
                return
            row = self._row(row["id"])
            state, closed = row["push_state"], row["cleared_s"] is not None
        if state == "pending":
            if closed:  # P7
                self._send(row, now_s, "sent", 0, CLEAR_SENT)
            elif row["ack_s"] is not None and row["push_note"] is not None:
                self._set(row, push_state="failed")  # it waited for the quota: stop
            elif row["level"] == "critical":  # P1
                self._emergency(row, now_s)
            else:  # P2
                self._send(row, now_s, "sent", 0)
        elif closed:  # P8
            self._send(row, now_s, state, -1, CLEAR_SENT)
        elif state == "sent":  # P3
            if row["ack_s"] is None and now_s - row["push_sent_s"] >= ESCALATE_S:
                self._emergency(row, now_s)
        elif state == "repeat":  # P4
            self._poll(row, now_s)

    # Actions

    def _emergency(self, row, now_s):
        self._send(row, now_s, "repeat", 2)

    def _send(self, row, now_s, state, priority, note=None):
        """Send one message. On success, store the new state and note."""
        action = "send %d" % priority
        sends = self._sends(now_s)
        if not self._due(row, action, now_s) or len(sends) >= WINDOW_SENDS:  # P11
            return
        title, body = text(row, self._reg)
        form = {"token": self._app, "user": self._user, "title": title, "message": body,
                "priority": priority}
        if priority == 2:
            form.update(retry=RETRY_S, expire=EXPIRE_S)
        outcome, answer = self._call(row, action, "POST", "messages.json", form, now_s)
        if outcome == "refused":
            if answer["http"] == 429 and row["cleared_s"] is None and row["ack_s"] is None:
                self._failed[row["id"]] = (action, 0, now_s + QUOTA_WAIT_S)
                self._set(row, push_note=_errors(answer))
            else:
                self._set(row, push_state="failed", push_note=_errors(answer))
        elif outcome == "ok":
            values = {"push_state": state, "push_note": note, "push_sent_s": now_s,
                      "push_count": (row["push_count"] or 0) + 1}
            if priority == 2:
                values.update(receipt=answer.get("receipt"), receipt_checked_s=now_s)
            with db.write(self._conn):
                self._set(row, **values)
                self._conn.execute("INSERT OR REPLACE INTO meta (name, value) VALUES (?, ?)",
                                   (SENDS, json.dumps(sends + [now_s])))

    def _poll(self, row, now_s):
        """Read the receipt of an open alarm that nobody has acknowledged."""
        # Without an answer about the receipt, the phone has stopped after this time.
        over = now_s - row["push_sent_s"] >= EXPIRE_S
        if not row["receipt"]:
            if over:
                self._emergency(row, now_s)
            return
        if self._failed.get(row["id"], ("",))[0] == "send 2":
            self._emergency(row, now_s)  # it has expired, and the new message failed
            return
        if now_s - row["receipt_checked_s"] < POLL_S or not self._due(row, "read", now_s):
            return
        self._set(row, receipt_checked_s=now_s)
        outcome, answer = self._call(row, "read", "GET", _receipt(row, ".json"),
                                     {"token": self._app}, now_s)
        if outcome == "ok" and answer.get("acknowledged") == 1:
            with db.write(self._conn):
                # The answer names the user and the phone. Neither is stored.
                db.ack_alarm(self._conn, row["id"], "pushover", "pushover", now_s)
                self._set(row, push_state="acked")
        elif (outcome == "ok" and answer.get("expired") == 1) or (outcome != "ok" and over):
            row = self._row(row["id"])  # it may have closed during the call
            if row["cleared_s"] is None and row["ack_s"] is None:
                self._emergency(row, now_s)

    def _cancel(self, row, now_s):
        """Stop the repeats on the phone. Return False if it must be tried again."""
        values = {"push_state": "acked" if row["cleared_s"] is None else "cancelled"}
        if row["receipt"]:
            if not self._due(row, "cancel", now_s):
                return False
            outcome, answer = self._call(row, "cancel", "POST", _receipt(row, "/cancel.json"),
                                         {"token": self._app}, now_s)
            if outcome == "again":
                return False
            if outcome == "refused":
                # Nothing is left to cancel. The cleared message must still go out,
                # so the state is not "failed".
                values["push_note"] = _errors(answer)
        self._set(row, **values)
        return True

    # Calls and their waits (P10)

    def _due(self, row, action, now_s):
        failed = self._failed.get(row["id"])
        return failed is None or failed[0] != action or now_s >= failed[2]

    def _call(self, row, action, method, path, form, now_s):
        """Return ("ok", "refused", or "again") and the answer."""
        status, answer = self._transport(method, API + path, form)
        if not isinstance(answer, dict):
            answer = {}
        if 200 <= status < 300 and answer.get("status") == 1:
            outcome = "ok"
        elif 400 <= status < 500 or (200 <= status < 300 and "status" in answer):
            outcome = "refused"
            answer = dict(answer, http=status)
        else:
            failed = self._failed.get(row["id"])
            count = failed[1] if failed is not None and failed[0] == action else 0
            wait_s = WAITS_S[min(count, len(WAITS_S) - 1)]
            self._failed[row["id"]] = (action, count + 1, now_s + wait_s)
            return "again", answer
        self._failed.pop(row["id"], None)
        return outcome, answer

    # Rows

    def _set(self, row, **values):
        # The names are the keyword arguments in this file.
        with db.write(self._conn):
            self._conn.execute(
                "UPDATE alarm SET %s WHERE id = ?" % ", ".join(n + " = ?" for n in values),
                tuple(values.values()) + (row["id"],))

    def _sends(self, now_s):
        """Return the times of the accepted messages of the last hour."""
        row = self._conn.execute("SELECT value FROM meta WHERE name = ?", (SENDS,)).fetchone()
        times = [] if row is None else json.loads(row["value"])
        return [t for t in times if now_s - WINDOW_S < t <= now_s]


def text(row, reg):
    """Return the title and the body of the message about an alarm (P12)."""
    title = "Trailer: %s (%s)" % (row["name"].replace("_", " "), row["level"])
    if row["cleared_s"] is None:
        lines = ["Raised %s" % _utc(row["raised_s"])]
    elif row["push_state"] == "pending":
        lines = ["Raised %s and cleared %s" % (_utc(row["raised_s"]), _utc(row["cleared_s"]))]
    else:
        lines = ["Cleared %s" % _utc(row["cleared_s"]), "Raised %s" % _utc(row["raised_s"])]
    if row["fault_code"] is not None:
        lines.append("Fault code: %d" % row["fault_code"])
    else:
        for word in ("value", "threshold"):
            if row[word] is not None:
                lines.append("%s: %s" % (word.capitalize(), _number(row["name"], row[word], reg)))
    return title, "\n".join(lines)


def _number(name, value, reg):
    """Write a scaled integer with its decimals and unit, without floating point."""
    if name in SECONDS_ALARMS:
        return "%d s" % value
    alarm = reg.alarms.get(name)
    field = reg.fields.get(alarm.source) if alarm is not None else None
    if field is None:
        return str(value)
    digits = str(abs(value)).rjust((field.decimals or 0) + 1, "0")
    if field.decimals:
        digits = digits[:-field.decimals] + "." + digits[-field.decimals:]
    unit = "" if field.unit in registry.UNITLESS else " " + field.unit
    return ("-" if value < 0 else "") + digits + unit


def _utc(time_s):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(time_s))


def _receipt(row, end):
    return "receipts/" + urllib.parse.quote(row["receipt"], safe="") + end


def _errors(answer):
    errors = answer.get("errors")
    if isinstance(errors, list) and errors:
        return ", ".join(map(str, errors))[:NOTE_LIMIT]
    return "HTTP %d" % answer["http"]


def _http(method, url, form):
    """Call the API. Return the HTTP status, 0 for a network error, and the JSON answer.

    Never raise: an exception could carry the address, which holds an identifier.
    """
    data = urllib.parse.urlencode(form)
    try:
        if method == "GET":
            request = urllib.request.Request(url + "?" + data, method=method)
        else:
            request = urllib.request.Request(url, data=data.encode("ascii"), method=method)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as e:
            with e:
                status, raw = e.code, e.read()
    except Exception:
        return 0, {}
    try:
        answer = json.loads(raw.decode("utf-8"))
    except ValueError:
        answer = {}
    return status, answer if isinstance(answer, dict) else {}
