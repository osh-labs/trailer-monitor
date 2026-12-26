"""Wire the modules of the cloud service into one process.

Core joins the modules around one database and has no clock, thread, or network of its
own. Service adds the broker connection, the ticks, and the heartbeat. run() adds the web
server and the signals.

Connections. `conn` is the only one that stores messages and web requests. For a database
file, Core opens two more: one for the web reads, and one for the alerts, which must not
see a transaction that may still roll back. No write is ever nested in a write of another
connection. For a database in memory, all three are `conn`, and the web reads take the
write lock.

Logs hold the type and place of an exception, never its text: that could be a setting.
"""
import calendar
import contextlib
import json
import logging
import os
import re
import signal
import sys
import threading
import time
import traceback
import urllib.request

from cloud import (alarmbook, api_read, api_reports, api_write, auth, db, ingest, mqtt,
                   notifier, outbound, web)
from cloud.config import ConfigError
from telemetry import messages

TICK_S = 10
HEARTBEAT_S = 300
HEARTBEAT_LIMIT_S = 10
RETRY_S = (5, 10, 30, 60)  # between tries of the first broker connection; the last repeats
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

# These publish, so they must not run inside a transaction. They lock what they need.
_PUBLISHING = ("/api/live", "/api/mode", "/api/thresholds")

_COUNTED = ("minute", "event", "totals", "alarm")

_LINE = re.compile(r'\{\s*"t"\s*:\s*(\d+)\s*,\s*"topic"\s*:\s*("(?:[^"\\]|\\.)*")\s*,'
                   r'\s*"qos"\s*:\s*\d+\s*,\s*"retain"\s*:\s*(?:true|false)\s*,'
                   r'\s*"message"\s*:\s*(.*)\}', re.ASCII | re.DOTALL)

_log = logging.getLogger(__name__)


def _log_failure(what):
    kind, _, trace = sys.exc_info()
    frame = traceback.extract_tb(trace)[-1]
    _log.error("%s: %s at %s:%d", what, kind.__name__, os.path.basename(frame.filename),
               frame.lineno)


def _wall():
    return int(time.time())


class Core:
    def __init__(self, conn, settings, publish, transport=None, started_s=0, connected=None):
        """`publish(topic, text)` returns False if the message could not be sent.

        `transport` replaces the Pushover calls. `connected()` says whether the broker
        connection is up; without it there is no `broker_down` notice.
        """
        self._conn = conn
        self._settings = settings
        self._connected = connected
        label = settings.label
        path = conn.execute("PRAGMA database_list").fetchone()["file"]
        self._read_conn = db.open(path) if path else conn
        self._alert_conn = db.open(path) if path else conn
        if path:
            self._read_conn.execute("PRAGMA query_only = ON")
        self._read_lock = threading.Lock()
        self._handle_lock = threading.Lock()
        self._ingest = ingest.Ingest(conn, label)
        self._book = alarmbook.Book(conn, label, started_s)
        self._outbound = outbound.Outbound(conn, label, publish)
        self._notifier = notifier.Notifier(self._alert_conn, label, settings.pushover_app,
                                           settings.pushover_user, transport)
        self._early_config = None  # (topic, text, boot) of a retained config
        self.failures = 0  # messages lost to an exception

    def close(self):
        """Close the connections that Core opened. `conn` stays open."""
        if self._read_conn is not self._conn:
            with self._read_lock:
                self._read_conn.close()
            self._alert_conn.close()

    # Messages

    def handle(self, topic, text, retain, now_s):
        """Store one message and apply it. Return its facts.

        An exception is logged and counted, and the message leaves no trace.
        """
        with self._handle_lock:
            try:
                facts = self._apply(topic, text, retain, now_s)
                for fact in facts:
                    self._order_config(fact, topic, text, now_s)
                return facts
            except Exception:
                self.failures += 1
                _log_failure("a message was lost")
                return []

    def _apply(self, topic, text, retain, now_s):
        boot = self._book._boot
        try:
            with db.write(self._conn):
                facts = self._ingest.handle(topic, text, retain, now_s)
                for fact in facts:
                    self._book.observe(fact, now_s)
                    self._outbound.observe(fact, now_s)
        except BaseException:
            # The rollback undid the status, so the book must not remember its boot.
            self._book._boot = boot
            raise
        return facts

    def _order_config(self, fact, topic, text, now_s):
        """Apply a retained config again after the retained status that followed it.

        The broker sends retained messages in any order. If the counters of the trailer
        restarted, a config that comes first looks old, or the status discards it.
        """
        if fact.kind == "config" and fact.retained:
            self._early_config = (topic, text, fact.record["boot"])
        elif fact.kind == "status":
            early, self._early_config = self._early_config, None
            # A higher boot than that of the status is from before the restart.
            if early is not None and fact.retained and early[2] <= fact.record["boot"]:
                self._apply(early[0], early[1], True, now_s)

    # Time

    def tick(self, now_s):
        """Do what is due. Return False if a part failed; the others still run."""
        good = True
        for part in (self._book, self._outbound, self._notifier):
            try:
                part.tick(now_s)
            except Exception:
                good = False
                _log_failure("a tick failed")
        return good

    # Web

    def notices(self):
        """Words about the state of the service, for the dashboard."""
        found = []
        if not self._notifier.configured:
            found.append("alerts_not_configured")
        if self._settings.dev_email:
            found.append("dev_login")
        if self._connected is not None and not self._connected():
            found.append("broker_down")
        return found

    def app(self, gate, clock):
        """Return the WSGI application. `clock` returns the time in UTC seconds."""
        label = self._settings.label
        reads = (api_read.routes(self._read_conn, label, clock, self._ingest, self.notices)
                 + api_reports.routes(self._read_conn, label, clock))
        writes = (api_write.routes(self._conn, label, clock, self._outbound)
                  + api_reports.routes(self._conn, label, clock))
        routes = [(method, pattern, role, self._within(self._reading, handler))
                  for method, pattern, role, handler in reads if method == "GET"]
        for method, pattern, role, handler in writes:
            if method == "GET":
                continue
            if pattern not in _PUBLISHING:
                handler = self._within(self._writing, handler)
            routes.append((method, pattern, role, handler))
        return web.App(routes, gate, STATIC_DIR)

    @staticmethod
    def _within(context, handler):
        def run_within(request):
            with context():
                return handler(request)
        return run_within

    def _writing(self):
        return db.write(self._conn)

    @contextlib.contextmanager
    def _reading(self):
        """One snapshot of the database for all queries of a request."""
        if self._read_conn is self._conn:
            with db.write(self._conn):
                yield
            return
        with self._read_lock:
            self._read_conn.execute("BEGIN")
            try:
                yield
            finally:
                self._read_conn.execute("COMMIT")


