import glob
import json
import os
import subprocess
import sys
import tempfile
import unittest

from sim import alarms
from telemetry import __main__ as cli
from telemetry import messages

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args):
    return subprocess.run([sys.executable, "-m", "telemetry"] + list(args), cwd=ROOT,
                          capture_output=True, text=True)


def golden():
    for path in glob.glob(os.path.join(cli.VECTORS, "*.json")):
        with open(path, encoding="utf-8") as f:
            yield os.path.splitext(os.path.basename(path))[0], json.load(f)


class CliTest(unittest.TestCase):
    def check(self, kind, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "message.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return run("check", kind, path)

    def test_check_golden(self):
        for name, g in golden():
            with self.subTest(name):
                done = self.check(g["kind"], g["text"])
                self.assertEqual((done.returncode, done.stdout), (0, "OK\n"), done.stderr)

    def test_check_problems(self):
        done = self.check("in_mode", '{"v":1,"message":"in_mode","mode":"party"}')
        self.assertEqual(done.returncode, 1)
        lines = done.stdout.splitlines()
        self.assertIn("mode: unknown word", lines)
        self.assertIn("request: missing", lines)

    def test_check_unreadable(self):
        for text in ("[]", "{", ""):
            done = self.check("minute", text)
            self.assertEqual((done.returncode, done.stderr), (1, ""))
            self.assertEqual(len(done.stdout.splitlines()), 1)
        done = run("check", "minute", os.path.join(ROOT, "no_such_file.json"))
        self.assertEqual((done.returncode, done.stderr), (1, ""))

    def test_sizes(self):
        done = run("sizes")
        self.assertEqual(done.returncode, 0, done.stderr)
        sizes = dict(line.split() for line in done.stdout.splitlines())
        self.assertEqual(sizes, {n: str(len(g["text"].encode())) for n, g in golden()})

    def test_doc_is_current(self):
        done = run("doc")
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(os.path.join(ROOT, "docs", "TELEMETRY.md"), encoding="utf-8") as f:
            self.assertEqual(done.stdout, f.read())

    def test_doc_lists_everything(self):
        text = cli.doc()
        reg = messages.REG
        for name in [*reg.fields, *reg.alarms, *reg.events, *reg.topics]:
            self.assertIn("| `%s` |" % name, text)

    def test_values_copied_from_the_alarm_engine(self):
        self.assertEqual(cli.STORAGE_SYNC_DAYS, alarms.STORAGE_SYNC_DAYS)
        self.assertEqual(cli.FAULT_LEVEL, alarms.FAULT_LEVEL)
        self.assertEqual(messages.MAX_DELAY_S, alarms.MAX_DELAY_S)


if __name__ == "__main__":
    unittest.main()
