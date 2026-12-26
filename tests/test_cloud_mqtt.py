"""Tests for the broker connection, with a fake client and no paho-mqtt.

Run: python3 -m unittest tests.test_cloud_mqtt
"""
import socket
import ssl
import sys
import traceback
import types
import unittest
from unittest import mock

from cloud import mqtt
from cloud.mqtt import Client, MqttError

HOST = "broker.example.com"
OUTBOUND = ["minute", "status", "event", "live", "config",
            "backfill_minute", "backfill_event"]


def settings(**changes):
    values = dict(label="demo1", mqtt_host=HOST, mqtt_port=8884,
                  mqtt_ca="ca-file", mqtt_cert="cert-file",
                  mqtt_cert_private="private-file")
    values.update(changes)
    return types.SimpleNamespace(**values)


class Reason:
    def __init__(self, failure=False):
        self.is_failure = failure

    def __str__(self):
        return "Not authorized" if self.is_failure else "Success"


class FakeClient:
    """Records calls and answers a connection when its loop starts."""

    def __init__(self, answer=Reason(), rc=0, fail=None):
        self.answer, self.rc, self.fail = answer, rc, fail or {}
        self.calls = []
        self.made = []

    def __call__(self, **kwargs):
        self.made.append(kwargs)
        return self

    def _call(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if name in self.fail:
            raise self.fail[name]

    def names(self):
        return [c[0] for c in self.calls]

    def all(self, name):
        return [c[1:] for c in self.calls if c[0] == name]

    def tls_set(self, *args, **kwargs):
        self._call("tls_set", *args, **kwargs)

    def tls_insecure_set(self, *args):
        self._call("tls_insecure_set", *args)

    def connect(self, *args, **kwargs):
        self._call("connect", *args, **kwargs)

    def loop_start(self):
        self._call("loop_start")
        if self.answer:
            self.accept(self.answer)

    def subscribe(self, *args, **kwargs):
        self._call("subscribe", *args, **kwargs)

    def publish(self, *args, **kwargs):
        self._call("publish", *args, **kwargs)
        return types.SimpleNamespace(rc=self.rc, mid=1)

    def disconnect(self):
        self._call("disconnect")

    def loop_stop(self):
        self._call("loop_stop")

    # What the broker does.

    def accept(self, answer=Reason()):
        self.on_connect(self, None, {}, answer, None)

    def drop(self):
        self.on_disconnect(self, None, {}, Reason(True), None)

    def receive(self, topic, payload, retain=False):
        self.on_message(self, None, types.SimpleNamespace(
            topic=topic, payload=payload, retain=retain))


def started(fake, on_message=None, **changes):
    client = Client(settings(**changes), on_message, fake)
    client.start()
    return client


class StartTest(unittest.TestCase):
    def test_order_and_values(self):
        fake = FakeClient()
        client = started(fake)
        self.assertTrue(client.connected)
        self.assertEqual(
            fake.names(), ["tls_set", "connect", "loop_start", "subscribe"])
        self.assertEqual(fake.all("tls_set"), [((), {
            "ca_certs": "ca-file", "certfile": "cert-file",
            "keyfile": "private-file", "cert_reqs": ssl.CERT_REQUIRED})])
        self.assertEqual(fake.all("connect")[0][0], (HOST, 8884))

    def test_tls_is_set_without_any_tls_files(self):
        fake = FakeClient()
        started(fake, mqtt_ca=None, mqtt_cert=None, mqtt_cert_private=None)
        self.assertEqual(
            fake.all("tls_set")[0][1]["cert_reqs"], ssl.CERT_REQUIRED)
        self.assertNotIn("tls_insecure_set", fake.names())

    def test_persistent_session(self):
        fake = FakeClient()
        started(fake)
        self.assertEqual(
            fake.made, [{"client_id": "tm-cloud", "clean_session": False}])

    def test_subscribes_to_the_outbound_topics_after_each_connect(self):
        fake = FakeClient()
        client = started(fake)
        fake.drop()
        self.assertFalse(client.connected)
        fake.accept()
        self.assertTrue(client.connected)
        calls = fake.all("subscribe")
        self.assertEqual(len(calls), 2)
        for args, kwargs in calls:
            self.assertEqual(kwargs, {})
            self.assertEqual(sorted(args[0]), sorted(
                ("tm/demo1/" + name, 1) for name in OUTBOUND))

    def test_refused_subscription_is_logged(self):
        fake = FakeClient()
        started(fake)
        with self.assertLogs("cloud.mqtt", "ERROR") as logs:
            fake.on_subscribe(fake, None, 1, [Reason(), Reason(True)], None)
        self.assertIn("refused 1 subscriptions", logs.output[0])

    def test_no_host(self):
        fake = FakeClient()
        with self.assertRaisesRegex(MqttError, "TM_MQTT_HOST is not set"):
            started(fake, mqtt_host=None)
        self.assertEqual(fake.made, [])

    def test_second_start_does_nothing(self):
        fake = FakeClient()
        started(fake).start()
        self.assertEqual(fake.names().count("connect"), 1)

    def test_errors_never_name_the_host(self):
        text = "problem with '%s'" % HOST
        cases = [("connect", kind(1, text), part) for kind, part in (
            (ssl.SSLCertVerificationError, "failed verification"),
            (ssl.SSLError, "handshake"),
            (socket.gaierror, "resolved"),
            (socket.timeout, "timed out"),
            (ConnectionRefusedError, "refused"),
            (OSError, "network error"),
            (ValueError, "network error"))]
        cases.append(("connect", UnicodeError(text), "resolved"))
        cases.append(("tls_set", OSError(1, text), "TLS files"))
        for step, error, part in cases:
            with self.subTest(step=step, error=type(error).__name__):
                with self.assertRaisesRegex(MqttError, part) as caught:
                    started(FakeClient(fail={step: error}))
                shown = "".join(traceback.format_exception(
                    MqttError, caught.exception,
                    caught.exception.__traceback__))
                self.assertNotIn(HOST, shown)

    def test_refused_or_silent_broker_then_retry(self):
        for answer, text in ((Reason(True), "refused .*Not authorized"),
                             (None, "did not answer")):
            with self.subTest(text=text):
                fake = FakeClient(answer=answer)
                client = Client(settings(), None, fake)
                with mock.patch.object(mqtt, "WAIT_S", 0):
                    with self.assertRaisesRegex(MqttError, text) as caught:
                        client.start()
                self.assertNotIn(HOST, str(caught.exception))
                self.assertFalse(client.connected)
                self.assertNotIn("subscribe", fake.names())
                self.assertEqual(
                    fake.names()[-2:], ["disconnect", "loop_stop"])
                fake.answer = Reason()
                client.start()
                self.assertTrue(client.connected)

    def test_default_client(self):
        fake = FakeClient()
        versions = []

        def make(version, **kwargs):
            versions.append(version)
            return fake(**kwargs)
        module = types.ModuleType("paho.mqtt.client")
        module.Client = make
        module.CallbackAPIVersion = types.SimpleNamespace(VERSION2="v2")
        package = types.ModuleType("paho.mqtt")
        package.client = module
        with mock.patch.dict(sys.modules, {
                "paho": types.ModuleType("paho"), "paho.mqtt": package,
                "paho.mqtt.client": module}):
            started(None)
        self.assertEqual(versions, ["v2"])
        self.assertEqual(
            fake.made, [{"client_id": "tm-cloud", "clean_session": False}])

    def test_paho_not_installed(self):
        with mock.patch.dict(sys.modules, {"paho": None, "paho.mqtt": None}):
            with self.assertRaisesRegex(MqttError, "needs paho-mqtt"):
                started(None)


class PublishTest(unittest.TestCase):
    TOPIC = "tm/demo1/in/live"

    def test_request_topics(self):
        fake = FakeClient()
        client = started(fake)
        for name in ("live", "thresholds", "mode"):
            self.assertIs(client.publish("tm/demo1/in/" + name, "{}"), True)
        self.assertEqual(fake.all("publish"), [
            (("tm/demo1/in/" + name, "{}"), {"qos": 1, "retain": False})
            for name in ("live", "thresholds", "mode")])

    def test_other_topics_are_refused(self):
        fake = FakeClient()
        client = started(fake)
        for topic in ("tm/demo1/minute", "tm/demo2/in/live", "tm/demo1/in",
                      "tm/demo1/in/", "tm/demo1/in/#", "tm/demo1/in/other",
                      "x/tm/demo1/in/live", ""):
            with self.subTest(topic=topic):
                with self.assertRaises(MqttError):
                    client.publish(topic, "{}")
        self.assertNotIn("publish", fake.names())

    def test_false_and_not_queued_when_not_connected(self):
        fake = FakeClient()
        client = Client(settings(), None, fake)
        self.assertIs(client.publish(self.TOPIC, "{}"), False)
        client.start()
        fake.drop()
        self.assertIs(client.publish(self.TOPIC, "{}"), False)
        fake.accept()
        client.stop()
        self.assertIs(client.publish(self.TOPIC, "{}"), False)
        self.assertNotIn("publish", fake.names())

    def test_false_when_the_client_reports_a_failure(self):
        self.assertIs(
            started(FakeClient(rc=4)).publish(self.TOPIC, "{}"), False)


class MessageTest(unittest.TestCase):
    def test_values(self):
        got = []
        fake = FakeClient()
        started(fake, lambda *args: got.append(args))
        fake.receive("tm/demo1/minute", '{"a":"\u00e9"}'.encode("utf-8"))
        fake.receive("tm/demo1/status", b"{}", retain=True)
        fake.receive("tm/demo1/event", b"\xff")
        self.assertEqual(got, [("tm/demo1/minute", '{"a":"\u00e9"}', False),
                               ("tm/demo1/status", "{}", True),
                               ("tm/demo1/event", None, False)])

    def test_failing_handler_does_not_end_the_thread(self):
        fake = FakeClient()
        started(fake, mock.Mock(side_effect=RuntimeError("private text")))
        with self.assertLogs("cloud.mqtt", "ERROR") as logs:
            fake.receive("tm/demo1/minute", b"{}")
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("private text", logs.output[0])


class StopTest(unittest.TestCase):
    def test_stop_disconnects_once(self):
        fake = FakeClient()
        client = started(fake)
        client.stop()
        client.stop()
        self.assertFalse(client.connected)
        self.assertEqual(fake.names()[-2:], ["disconnect", "loop_stop"])
        self.assertEqual(fake.names().count("disconnect"), 1)

    def test_stop_before_start(self):
        fake = FakeClient()
        Client(settings(), None, fake).stop()
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
