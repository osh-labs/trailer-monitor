"""Sink that publishes simulator messages to an MQTT broker over TLS.

Settings use the environment variable names in sim/mqtt.env.example. No
setting turns off TLS or the check of the broker's certificate.
"""
import collections
import re
import socket
import ssl
import threading

DEFAULT_PORT = 8883
KEEPALIVE_S = 60
# Longest wait for the broker to accept the connection, and at close for the
# next acknowledgement.
WAIT_S = 10

# paho-mqtt result codes. With NO_CONN, paho keeps a QoS 1 message and sends it
# after it reconnects, and drops a QoS 0 message.
_OK = 0
_NO_CONN = 4


class MqttSinkError(ValueError):
    """Bad settings or a broker problem. The text is meant for the user."""


def _paho_client(client_id):
    try:
        from paho.mqtt import client as paho
    except ImportError:
        raise MqttSinkError(
            "the MQTT sink needs paho-mqtt: "
            "python3 -m pip install -r requirements.txt") from None
    return paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=client_id)


def _connect_problem(error):
    """Return fixed text for a failed connection.

    The error's own text can name the broker's host, which must not reach logs
    or this public repository, so it is never used.
    """
    if isinstance(error, ssl.SSLCertVerificationError):
        return ("its certificate failed verification; check TM_MQTT_CA and "
                "that the certificate names TM_MQTT_HOST")
    if isinstance(error, ssl.SSLError):
        return "the TLS handshake failed"
    if isinstance(error, (socket.gaierror, UnicodeError)):
        return "the name in TM_MQTT_HOST could not be resolved"
    if isinstance(error, socket.timeout):
        return "it timed out"
    if isinstance(error, ConnectionRefusedError):
        return "connection refused; check TM_MQTT_PORT"
    return "network error"


def _read(settings):
    """Return (host, port, label, ca, cert, private); absent files are None."""
    def get(name):
        return str(settings.get(name) or "").strip() or None

    host = get("TM_MQTT_HOST")
    if host is None:
        raise MqttSinkError("TM_MQTT_HOST is not set; see sim/mqtt.env.example")
    label = get("TM_DEVICE_LABEL")
    if label is None:
        raise MqttSinkError(
            "TM_DEVICE_LABEL is not set; see sim/mqtt.env.example")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", label):
        raise MqttSinkError(
            "TM_DEVICE_LABEL may hold only letters, digits, '_' and '-'")
    port = get("TM_MQTT_PORT") or str(DEFAULT_PORT)
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise MqttSinkError("TM_MQTT_PORT must be a number from 1 to 65535")
    cert, private = get("TM_MQTT_CERT"), get("TM_MQTT_CERT_PRIVATE")
    if (cert is None) != (private is None):
        raise MqttSinkError(
            "set both TM_MQTT_CERT and TM_MQTT_CERT_PRIVATE, or neither")
    return host, int(port), label, get("TM_MQTT_CA"), cert, private


class MqttSink:
    """Implements the Sink protocol of sim/sinks.py.

    client_factory(client_id=...) returns a paho-mqtt 2.x client that uses
    callback API version 2.
    """

    def __init__(self, settings, client_factory=None):
        host, port, label, ca, cert, private = _read(settings)
        self._in_topic = "tm/%s/in/#" % label
        self._inbound = collections.deque()
        # Guards the fields below. Never held while calling the client: paho
        # runs callbacks under its own locks, so that could deadlock.
        self._changed = threading.Condition()
        self._accepted = None  # None until the broker answers
        self._refusal = ""
        self._pending = {}  # message id -> QoS, not yet acknowledged
        self._early = set()  # acknowledged before publish() returned
        self._closed = False

        factory = client_factory or _paho_client
        self._client = client = factory(client_id="tm-sim-" + label)
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.on_publish = self._on_publish
        try:
            client.tls_set(ca_certs=ca, certfile=cert, keyfile=private,
                           cert_reqs=ssl.CERT_REQUIRED)
        except (OSError, ValueError):
            raise MqttSinkError(
                "cannot load the TLS files named by TM_MQTT_CA, TM_MQTT_CERT, "
                "and TM_MQTT_CERT_PRIVATE") from None
        try:
            client.connect(host, port, keepalive=KEEPALIVE_S)
        except (OSError, ValueError) as e:
            raise MqttSinkError("cannot connect to the MQTT broker: "
                                + _connect_problem(e)) from None
        client.loop_start()
        with self._changed:
            self._changed.wait_for(lambda: self._accepted is not None, WAIT_S)
            accepted = self._accepted
        if not accepted:
            self._stop()
            raise MqttSinkError("the MQTT broker %s" % (
                "did not answer in %d s" % WAIT_S if accepted is None
                else "refused the connection: %s" % self._refusal))

    # Callbacks, run on the client's thread.

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        accepted = not reason_code.is_failure
        if accepted:
            # Here and not in __init__, so that a reconnect subscribes again.
            client.subscribe(self._in_topic, qos=1)
        with self._changed:
            self._accepted = accepted
            self._refusal = str(reason_code)
            self._changed.notify_all()

    def _on_message(self, client, userdata, message):
        # Bad UTF-8 must not raise here, because that would end the client's
        # thread. The replacement text fails the reader's message check.
        self._inbound.append(
            (message.topic, message.payload.decode("utf-8", "replace")))

    def _on_publish(self, client, userdata, mid, reason_code, properties):
        with self._changed:
            if self._pending.pop(mid, None) is None:
                self._early.add(mid)
            self._changed.notify_all()

    # Sink protocol.

    def publish(self, sim_t, topic, text, qos, retain):
        info = self._client.publish(topic, text, qos=qos, retain=retain)
        if info.rc not in (_OK, _NO_CONN):
            raise MqttSinkError("MQTT publish failed with code %d" % info.rc)
        if info.rc == _NO_CONN and qos == 0:
            return
        with self._changed:
            if info.mid in self._early:
                self._early.discard(info.mid)
            else:
                self._pending[info.mid] = qos

    def sample(self, sim_t, samples):
        """Samples are not telemetry messages, so none are published."""

    def poll(self):
        """Return the (topic, text) pairs received since the last call."""
        out = []
        while self._inbound:
            out.append(self._inbound.popleft())
        return out

    def close(self):
        """Wait for QoS 1 messages to be acknowledged, then disconnect."""
        if self._closed:
            return
        self._closed = True
        try:
            with self._changed:
                left = self._unacknowledged()
                while left and self._changed.wait_for(
                        lambda: self._unacknowledged() < left, WAIT_S):
                    left = self._unacknowledged()
        finally:
            self._stop()
        if left:
            raise MqttSinkError(
                "%d messages were not acknowledged by the MQTT broker" % left)

    def _unacknowledged(self):
        return sum(1 for qos in self._pending.values() if qos)

    def _stop(self):
        self._client.disconnect()
        self._client.loop_stop()
