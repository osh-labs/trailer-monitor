import configparser
import os
import re
import shlex
import subprocess
import tempfile
import unittest

from telemetry import registry

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY = os.path.join(ROOT, "deploy")
RUNBOOK = os.path.join(ROOT, "docs", "DEPLOY.md")
SCRIPTS = ("make_ca.sh", "make_cert.sh")
SERVICES = ("tm-cloud.service", "tm-backup.service")

# Every option that the broker file may use. Any other, such as a second source of
# listeners or logins, needs a look at its security first.
BROKER_OPTIONS = """
    listener tls_version cafile certfile keyfile require_certificate allow_anonymous
    use_identity_as_username use_username_as_clientid acl_file
    persistence persistence_location autosave_interval
    max_queued_messages max_queued_bytes max_packet_size log_dest log_type
""".split()

# Last labels that make a dotted word a host name rather than a file name.
TOP_LABELS = ("com net org edu gov mil int io dev app me tv cc co us uk ca eu de fr nl ch at "
              "au nz info biz name cloud online site tech xyz link live network systems "
              "local lan internal arpa").split()
OK_HOST = re.compile(r"(?:(?:.+\.)?example\.com|localhost|127\.0\.0\.1|YOUR_[A-Z_]+)", re.I)
DOTTED = re.compile(r"(?<![\w.-])(?:[A-Za-z0-9_-]+\.)+[A-Za-z0-9_-]+")
URL_HOST = re.compile(r"[a-z][a-z0-9+.-]*://(?:[^\s/@]*@)?([^\s/:`\"')]+)", re.I)


def read(*parts):
    with open(os.path.join(DEPLOY, *parts), encoding="utf-8") as f:
        return f.read()


def runbook():
    with open(RUNBOOK, encoding="utf-8") as f:
        return f.read()


def lines(text):
    """The lines that are neither empty nor a comment."""
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")]


def unit(name):
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str
    parser.read_string(read("systemd", name))
    return parser


def bad_hosts(text):
    found = URL_HOST.findall(text)
    for word in DOTTED.findall(text):
        last = word.rsplit(".", 1)[1].lower()
        if last in TOP_LABELS or re.fullmatch(r"\d+(\.\d+){3}", word):
            found.append(word)
    return [host for host in found if not OK_HOST.fullmatch(host)]


class AclTest(unittest.TestCase):
    def setUp(self):
        self.lines = lines(read("mosquitto", "acl"))

    def test_a_device_gets_exactly_the_topics_of_the_registry(self):
        topics = registry.load().topics.values()
        expected = {"pattern write tm/%u/" + t.suffix for t in topics
                    if not t.name.startswith("in_")}
        self.assertEqual(len(expected), 7)
        expected.add("pattern read tm/%u/in/#")
        patterns = [line for line in self.lines if line.startswith("pattern")]
        self.assertEqual(sorted(patterns), sorted(expected))

    def test_only_the_service_has_more(self):
        rest = [line for line in self.lines if not line.startswith("pattern")]
        self.assertEqual(rest, ["user tm-cloud", "topic read tm/#", "topic write tm/+/in/#"])


class BrokerFileTest(unittest.TestCase):
    def setUp(self):
        self.options = [line.split(None, 1)
                        for line in lines(read("mosquitto", "trailer-monitor.conf"))]

    def values(self, name):
        return [option[1] for option in self.options if option[0] == name]

    def test_only_known_options(self):
        self.assertEqual({option[0] for option in self.options}, set(BROKER_OPTIONS))

    def test_one_listener_with_tls_and_certificates(self):
        self.assertEqual(self.values("listener"), ["8883"])
        for name in ("cafile", "certfile", "keyfile"):
            self.assertEqual(len(self.values(name)), 1, name)
        for name in ("require_certificate", "use_identity_as_username",
                     "use_username_as_clientid", "persistence"):
            self.assertEqual(self.values(name), ["true"], name)
        self.assertEqual(self.values("tls_version"), ["tlsv1.2"])

    def test_no_anonymous_login(self):
        self.assertEqual(self.values("allow_anonymous"), ["false"])
        self.assertEqual(self.values("acl_file"), ["/etc/mosquitto/acl"])

    def test_the_largest_message_fits(self):
        limit = int(self.values("max_packet_size")[0])
        self.assertGreaterEqual(limit, 6144 + 1024)


