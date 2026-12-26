"""The deployment's broker files against a real Mosquitto on this computer.

Every certificate is made for the run, in a temporary folder.
"""
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest

from paho.mqtt import client as paho

from cloud import config, db, mqtt, service

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY = os.path.join(ROOT, "deploy")
WAIT_S = 20
# MQTT 5 reason codes. NO_READER is a success.
NO_READER = 16
NOT_AUTHORIZED = 135
# An MQTT 3.1.1 CONNECT with the client ID "ab", and the answer that accepts it.
CONNECT = b"\x10\x0e\x00\x04MQTT\x04\x02\x00\x3c\x00\x02ab"
CONNACK = b"\x20\x02\x00\x00"

MISSING = [name for name in ("mosquitto", "openssl") if shutil.which(name) is None]


def script(name, *args):
    subprocess.run(["bash", os.path.join(DEPLOY, "ca", name), *args], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Inbox:
    """Messages of any thread, with a wait."""

    def __init__(self):
        self.items = []
        self._changed = threading.Condition()

    def add(self, item):
        with self._changed:
            self.items.append(item)
            self._changed.notify_all()

    def wait(self, count):
        with self._changed:
            self._changed.wait_for(lambda: len(self.items) >= count, WAIT_S)
            return list(self.items)


class Raw:
    """A plain MQTT 5 client, which learns when a message is refused."""

    def __init__(self, test, name, client_id="", subscribe=None):
        self.inbox, self.answers = Inbox(), Inbox()
        self.ups, self.downs, subscribed = Inbox(), Inbox(), Inbox()
        self.client = c = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=client_id,
                                      protocol=paho.MQTTv5)
        c.on_connect = lambda c, u, f, code, p: self.ups.add(code)
        c.on_disconnect = lambda c, u, f, code, p: self.downs.add(code)
        c.on_subscribe = lambda c, u, mid, codes, p: subscribed.add(codes)
        c.on_publish = lambda c, u, mid, code, p: self.answers.add(code.value)
        c.on_message = lambda c, u, m: self.inbox.add(
            (m.topic, m.payload.decode("utf-8"), bool(m.retain)))
        c.tls_set(ca_certs=test.file("ca.pem"), certfile=test.file("client-%s.pem" % name),
                  keyfile=test.file("client-%s.key" % name))
        c.connect("localhost", test.port)
        c.loop_start()
        test.addCleanup(self.close)
        test.assertEqual([code.is_failure for code in self.ups.wait(1)], [False])
        if subscribe:
            c.subscribe(subscribe, qos=1)
            test.assertEqual(len(subscribed.wait(1)), 1)

    def send(self, topic, text, retain=False):
        """Publish at QoS 1 and return the broker's reason code."""
        count = len(self.answers.items)
        self.client.publish(topic, text, qos=1, retain=retain)
        return self.answers.wait(count + 1)[count]

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()


class CloudClient(mqtt.Client):
    """The client of the service, with a sign that its subscriptions are made."""

    def __init__(self, *args):
        self.subscribed = Inbox()
        super().__init__(*args)

    def _on_subscribe(self, *args):
        super()._on_subscribe(*args)
        self.subscribed.add(True)


