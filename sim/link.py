"""The path from records to the broker: link loss, outage buffer, backfill.

The owner offers every record in the second in which it was created, calls
poll() about once per second, and publishes the frames that poll() returns.
A frame counts as delivered once poll() has returned it. The link starts down.

After each connect, nothing is sent until a `status` offered since the connect
has gone out, and then the newest `config`. The link keeps the newest config,
so the owner offers one at the start and one after each change. Without any
config, live traffic and backfill wait.

The owner sets `post_event` to Twin.post_event: the twin gives the
buffer_overflow event its record number.
"""
from collections import deque
from typing import NamedTuple

from telemetry import messages

RECORDS = ("minute", "event")  # the others are snapshots, not worth buffering
OFFERED = RECORDS + ("status", "live", "config")
INBOUND = ("in_live", "in_thresholds", "in_mode")

NEED_STATUS, NEED_CONFIG, OPEN = "need_status", "need_config", "open"


class Frame(NamedTuple):
    topic: str
    text: str
    qos: int
    retain: bool


class Link:
    """One device's connection. The buffer survives a restart of the twin."""

    def __init__(self, reg, label, buffer_records=16128, live_limit_s=30,
                 backfill_gap_s=1):
        if buffer_records < 1:
            raise ValueError("the buffer must hold at least one record")
        self._reg = reg
        self._topics = {k: messages.topic(label, k) for k in messages.KINDS}
        self._inbound = {self._topics[k]: k for k in INBOUND}
        self._buffer_records = buffer_records
        self._live_limit_s = live_limit_s
        self._backfill_gap_s = backfill_gap_s

        self.post_event = lambda event_name, **extra: None  # set by the owner

        self._up = False
        self._stage = NEED_STATUS
        self._queue = deque()  # (offered at, kind, text), to be sent live
        self._buffer = deque()  # (backfill kind, text), oldest first
        self._config = None  # text of the newest config
        self._last_backfill_s = None
        self._duplicates = 0
        self._lost = 0
        self._lost_reported = 0
        self._now_s = 0
        self._utc_offset_s = None

    def offer(self, now_s, kind, record):
        """Take a record created at `now_s`."""
        if kind not in OFFERED:
            raise ValueError("not an outbound message: %s" % (kind,))
        self._now_s = now_s
        utc_s = record["time"]
        self._utc_offset_s = None if utc_s is None else utc_s - now_s
        if kind == "config":
            self._config = messages.build(kind, record)
            if self._up and self._stage == OPEN:
                self._queue.append((now_s, kind, self._config))
        elif self._up:
            self._queue.append((now_s, kind, messages.build(kind, record)))
        elif kind in RECORDS:
            self._store(kind, record)

    def set_up(self, now_s, up):
        self._now_s = now_s
        if up == self._up:
            return
        self._up = up
        self._stage = NEED_STATUS
        if not up:
            # What was not sent yet is kept only if it is a record.
            for _, kind, text in self._queue:
                self._store_text(kind, text)
            self._queue.clear()

    def poll(self, now_s):
        """Return the frames to publish now, in order."""
        self._now_s = now_s
        if not self._up:
            return []
        self._expire(now_s)
        out = []
        if self._stage == NEED_STATUS:
            self._send_first_status(out)
        if self._stage == NEED_CONFIG and self._config is not None:
            self._send(out, "config", self._config)
            self._stage = OPEN
        if self._stage != OPEN:
            return out
        for _, kind, text in self._queue:
            self._send(out, kind, text)
        self._queue.clear()
        last_s = self._last_backfill_s
        if self._buffer and (
                last_s is None or now_s - last_s >= self._backfill_gap_s):
            self._last_backfill_s = now_s
            self._send(out, *self._buffer.popleft())
        # Reported once the link works, so that one event covers the outage.
        lost = self._lost - self._lost_reported
        if lost:
            self._lost_reported = self._lost
            self.post_event("buffer_overflow", lost=lost)
        return out

    def inject_duplicate(self, count):
        """Send each of the next `count` records twice, as QoS 1 may do."""
        self._duplicates += count

    def deliver(self, topic, text):
        """Return (kind, record) for an inbound message, or None to ignore it.

        A request that must be refused has the reason in record["result"]:
        unsupported_version, malformed (header only), or expired. The receiver
        checks the thresholds or the mode. Ignored are other topics, text that
        is not a JSON object, a request without a valid number, because it
        cannot be answered, and everything while the link is down.

        The time comes from the newest record offered. If the device does not
        know the time, the request counts as expired.
        """
        kind = self._inbound.get(topic)
        if kind is None or not self._up:
            return None
        try:
            record = messages.parse(kind, text)
        except ValueError:
            return None
        wrong = {p.split(":")[0] for p in messages.check(kind, record)}
        if "request" in wrong:
            return None
        offset = self._utc_offset_s
        if "v" in wrong:
            record["result"] = "unsupported_version"
        elif wrong & {"message", "time", "expires"}:
            record["result"] = "malformed"
        elif offset is None or self._now_s + offset >= record["expires"]:
            record["result"] = "expired"
        return kind, record

    def stats(self):
        """Records waiting in the buffer, and records lost since the start."""
        return {"waiting": len(self._buffer), "lost": self._lost}

    def _send(self, out, kind, text):
        topic = self._reg.topics[kind]
        frame = Frame(self._topics[kind], text, topic.qos, topic.retained)
        out.append(frame)
        if self._duplicates and kind not in ("status", "live", "config"):
            self._duplicates -= 1
            out.append(frame)

    def _send_first_status(self, out):
        for i, (_, kind, text) in enumerate(self._queue):
            if kind == "status":
                del self._queue[i]
                self._send(out, kind, text)
                self._stage = NEED_CONFIG
                return

    def _expire(self, now_s):
        """Move records that waited too long to the buffer; drop old `live`."""
        kept = deque()
        for item in self._queue:
            offered_s, kind, text = item
            if (now_s - offered_s <= self._live_limit_s
                    or kind in ("status", "config")):
                kept.append(item)
            else:
                self._store_text(kind, text)
        self._queue = kept

    def _store_text(self, kind, text):
        if kind in RECORDS:
            self._store(kind, messages.parse(kind, text))

    def _store(self, kind, record):
        if kind == "minute":
            record = messages.reduce(record)
        else:
            record = dict(record, message="backfill_event")
        kind = "backfill_" + kind
        if len(self._buffer) >= self._buffer_records:
            self._buffer.popleft()
            self._lost += 1
        self._buffer.append((kind, messages.build(kind, record)))