def make_gate(settings, clock):
    """Return the login check. Raise ConfigError if there is none.

    `clock` must be the real time, or old logins would pass.
    """
    if settings.dev_email:
        verifier = auth.Dev(settings.dev_email)
    elif settings.access_team and settings.access_aud:
        verifier = auth.Access(settings.access_team, settings.access_aud, clock=clock)
    else:
        raise ConfigError("there is no login check: set TM_ACCESS_TEAM and TM_ACCESS_AUD, "
                          "or TM_AUTH_DEV_EMAIL for development")
    return auth.Gate(verifier, settings.control_emails)


def _get(url):
    with urllib.request.urlopen(url, timeout=HEARTBEAT_LIMIT_S) as answer:
        answer.read(1024)


class Service:
    """Core with the broker connection, the ticks, and the heartbeat, on two threads."""

    def __init__(self, conn, settings, clock, client_factory=None, transport=None, get=None):
        self._settings = settings
        self._clock = clock
        self._get = get or _get
        self._beat_s = None  # time of the last heartbeat that arrived
        self._stop = threading.Event()
        self._client = mqtt.Client(settings, self._on_message, client_factory)
        self.core = Core(conn, settings, self._client.publish, transport, clock(),
                         connected=lambda: self._client.connected)
        self._connector = threading.Thread(target=self._connect, name="broker", daemon=True)
        self._ticker = threading.Thread(target=self._tick, name="tick", daemon=True)

    def start(self):
        self._connector.start()
        self._ticker.start()

    def stop(self):
        """End the threads and the connection. Return False if a thread still runs."""
        self._stop.set()
        self._connector.join(20)
        self._client.stop()
        self._ticker.join(30)
        return not (self._connector.is_alive() or self._ticker.is_alive())

    def step(self, now_s):
        """One tick, and the heartbeat if it is due."""
        good = self.core.tick(now_s)
        url = self._settings.heartbeat_url
        if not (good and url and self._client.connected):
            return
        if self._beat_s is not None and 0 <= now_s - self._beat_s < HEARTBEAT_S:
            return
        try:
            self._get(url)
            self._beat_s = now_s
        except Exception:  # tried again at the next tick
            _log_failure("the heartbeat failed")

    def _on_message(self, topic, text, retain):
        self.core.handle(topic, text, retain, self._clock())

    def _connect(self):
        """Make the first connection. After that the client reconnects by itself."""
        said = None
        tries = 0
        while not self._stop.is_set():
            try:
                self._client.start()
                _log.info("connected to the MQTT broker")
                return
            except mqtt.MqttError as e:  # its text never holds a setting
                if str(e) != said:
                    said = str(e)
                    _log.error("%s", said)
            except Exception:
                _log_failure("the broker connection failed")
            self._stop.wait(RETRY_S[min(tries, len(RETRY_S) - 1)])
            tries += 1

    def _tick(self):
        while not self._stop.is_set():
            try:
                self.step(self._clock())
            except Exception:
                _log_failure("a tick failed")
            self._stop.wait(TICK_S)


