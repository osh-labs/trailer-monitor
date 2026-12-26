"""Tests for the MQTT sink, with a fake client and no paho-mqtt.

Run: python3 -m unittest tests.test_sim_mqtt_sink
"""
import os
import re
import socket
import ssl
import sys
import traceback
import types
import unittest
from unittest import mock

from sim import mqtt_sink
from sim.mqtt_sink import MqttSink, MqttSinkError

HOST = "broker.invalid"
SETTINGS = {
    "TM_MQTT_HOST": HOST,
    "TM_MQTT_PORT": "8884",
    "TM_MQTT_CA": "ca-file",
    "TM_MQTT_CERT": "cert-file",
    "TM_MQTT_CERT_PRIVATE": "private-file",
    "TM_DEVICE_LABEL": "demo1",
}
EXAMPLE = os.path.join(os.path.dirname(mqtt_sink.__file__), "mqtt.env.example")


class Reason:
    def __init__(self, failure=False):
        self.is_failure = failure

    def __str__(self):
        return "Not authorized" if self.is_failure else "Success"


class FakeClient:
    """Records calls. ack "early" acknowledges before publish() returns."""

    def __init__(self, answer=Reason(), ack="early", rc=0, fail=None):
        self.answer, self.ack, self.rc, self.fail = answer, ack, rc, fail or {}
        self.calls = []
        self.mid = 0

    def __call__(self, client_id):
        self.client_id = client_id
        return self

    def _call(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if name in self.fail:
            raise self.fail[name]

    def names(self):
        return [c[0] for c in self.calls]

    def only(self, name):
        found = [c[1:] for c in self.calls if c[0] == name]
        assert len(found) == 1, found
        return found[0]

    def tls_set(self, *args, **kwargs):
        self._call("tls_set", *args, **kwargs)

    def tls_insecure_set(self, *args):
        self._call("tls_insecure_set", *args)

    def connect(self, *args, **kwargs):
        self._call("connect", *args, **kwargs)

    def loop_start(self):
        self._call("loop_start")
        if self.answer:
            self.on_connect(self, None, {}, self.answer, None)

    def subscribe(self, *args, **kwargs):
        self._call("subscribe", *args, **kwargs)

    def publish(self, *args, **kwargs):
        self._call("publish", *args, **kwargs)
        self.mid += 1
        if self.ack == "early" and self.rc == 0:
            self.on_publish(self, None, self.mid, Reason(), None)
        return types.SimpleNamespace(rc=self.rc, mid=self.mid)

    def disconnect(self):
        self._call("disconnect")

    def loop_stop(self):
        self._call("loop_stop")

    def receive(self, topic, payload):
        self.on_message(
            self, None, types.SimpleNamespace(topic=topic, payload=payload))


def without(*names):
    return {k: v for k, v in SETTINGS.items() if k not in names}


class SettingsTest(unittest.TestCase):
    def refused(self, settings, text):
        def factory(**kwargs):
            self.fail("a client was made")
        with self.assertRaisesRegex(MqttSinkError, text):
            MqttSink(settings, factory)

    def test_missing_or_empty_host(self):
        self.refused(without("TM_MQTT_HOST"), "TM_MQTT_HOST is not set")
        self.refused(dict(SETTINGS, TM_MQTT_HOST=" "), "TM_MQTT_HOST is not set")

    def test_bad_label(self):
        self.refused(without("TM_DEVICE_LABEL"), "TM_DEVICE_LABEL is not set")
        for label in ("a/b", "#", "+", "a b"):
            self.refused(dict(SETTINGS, TM_DEVICE_LABEL=label), "TM_DEVICE_LABEL")

    def test_bad_port(self):
        for port in ("0", "65536", "-1", "x"):
            self.refused(dict(SETTINGS, TM_MQTT_PORT=port), "TM_MQTT_PORT")

    def test_half_a_client_certificate(self):
        for name in ("TM_MQTT_CERT", "TM_MQTT_CERT_PRIVATE"):
            self.refused(without(name), "or neither")

    def test_optional_settings(self):
        client = FakeClient()
        MqttSink({"TM_MQTT_HOST": HOST, "TM_DEVICE_LABEL": "demo1"}, client)
        self.assertEqual(client.only("connect")[0], (HOST, 8883))
        tls = client.only("tls_set")[1]
        self.assertEqual(
            (tls["ca_certs"], tls["certfile"], tls["keyfile"]), (None,) * 3)

    def test_example_names_every_setting_with_placeholders(self):
        with open(EXAMPLE, encoding="utf-8") as f:
            found = dict(re.findall(r"^(\w+)=(.*)$", f.read(), re.M))
        self.assertEqual(set(found), set(SETTINGS))
        self.assertEqual(found.pop("TM_MQTT_PORT"), "8883")
        for value in found.values():
            self.assertRegex(value, r"^YOUR_[A-Z_]+$")


class ConnectTest(unittest.TestCase):
    def test_tls_set_before_connect_then_subscribed(self):
        client = FakeClient()
        MqttSink(SETTINGS, client)
        self.assertEqual(
            client.names(), ["tls_set", "connect", "loop_start", "subscribe"])
        tls = client.only("tls_set")[1]
        self.assertEqual(tls["ca_certs"], "ca-file")
        self.assertEqual(tls["certfile"], "cert-file")
        self.assertEqual(tls["keyfile"], "private-file")
        self.assertEqual(client.only("connect")[0], (HOST, 8884))
        self.assertEqual(client.only("subscribe"), (("tm/demo1/in/#",), {"qos": 1}))

    def test_settings_cannot_turn_off_verification(self):
        for value in ("0", "1", "false", "none", ""):
            extra = dict.fromkeys(
                ("TM_MQTT_INSECURE", "TM_MQTT_TLS", "TM_MQTT_VERIFY",
                 "TM_MQTT_CERT_REQS", "cert_reqs", "insecure"), value)
            client = FakeClient()
            MqttSink(dict(SETTINGS, TM_MQTT_CA="", **extra), client)
            self.assertEqual(
                client.only("tls_set")[1]["cert_reqs"], ssl.CERT_REQUIRED)
            self.assertNotIn("tls_insecure_set", client.names())

    def test_reconnect_subscribes_again(self):
        client = FakeClient()
        MqttSink(SETTINGS, client)
        client.on_connect(client, None, {}, Reason(), None)
        self.assertEqual(client.names().count("subscribe"), 2)

    def test_tls_file_error(self):
        client = FakeClient(fail={"tls_set": FileNotFoundError("no file")})
        with self.assertRaisesRegex(MqttSinkError, "TLS files"):
            MqttSink(SETTINGS, client)
        self.assertNotIn("connect", client.names())

    def test_connect_error(self):
        client = FakeClient(fail={"connect": ConnectionRefusedError("refused")})
        with self.assertRaisesRegex(MqttSinkError, "cannot connect"):
            MqttSink(SETTINGS, client)

    def test_errors_never_name_the_host(self):
        text = "certificate is not valid for '%s'" % HOST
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
                with self.assertRaisesRegex(MqttSinkError, part) as caught:
                    MqttSink(SETTINGS, FakeClient(fail={step: error}))
                shown = "".join(traceback.format_exception(
                    MqttSinkError, caught.exception,
                    caught.exception.__traceback__))
                self.assertNotIn(HOST, str(caught.exception))
                self.assertNotIn(HOST, shown)

    def test_refused_or_silent_broker(self):
        for answer, text in ((Reason(True), "Not authorized"),
                             (None, "did not answer")):
            client = FakeClient(answer=answer)
            with mock.patch.object(mqtt_sink, "WAIT_S", 0):
                with self.assertRaisesRegex(MqttSinkError, text):
                    MqttSink(SETTINGS, client)
            self.assertNotIn("subscribe", client.names())
            self.assertEqual(client.names()[-2:], ["disconnect", "loop_stop"])

    def test_default_client(self):
        fake = FakeClient()
        made = []

        def make(version, client_id):
            made.append(version)
            return fake(client_id)
        module = types.ModuleType("paho.mqtt.client")
        module.Client = make
        module.CallbackAPIVersion = types.SimpleNamespace(VERSION2="v2")
        package = types.ModuleType("paho.mqtt")
        package.client = module
        with mock.patch.dict(sys.modules, {
                "paho": types.ModuleType("paho"), "paho.mqtt": package,
                "paho.mqtt.client": module}):
            MqttSink(SETTINGS)
        self.assertEqual(made, ["v2"])

    def test_paho_not_installed(self):
        with mock.patch.dict(sys.modules, {"paho": None, "paho.mqtt": None}):
            with self.assertRaisesRegex(MqttSinkError, "needs paho-mqtt"):
                MqttSink(SETTINGS)


class SinkTest(unittest.TestCase):
    def test_publish_passes_values_through(self):
        client = FakeClient()
        sink = MqttSink(SETTINGS, client)
        sent = [("tm/demo1/minute", '{"a":1}', 1, False),
                ("tm/demo1/status", '{"b":2}', 1, True),
                ("tm/demo1/live", '{"c":3}', 0, False)]
        for i, (topic, text, qos, retain) in enumerate(sent):
            sink.publish(i, topic, text, qos, retain)
        self.assertEqual(
            [c[1:] for c in client.calls if c[0] == "publish"],
            [((t, x), {"qos": q, "retain": r}) for t, x, q, r in sent])
        sink.close()

    def test_publish_error(self):
        sink = MqttSink(SETTINGS, FakeClient(rc=15))
        with self.assertRaisesRegex(MqttSinkError, "code 15"):
            sink.publish(0, "tm/demo1/minute", "{}", 1, False)

    def test_samples_are_not_published(self):
        client = FakeClient()
        MqttSink(SETTINGS, client).sample(0, {"battery_v": 13012})
        self.assertNotIn("publish", client.names())

    def test_poll_returns_each_message_once_in_order(self):
        client = FakeClient()
        sink = MqttSink(SETTINGS, client)
        self.assertEqual(sink.poll(), [])
        client.receive("tm/demo1/in/live", b'{"on":true}')
        client.receive("tm/demo1/in/mode", b"\xff")
        self.assertEqual(sink.poll(), [("tm/demo1/in/live", '{"on":true}'),
                                       ("tm/demo1/in/mode", "\ufffd")])
        self.assertEqual(sink.poll(), [])

    def test_close_is_clean_and_repeatable(self):
        client = FakeClient(ack="manual")
        sink = MqttSink(SETTINGS, client)
        sink.publish(0, "tm/demo1/minute", "{}", 1, False)
        client.on_publish(client, None, 1, Reason(), None)
        sink.close()
        sink.close()
        self.assertEqual(client.names()[-2:], ["disconnect", "loop_stop"])
        self.assertEqual(client.names().count("disconnect"), 1)

    def test_close_reports_unacknowledged_messages(self):
        # Code 4: no connection. QoS 1 is kept for later, QoS 0 is dropped.
        for rc in (0, 4):
            client = FakeClient(ack="manual", rc=rc)
            sink = MqttSink(SETTINGS, client)
            sink.publish(0, "tm/demo1/live", "{}", 0, False)
            sink.publish(0, "tm/demo1/minute", "{}", 1, False)
            with mock.patch.object(mqtt_sink, "WAIT_S", 0):
                with self.assertRaisesRegex(MqttSinkError, "1 messages"):
                    sink.close()
            self.assertEqual(client.names()[-2:], ["disconnect", "loop_stop"])


if __name__ == "__main__":
    unittest.main()
