"""Broker connection of the cloud service, over TLS.

No setting turns off TLS or the check of the broker's certificate. Error and
log text never holds the broker's host name.
"""
import logging
import socket
import ssl
import threading

from telemetry import registry

CLIENT_ID = "tm-cloud"
KEEPALIVE_S = 60
# Longest wait for the broker to accept the connection.
WAIT_S = 10

_OK = 0  # paho-mqtt result code

log = logging.getLogger(__name__)


class MqttError(ValueError):
    """Bad settings, a broker problem, or a topic that is not allowed."""


def _paho_client(client_id, clean_session):
    try:
        from paho.mqtt import client as paho
    except ImportError:
        raise MqttError(
            "the broker connection needs paho-mqtt: "
            "python3 -m pip install -r requirements.txt") from None
    return paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=client_id,
                       clean_session=clean_session)


def _connect_problem(error):
    """Fixed text for a failed connection.

    The error's own text can name the broker's host, so it is never used.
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


class Client:
    """One connection to the broker, kept up by the client's own thread.

    on_message(topic, text, retain) runs on that thread. text is None when the
    payload is not UTF-8. client_factory(client_id=..., clean_session=...)
    returns a paho-mqtt 2.x client that uses callback API version 2.
    """

    def __init__(self, settings, on_message, client_factory=None):
        self._settings = settings
        self._deliver = on_message
        self._factory = client_factory or _paho_client
        topics = registry.load().topics.values()
        prefix = "tm/%s/" % settings.label
        self._outbound = [(prefix + t.suffix, 1) for t in topics
                          if not t.name.startswith("in_")]
        self._requests = {prefix + t.suffix for t in topics
                          if t.name.startswith("in_")}
        self._client = None
        # Guards the two fields below. Never held while calling the client:
        # paho runs callbacks under its own locks, so that could deadlock.
        self._changed = threading.Condition()
        self._accepted = None  # None until the broker answers
        self._refusal = ""

    def start(self):
        """Connect and wait for the broker to accept.

        Raise MqttError on failure; start may then be called again. After a
        success, a lost connection is restored without another call.
        """
        if self._client is not None:
            return
        s = self._settings
        if not s.mqtt_host:
            raise MqttError("TM_MQTT_HOST is not set")
        # Not a clean session, so the broker keeps QoS 1 messages for the
        # service while it is away.
        client = self._factory(client_id=CLIENT_ID, clean_session=False)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_subscribe = self._on_subscribe
        client.on_message = self._on_message
        try:
            client.tls_set(ca_certs=s.mqtt_ca, certfile=s.mqtt_cert,
                           keyfile=s.mqtt_cert_private,
                           cert_reqs=ssl.CERT_REQUIRED)
        except (OSError, ValueError):
            raise MqttError(
                "cannot load the TLS files named by TM_MQTT_CA, TM_MQTT_CERT, "
                "and TM_MQTT_CERT_PRIVATE") from None
        with self._changed:
            self._accepted = None
        try:
            client.connect(s.mqtt_host, s.mqtt_port, keepalive=KEEPALIVE_S)
        except (OSError, ValueError) as e:
            raise MqttError("cannot connect to the MQTT broker: "
                            + _connect_problem(e)) from None
        self._client = client
        client.loop_start()
        with self._changed:
            self._changed.wait_for(lambda: self._accepted is not None, WAIT_S)
            accepted, refusal = self._accepted, self._refusal
        if not accepted:
            self.stop()
            raise MqttError("the MQTT broker %s" % (
                "did not answer in %d s" % WAIT_S if accepted is None
                else "refused the connection: %s" % refusal))

    def stop(self):
        """Disconnect. Safe to call twice."""
        client, self._client = self._client, None
        if client is not None:
            client.disconnect()
            client.loop_stop()
        self._set(False)

    @property
    def connected(self):
        with self._changed:
            return self._accepted is True

    def publish(self, topic, text):
        """Send one request at QoS 1. Return False when not connected.

        Raise MqttError for a topic that is not a request to this trailer.
        """
        if topic not in self._requests:
            raise MqttError("not a request topic of this trailer")
        client = self._client
        # paho would queue the message and send it after a reconnect, when
        # the request may be stale, so do not hand it over.
        if client is None or not self.connected:
            return False
        return client.publish(topic, text, qos=1, retain=False).rc == _OK

    def _set(self, accepted, refusal=""):
        with self._changed:
            self._accepted = accepted
            self._refusal = refusal
            self._changed.notify_all()

    # Callbacks, run on the client's thread. An exception would end it.

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        accepted = not reason_code.is_failure
        if accepted:
            # Here and not in start, so that a reconnect subscribes again.
            client.subscribe(list(self._outbound))
        self._set(accepted, str(reason_code))

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        with self._changed:
            # Keep a refusal that start() has not read yet.
            if self._accepted:
                self._accepted = False
                self._refusal = str(reason_code)

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties):
        refused = sum(1 for code in reason_codes if code.is_failure)
        if refused:
            log.error("the MQTT broker refused %d subscriptions", refused)

    def _on_message(self, client, userdata, message):
        try:
            try:
                text = message.payload.decode("utf-8")
            except UnicodeDecodeError:
                text = None
            self._deliver(message.topic, text, bool(message.retain))
        except Exception as e:
            log.error("a message was lost: %s", type(e).__name__)