def newest_time(conn, label):
    """Return the arrival time of the newest stored message, or None."""
    row = conn.execute("SELECT max(coalesce(last_seen_s, 0), coalesce(status_received_s, 0), "
                       "coalesce(config_received_s, 0)) AS t FROM device WHERE label = ?",
                       (label,)).fetchone()
    return (row["t"] or None) if row is not None else None


def run(settings, clock="wall"):
    """Serve until SIGTERM or SIGINT. Return the exit status.

    With clock="data", "now" is the newest stored time. That is for showing a replayed
    database: only the web server runs, without the broker, alerts, and heartbeat.
    """
    gate = make_gate(settings, _wall)
    conn = db.open(settings.db_path)
    service = None
    if clock == "data":
        now_s = newest_time(conn, settings.label)
        if now_s is None:
            conn.close()
            raise ConfigError("the database holds no message of this trailer")
        core = Core(conn, settings, lambda topic, text: False, started_s=now_s,
                    connected=lambda: False)
        app = core.app(gate, lambda: now_s)
    else:
        service = Service(conn, settings, _wall)
        core = service.core
        app = core.app(gate, _wall)
    server = web.serve(app, settings.bind_host, settings.bind_port)

    # A plain list: a handler that sets an Event can block on the lock of that Event.
    signals = []
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda received, frame: signals.append(received))
    server_thread = threading.Thread(target=server.serve_forever, name="web", daemon=True)
    server_thread.start()
    if service is not None:
        service.start()
    _log.info("started")
    while not signals and server_thread.is_alive():
        time.sleep(0.5)

    if server_thread.is_alive():
        server.shutdown()
    server.server_close()
    ended = service is None or service.stop()
    if ended:  # else a thread may still use the connections, and the exit closes them
        core.close()
        with db.write(conn):  # let a web request finish
            pass
        conn.close()
    _log.info("stopped")
    return 0 if signals else 1


# Replay

def parse_utc(text):
    """Return the UTC seconds of a time such as 2027-01-15T00:00:00Z."""
    return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))


def _lines(path):
    """Yield (t, topic, message text) for each message of a simulator file.

    The text is cut out of the line, so that its numbers stay as they were sent.
    """
    with open(path, encoding="utf-8") as file:
        for number, line in enumerate(file, 1):
            line = line.strip()
            match = _LINE.fullmatch(line)
            if match is not None:
                yield int(match.group(1)), json.loads(match.group(2)), match.group(3).strip()
            elif line and not re.match(r'\{\s*"t"\s*:\s*\d+\s*,\s*"samples"', line):
                raise ValueError("line %d is not a message of the simulator" % number)


def _first_start(path):
    """Return the time of t = 0, from the first message that knows its time."""
    for t, topic, text in _lines(path):
        try:
            record = messages.parse(json.loads(text)["message"], text)
        except (KeyError, TypeError, ValueError):
            continue
        # A backfill message holds an old time, not the time of its arrival.
        if (type(record.get("time")) is int and record.get("time_uncertain") is False
                and not record["message"].startswith("backfill_")):
            return record["time"] - t
    raise ValueError("no message has a time: use --start")


def _counts(conn, label):
    out = {table: conn.execute("SELECT count(*) AS n FROM %s WHERE label = ?" % table,
                               (label,)).fetchone()["n"] for table in _COUNTED}
    # The table keeps only the newest rows, but the ids go on.
    out["reject"] = conn.execute("SELECT coalesce(max(id), 0) AS n FROM reject").fetchone()["n"]
    return out


def replay(conn, settings, path, start_s=None):
    """Store a simulator file as if it arrived live. Return the number of new rows by
    table, and of messages lost to an exception as `failed`. No alert is sent.
    """
    label = settings.label
    if start_s is None:
        start_s = _first_start(path)
    settings = settings._replace(pushover_app=None, pushover_user=None)
    before = _counts(conn, label)
    core = Core(conn, settings, lambda topic, text: False, started_s=start_s)
    try:
        tick_s = start_s
        for t, topic, text in _lines(path):
            now_s = start_s + t
            while tick_s <= now_s:
                core.tick(tick_s)
                tick_s += TICK_S
            parts = topic.split("/", 2)
            if len(parts) == 3:
                parts[1] = label
            # Not the retain flag of the file: that is how the message was published. A
            # broker clears it when it delivers to a client that is already connected.
            core.handle("/".join(parts), text, False, now_s)
    finally:
        core.close()
    after = _counts(conn, label)
    return dict({name: after[name] - before[name] for name in after}, failed=core.failures)
