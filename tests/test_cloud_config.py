import os
import re
import unittest

from cloud import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NAMES = """TM_DEVICE_LABEL TM_CLOUD_DB TM_CLOUD_BIND TM_MQTT_HOST
TM_MQTT_PORT TM_MQTT_CA TM_MQTT_CERT TM_MQTT_CERT_PRIVATE TM_ACCESS_TEAM
TM_ACCESS_AUD TM_CONTROL_EMAILS TM_AUTH_DEV_EMAIL TM_PUSHOVER_APP
TM_PUSHOVER_USER TM_HEARTBEAT_URL TM_BACKUP_DIR TM_BACKUP_UPLOAD""".split()

BASE = {"TM_DEVICE_LABEL": "demo1", "TM_CLOUD_DB": "demo.db"}


def env(**more):
    return dict(BASE, **more)


FULL = env(
    TM_CLOUD_BIND="localhost:9000",
    TM_MQTT_HOST="broker.example.com",
    TM_MQTT_PORT="1234",
    TM_MQTT_CA="ca-file",
    TM_MQTT_CERT="cert-file",
    TM_MQTT_CERT_PRIVATE="private-file",
    TM_ACCESS_TEAM="demo-team",
    TM_ACCESS_AUD="demo-aud",
    TM_CONTROL_EMAILS=" One@Example.com, two@example.com,,",
    TM_PUSHOVER_APP="demo-app",
    TM_PUSHOVER_USER="demo-user",
    TM_HEARTBEAT_URL="https://example.com/beat",
    TM_BACKUP_DIR="backup-folder",
    TM_BACKUP_UPLOAD="copy {file}",
)


class LoadTest(unittest.TestCase):
    def test_defaults(self):
        s = config.load(BASE)
        self.assertEqual((s.label, s.db_path), ("demo1", "demo.db"))
        self.assertEqual((s.bind_host, s.bind_port), ("127.0.0.1", 8080))
        self.assertEqual(s.mqtt_port, 8883)
        self.assertEqual(s.control_emails, ())
        optional = set(s._fields) - {"label", "db_path", "bind_host",
                                     "bind_port", "mqtt_port",
                                     "control_emails"}
        for name in optional:
            self.assertIsNone(getattr(s, name), name)

    def test_all_values(self):
        s = config.load(FULL)
        self.assertEqual((s.bind_host, s.bind_port), ("localhost", 9000))
        self.assertEqual(s.mqtt_port, 1234)
        self.assertEqual(s.mqtt_cert_private, "private-file")
        self.assertEqual(s.control_emails,
                         ("one@example.com", "two@example.com"))
        self.assertEqual(s.backup_upload, "copy {file}")

    def test_empty_is_absent(self):
        s = config.load(env(TM_MQTT_PORT="", TM_MQTT_CA="  "))
        self.assertEqual(s.mqtt_port, 8883)
        self.assertIsNone(s.mqtt_ca)

    def test_required(self):
        for name in BASE:
            partial = dict(BASE)
            del partial[name]
            with self.assertRaisesRegex(config.ConfigError, name):
                config.load(partial)

    def test_label(self):
        config.load(env(TM_DEVICE_LABEL="A_b-9"))
        for bad in ("a b", "a/b", "a+", "#", "a.b"):
            with self.assertRaises(config.ConfigError):
                config.load(env(TM_DEVICE_LABEL=bad))

    def test_bind(self):
        for text, host in (("127.0.0.1:81", "127.0.0.1"),
                           ("::1:81", "::1"), ("[::1]:81", "::1"),
                           ("localhost:81", "localhost")):
            self.assertEqual(config.load(env(TM_CLOUD_BIND=text)).bind_host,
                             host)
        for bad in ("0.0.0.0:80", ":::80", "example.com:80", "localhost",
                    "localhost:0", "localhost:65536", "localhost:x"):
            with self.assertRaises(config.ConfigError):
                config.load(env(TM_CLOUD_BIND=bad))

    def test_pairs(self):
        for pair in (("TM_MQTT_CERT", "TM_MQTT_CERT_PRIVATE"),
                     ("TM_ACCESS_TEAM", "TM_ACCESS_AUD")):
            for name in pair:
                with self.assertRaises(config.ConfigError):
                    config.load(env(**{name: "value"}))
            config.load(env(**{name: "value" for name in pair}))

    def test_errors_hold_no_value(self):
        marker = "zz9.marker"
        cases = [{"TM_DEVICE_LABEL": marker},
                 {"TM_CLOUD_BIND": marker + ":80"},
                 {"TM_CLOUD_BIND": marker},
                 {"TM_CLOUD_BIND": "localhost:" + marker},
                 {"TM_MQTT_PORT": marker},
                 {"TM_MQTT_CERT": marker},
                 {"TM_ACCESS_TEAM": marker}]
        for case in cases:
            with self.assertRaises(config.ConfigError) as caught:
                config.load(env(**case))
            self.assertNotIn(marker, str(caught.exception))
            self.assertIsNone(caught.exception.__context__)


class ProblemsTest(unittest.TestCase):
    def test_none(self):
        self.assertEqual(config.problems(config.load(FULL)), [])

    def test_bare(self):
        s = config.load(BASE)
        self.assertEqual(config.problems(s), [
            "no_login_check", "no_alerts", "no_heartbeat", "no_backup",
            "no_control_user"])
        self.assertEqual(config.problems(s, live=False), [
            "no_login_check", "no_alerts", "no_control_user"])

    def test_dev_login(self):
        s = config.load(dict(FULL, TM_AUTH_DEV_EMAIL="dev@example.com"))
        self.assertEqual(config.problems(s), ["dev_login"])


class ExampleFileTest(unittest.TestCase):
    def test_every_name_has_a_placeholder(self):
        path = os.path.join(ROOT, "deploy", "cloud.env.example")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        found = dict(re.findall(r"(?m)^#?(TM_[A-Z_]+)=(.*)$", text))
        self.assertEqual(sorted(found), sorted(NAMES))
        for name, value in found.items():
            self.assertRegex(value, r"^YOUR_[A-Z_]+$", name)


if __name__ == "__main__":
    unittest.main()