@unittest.skipIf(MISSING, "not on the path: " + ", ".join(MISSING))
class BrokerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.certs = os.path.join(folder.name, "certs")
        other = os.path.join(folder.name, "other")
        script("make_ca.sh", cls.certs)
        script("make_cert.sh", cls.certs, "server", "broker.example.com")
        for name in ("demo1", "demo2", "tm-cloud"):
            script("make_cert.sh", cls.certs, "client", name)
        script("make_ca.sh", other)
        script("make_cert.sh", other, "client", "demo1")
        cls.stranger = os.path.join(other, "client-demo1")

    def file(self, name):
        return os.path.join(self.certs, name)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.port = free_port()
        self.broker = None
        self.addCleanup(self.stop_broker)
        self.start_broker()

    def broker_file(self):
        """The repository's configuration, with only its places changed."""
        with open(os.path.join(DEPLOY, "mosquitto", "trailer-monitor.conf"),
                  encoding="utf-8") as f:
            text = f.read()
        for name, value in (
                ("listener", "%d 127.0.0.1" % self.port),
                ("cafile", self.file("ca.pem")),
                ("certfile", self.file("server-broker.example.com.pem")),
                ("keyfile", self.file("server-broker.example.com.key")),
                ("acl_file", os.path.join(DEPLOY, "mosquitto", "acl")),
                ("persistence_location", self.folder + "/"),
                ("log_dest", "file " + os.path.join(self.folder, "log"))):
            text, count = re.subn(r"(?m)^%s .*$" % name, "%s %s" % (name, value), text)
            self.assertEqual(count, 1, name)
        if os.geteuid() == 0:
            text += "\nuser root\n"  # else the broker cannot read the temporary folder
        path = os.path.join(self.folder, "broker.conf")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def start_broker(self):
        self.broker = subprocess.Popen(["mosquitto", "-c", self.broker_file()],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pause = threading.Event()
        for _ in range(WAIT_S * 20):
            if self.broker.poll() is not None:
                break
            try:
                socket.create_connection(("127.0.0.1", self.port), 1).close()
                return
            except OSError:
                pause.wait(0.05)
        self.fail("the broker did not start")

    def stop_broker(self):
        if self.broker is not None:
            self.broker.send_signal(signal.SIGTERM)
            try:
                self.broker.wait(WAIT_S)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait()
            self.broker = None

    def settings(self):
        return config.load({
            "TM_DEVICE_LABEL": "demo1", "TM_CLOUD_DB": ":memory:",
            "TM_MQTT_HOST": "localhost", "TM_MQTT_PORT": str(self.port),
            "TM_MQTT_CA": self.file("ca.pem"),
            "TM_MQTT_CERT": self.file("client-tm-cloud.pem"),
            "TM_MQTT_CERT_PRIVATE": self.file("client-tm-cloud.key")})

    def cloud_client(self, on_message):
        client = CloudClient(self.settings(), on_message)
        self.addCleanup(client.stop)
        client.start()
        self.assertEqual(len(client.subscribed.wait(1)), 1)
        return client

    def answer(self, files=None):
        """What the broker answers to CONNECT. Empty if it refuses."""
        context = ssl.create_default_context(cafile=self.file("ca.pem"))
        if files:
            context.load_cert_chain(files + ".pem", files + ".key")
        with socket.create_connection(("localhost", self.port), WAIT_S) as plain:
            try:
                with context.wrap_socket(plain, server_hostname="localhost") as s:
                    s.sendall(CONNECT)
                    return s.recv(4)
            except socket.timeout:
                raise
            except OSError:  # an SSLError is one
                return b""

    def test_only_a_client_certificate_of_the_authority_connects(self):
        self.assertEqual(self.answer(self.file("client-demo1")), CONNACK)
        self.assertEqual(self.answer(), b"")
        self.assertEqual(self.answer(self.stranger), b"")
        self.assertEqual(self.answer(self.file("server-broker.example.com")), b"")

    def test_no_plain_connection(self):
        with socket.create_connection(("localhost", self.port), WAIT_S) as s:
            s.sendall(CONNECT)
            try:
                self.assertNotEqual(s.recv(4), CONNACK)
            except ConnectionError:
                pass

    def test_a_device_writes_only_its_own_topics(self):
        watcher = Raw(self, "tm-cloud", subscribe="tm/#")
        device = Raw(self, "demo1")
        for topic in ("tm/demo1/in/mode", "tm/demo2/status", "tm/demo2/in/live",
                      "tm/demo1/other", "tm/demo1/status/more", "other"):
            self.assertEqual(device.send(topic, "no"), NOT_AUTHORIZED, topic)
        self.assertEqual(device.send("tm/demo1/status", "yes"), 0)
        # Messages of one client arrive in order, so a refused one would be first.
        self.assertEqual(watcher.inbox.wait(1), [("tm/demo1/status", "yes", False)])

    def test_a_device_reads_only_its_own_requests(self):
        device = Raw(self, "demo1", subscribe="#")
        other = Raw(self, "demo2")
        self.assertEqual(other.send("tm/demo2/status", "no"), 0)
        cloud = Raw(self, "tm-cloud")
        self.assertEqual(cloud.send("tm/demo2/in/live", "no"), 0)
        self.assertEqual(cloud.send("tm/demo1/in/live", "yes"), 0)
        self.assertEqual(device.inbox.wait(1), [("tm/demo1/in/live", "yes", False)])

    def test_the_service_reads_telemetry_and_writes_requests(self):
        inbox = Inbox()
        client = self.cloud_client(lambda topic, text, retain: inbox.add((topic, text, retain)))
        device = Raw(self, "demo1", subscribe="tm/demo1/in/#")
        self.assertEqual(device.send("tm/demo1/status", "up"), 0)
        self.assertEqual(inbox.wait(1), [("tm/demo1/status", "up", False)])
        self.assertTrue(client.publish("tm/demo1/in/live", "down"))
        self.assertEqual(device.inbox.wait(1), [("tm/demo1/in/live", "down", False)])

    def test_the_service_cannot_write_telemetry(self):
        cloud = Raw(self, "tm-cloud")
        self.assertEqual(cloud.send("tm/demo1/status", "no"), NOT_AUTHORIZED)

    def test_a_device_cannot_take_over_the_session_of_the_service(self):
        watcher = Raw(self, "tm-cloud", client_id="tm-cloud", subscribe="tm/#")
        device = Raw(self, "demo1", client_id="tm-cloud")
        self.assertEqual(device.send("tm/demo1/status", "yes"), 0)
        self.assertEqual(len(watcher.inbox.wait(1)), 1)
        self.assertEqual(watcher.downs.items, [])

    def test_retained_messages_survive_a_restart_of_the_broker(self):
        device = Raw(self, "demo1")
        self.assertEqual(device.send("tm/demo1/status", "kept", retain=True), NO_READER)
        device.close()
        self.stop_broker()
        self.start_broker()
        watcher = Raw(self, "tm-cloud", subscribe="tm/#")
        self.assertEqual(watcher.inbox.wait(1), [("tm/demo1/status", "kept", True)])

    def test_the_smoke_scenario_reaches_the_core_without_a_reject(self):
        conn = db.open(":memory:")
        self.addCleanup(conn.close)
        now_s = service.parse_utc("2027-01-15T12:00:00Z")
        core = service.Core(conn, self.settings(), lambda topic, text: False, started_s=now_s)
        self.addCleanup(core.close)
        handled = Inbox()

        def on_message(topic, text, retain):
            core.handle(topic, text, retain, now_s)
            handled.add(topic)

        client = self.cloud_client(on_message)
        env = dict(os.environ, TM_MQTT_HOST="localhost", TM_MQTT_PORT=str(self.port),
                   TM_DEVICE_LABEL="demo1", TM_MQTT_CA=self.file("ca.pem"),
                   TM_MQTT_CERT=self.file("client-demo1.pem"),
                   TM_MQTT_CERT_PRIVATE=self.file("client-demo1.key"))
        run = subprocess.run([sys.executable, "-m", "sim", "run", "smoke", "--sink", "mqtt"],
                             cwd=ROOT, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        sent = int(re.match(rb"(\d+) messages", run.stderr).group(1))
        self.assertGreater(sent, 100)
        self.assertEqual(len(handled.wait(sent)), sent)
        client.stop()

        def count(table):
            return conn.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"]

        rejects = [tuple(row) for row in conn.execute("SELECT * FROM reject")]
        self.assertEqual(rejects, [])
        self.assertEqual(core.failures, 0)
        self.assertGreater(count("minute"), 0)
        self.assertGreater(count("event"), 0)
        device = conn.execute("SELECT * FROM device WHERE label = 'demo1'").fetchone()
        self.assertEqual(device["last_seen_s"], now_s)
        self.assertIn("message", json.loads(device["config_text"]))


if __name__ == "__main__":
    unittest.main()