class UnitTest(unittest.TestCase):
    def test_the_services_are_confined(self):
        for name in SERVICES:
            with self.subTest(name):
                service = unit(name)["Service"]
                self.assertEqual(service["User"], "tm-cloud")
                self.assertEqual(service["EnvironmentFile"], "/etc/trailer-monitor/cloud.env")
                self.assertEqual(service["NoNewPrivileges"], "true")
                self.assertEqual(service["ProtectSystem"], "strict")
                self.assertEqual(service["StateDirectory"], "trailer-monitor")
                self.assertNotIn("ReadWritePaths", service)
                self.assertEqual(service["MemoryMax"], "200M")

    def test_the_commands(self):
        python = "/opt/trailer-monitor/venv/bin/python"
        service = unit("tm-cloud.service")["Service"]
        self.assertEqual(shlex.split(service["ExecStart"]), [python, "-m", "cloud", "serve"])
        self.assertEqual(service["Restart"], "on-failure")
        backup = unit("tm-backup.service")["Service"]
        self.assertEqual(shlex.split(backup["ExecStart"]), [python, "-m", "cloud.backup", "run"])
        self.assertEqual(backup["Type"], "oneshot")

    def test_the_timer_runs_nightly(self):
        timer = unit("tm-backup.timer")
        self.assertRegex(timer["Timer"]["OnCalendar"], r"^\*-\*-\* \d\d:\d\d:\d\d UTC$")
        self.assertEqual(timer["Install"]["WantedBy"], "timers.target")


class TunnelTest(unittest.TestCase):
    def test_it_leads_only_to_the_loopback_port(self):
        services = re.findall(r"service: (\S+)", read("cloudflared", "config.yml.example"))
        self.assertEqual(services, ["http://127.0.0.1:8080", "http_status:404"])


class ScriptTest(unittest.TestCase):
    def run_script(self, name, *args):
        return subprocess.run(["bash", os.path.join(DEPLOY, "ca", name), *args],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)

    def test_syntax(self):
        for name in SCRIPTS:
            done = subprocess.run(["bash", "-n", os.path.join(DEPLOY, "ca", name)], timeout=60)
            self.assertEqual(done.returncode, 0, name)

    def test_they_refuse_a_folder_in_a_git_work_tree(self):
        with tempfile.TemporaryDirectory() as top:
            tree = os.path.join(top, "tree")
            inside = os.path.join(tree, "a")
            os.makedirs(inside)
            # An added work tree has a file of this name, a normal one a folder.
            open(os.path.join(tree, ".git"), "w").close()
            link = os.path.join(top, "link")
            os.symlink(inside, link)
            for folder in (tree, inside, link):
                for name, more in (("make_ca.sh", ()), ("make_cert.sh", ("client", "demo1"))):
                    done = self.run_script(name, folder, *more)
                    self.assertEqual(done.returncode, 1)
                    self.assertIn(b"git work tree", done.stdout)
            done = self.run_script("make_ca.sh", os.path.join(inside, "new", "deep"))
            self.assertEqual(done.returncode, 1)
            self.assertEqual(os.listdir(inside), [])

    def test_a_bad_name_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for kind, name in (("client", "a/b"), ("client", "a+"), ("client", "#"),
                               ("client", ""), ("client", "a\nb"), ("server", "a,DNS:b"),
                               ("server", "-a"), ("other", "a")):
                done = self.run_script("make_cert.sh", folder, kind, name)
                self.assertEqual(done.returncode, 1, name)
                self.assertRegex(done.stdout, rb"may hold only|must be server or client")
            self.assertEqual(os.listdir(folder), [])


class TextTest(unittest.TestCase):
    def test_every_setting_is_in_the_example(self):
        known = set(re.findall(r"(?m)^#?(TM_[A-Z_]+)=", read("cloud.env.example")))
        texts = [read("systemd", name) for name in os.listdir(os.path.join(DEPLOY, "systemd"))]
        used = set(re.findall(r"TM_[A-Z_]+", "\n".join(texts + [runbook()])))
        self.assertEqual(used - known, set())
        self.assertEqual(known - used, set())  # the runbook explains each one

    def test_no_real_host(self):
        paths = [RUNBOOK] + [os.path.join(folder, name)
                             for folder, _, names in os.walk(DEPLOY) for name in names]
        self.assertGreater(len(paths), 9)
        for path in paths:
            with open(path, encoding="utf-8") as f:
                self.assertEqual(bad_hosts(f.read()), [], os.path.relpath(path, ROOT))

    def test_the_host_check_finds_hosts(self):
        for text in ("see trailer.example.net", "https://broker/x", "at 192.0.2.7.",
                     "mqtts://broker.example.org:8883", "me@mail.example.org"):
            self.assertNotEqual(bad_hosts(text), [], text)
        self.assertEqual(bad_hosts("http://localhost:8080 broker.example.com cloud.env"), [])

    def test_the_runbook_has_its_sections_in_order(self):
        found = re.findall(r"(?m)^## \d+\. (.*)$", runbook())
        self.assertEqual(found, [
            "What you need", "Server setup", "Authority and certificates", "Mosquitto",
            "The service", "Cloudflare Tunnel and Access", "Pushover and the phone",
            "Heartbeat", "Backup and restore", "Go-live checks",
            "A device certificate for M4"])


if __name__ == "__main__":
    unittest.main()
