"""Send requests to the trailer and record its answers.

The rules R1 to R6 are in docs/plans/cloud-m2/PLAN.md, section 6. Only the messages
in_live, in_thresholds, and in_mode can be sent; none of them switches power.

`request.kind` is the message name and `request.body` is the published text.
`answered_s` stays NULL for not_sent and no_answer, because the trailer said nothing.
"""
import json

from cloud import db
from telemetry import messages, registry

EXPIRE_S = {"in_mode": 300, "in_thresholds": 300, "in_live": 60}
LIVE_EVERY_S = 60
ANSWER_WAIT_S = 60  # after a request has expired
LOCAL_ONLY_MODE = "bypass"

NOT_SENT, NO_ANSWER = "not_sent", "no_answer"

# The first answer of the trailer is final. The two words above are only guesses: the
# broker client can deliver a "failed" message later, and an answer can be delayed.
_UNANSWERED = "(result IS NULL OR result IN ('%s', '%s'))" % (NOT_SENT, NO_ANSWER)


class Refused(ValueError):
    """The request failed its check. Nothing was published."""

    def __init__(self, word, problems=()):
        super().__init__(word)
        self.word = word
        self.problems = list(problems)


class Outbound:
    def __init__(self, conn, label, publish, reg=None):
        """`publish(topic, text)` returns False if the message could not be sent."""
        self._conn = conn
        self._label = label
        self._publish = publish
        self._reg = registry.load() if reg is None else reg

    def send_mode(self, mode, by, now_s):
        if mode not in self._reg.modes or mode == LOCAL_ONLY_MODE:
            raise Refused("not_allowed")
        return self._send("in_mode", {"mode": mode}, by, now_s)

    def send_thresholds(self, thresholds_text, by, now_s):
        """Send thresholds given as JSON text in engineering units."""
        return self._send("in_thresholds", _read_thresholds(thresholds_text), by, now_s)

    def send_live(self, by, now_s):
        """Ask for live messages, or return the last request if it is recent."""
        return self._send("in_live", {}, by, now_s, every_s=LIVE_EVERY_S)

    def _send(self, kind, extra, by, now_s, every_s=0):
        with db.write(self._conn):
            if every_s:
                recent = self._conn.execute(
                    "SELECT MAX(request) AS last FROM request WHERE label = ? AND kind = ? "
                    "AND sent_s > ? AND sent_s <= ?",
                    (self._label, kind, now_s - every_s, now_s)).fetchone()["last"]
                if recent is not None:
                    return recent
            last = self._conn.execute("SELECT MAX(request) AS last FROM request"
                                      ).fetchone()["last"]
            number = now_s if last is None else max(last + 1, now_s)
            expires_s = now_s + EXPIRE_S[kind]
            record = dict({"v": self._reg.version, "message": kind, "request": number,
                           "time": now_s, "expires": expires_s}, **extra)
            problems = messages.check(kind, record)
            if problems:
                raise Refused("bad_" + kind[3:], problems)
            text = messages.build(kind, record)
            self._conn.execute(
                'INSERT INTO request (request, label, kind, body, "by", sent_s, expires_s) '
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (number, self._label, kind, text, by, now_s, expires_s))
        # Outside the transaction: the row must be there before the answer arrives, and
        # the client's own locks must not be taken while the database is locked.
        sent = False
        try:
            sent = self._publish(messages.topic(self._label, kind), text)
        finally:
            if not sent:
                with db.write(self._conn):
                    self._conn.execute("UPDATE request SET result = ? WHERE request = ? "
                                       "AND result IS NULL", (NOT_SENT, number))
        return number

    def observe(self, fact, now_s):
        """Record the answer in a message from the trailer, if it holds one."""
        record = fact.record
        if fact.kind == "live":
            if not fact.retained:
                self._answer_live(now_s)
        elif fact.kind == "config":
            self._answer(record["request"], record["result"], now_s)
        elif fact.kind in ("event", "backfill_event"):
            if record["event_name"] == "mode_changed":
                self._answer(record.get("request"), "applied", now_s)
            elif record["event_name"] == "request_rejected":
                self._answer(record["request"], record["result"], now_s)

    def _answer(self, number, result, now_s):
        if number is None or result is None:
            return
        with db.write(self._conn):
            self._conn.execute(
                "UPDATE request SET result = ?, answered_s = ? WHERE request = ? AND label = ? "
                "AND " + _UNANSWERED, (result, now_s, number, self._label))

    def _answer_live(self, now_s):
        # A live message holds no request number, so only the time can match it.
        with db.write(self._conn):
            self._conn.execute(
                "UPDATE request SET result = 'applied', answered_s = ? WHERE label = ? "
                "AND kind = 'in_live' AND sent_s <= ? AND expires_s > ? AND " + _UNANSWERED,
                (now_s, self._label, now_s, now_s - ANSWER_WAIT_S))

    def tick(self, now_s):
        """Close the requests that the trailer did not answer in time."""
        with db.write(self._conn):
            self._conn.execute(
                "UPDATE request SET result = ? WHERE label = ? AND result IS NULL "
                "AND expires_s <= ?", (NO_ANSWER, self._label, now_s - ANSWER_WAIT_S))


def _read_thresholds(text):
    """Return the names that a thresholds object adds to the record. Raise Refused."""
    try:
        # On its own first, so that the text cannot add names beside `thresholds`.
        json.loads(text)
        # As part of a message, because parse() knows the decimals of each alarm.
        record = messages.parse("in_thresholds", '{"thresholds":%s}' % text)
    except (ValueError, RecursionError):
        raise Refused("bad_thresholds", ["thresholds: not readable"]) from None
    unknown = record.get(messages.UNKNOWN)
    if unknown:
        raise Refused("bad_thresholds", ["%s: unknown name" % name for name in unknown])
    return {"thresholds": record["thresholds"]}
